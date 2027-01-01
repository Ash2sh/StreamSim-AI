from __future__ import annotations

import asyncio
import contextlib
import logging
import random
import uuid
from collections import deque
from typing import Any, Optional

from core.cast import CHAT_PALETTE_COLORS
from core.chat_effects import build_mood_echo_tokens, maybe_inject_typo, sample_organic_delay
from core.emotes import get_emote_manager
from core.event_bus import EventBus
from core.state import StreamState
from core.usernames import get_username_pool

logger = logging.getLogger(__name__)

HYPE_TRAIN_THRESHOLD = 80
_ECHO_COLORS = CHAT_PALETTE_COLORS
_HYPE_TOKENS = ("PogChamp", "POGGERS", "KEKW", "OMEGALUL", "Clap", "catJAM", "LULW", "GIGACHAD")
_DEAD_AIR_TOKENS = ("catJAM", "pepeJAM", "Clap", "PogChamp", "monkaS", "modCheck", "KEKW")


def delay_range_for_hype(hype: int) -> tuple[float, float]:
    if hype <= 25:
        return (1.4, 2.8)
    if hype <= 55:
        return (0.6, 1.4)
    if hype <= HYPE_TRAIN_THRESHOLD:
        return (0.25, 0.6)
    return (0.08, 0.25)


class HypePacer:
    """Delivers chat messages at hype-scaled velocity with echo interleaving & backpressure."""

    def __init__(
        self,
        bus: EventBus,
        state: StreamState,
        delay_scale: float = 1.0,
        chat_chaos: float = 0.6,
        include_streamers: bool = True,
        dead_air_grace_sec: float = 2.5,
        dead_air_interval_sec: tuple[float, float] = (2.2, 4.0),
        dead_air_max_messages: int = 4,
        typo_prob: float = 0.05,
        snipe_prob: float = 0.015,
        chat_language: str = "en",
    ) -> None:
        self.bus = bus
        self.state = state
        self.delay_scale = delay_scale
        self.chat_chaos = max(0.1, min(1.0, float(chat_chaos)))
        self.include_streamers = include_streamers
        self.dead_air_grace_sec = max(0.05, float(dead_air_grace_sec))
        self.dead_air_interval_sec = dead_air_interval_sec
        self.dead_air_max_messages = max(0, int(dead_air_max_messages))
        self.typo_prob = max(0.0, min(1.0, float(typo_prob)))
        self.snipe_prob = max(0.0, min(1.0, float(snipe_prob)))
        self.chat_language = (chat_language or "en").strip() or "en"
        self._buffer: deque[dict[str, Any]] = deque()
        self._has_items = asyncio.Event()
        self._drained = asyncio.Event()
        self._drained.set()
        self._task: Optional[asyncio.Task[None]] = None
        self._llm_inflight: bool = False
        self._dead_air_task: Optional[asyncio.Task[None]] = None
        self._bg_tasks: set[asyncio.Task[None]] = set()

        self.bus.subscribe("chat.queued", self._on_chat_queued)
        self.bus.subscribe("echo.burst", self._on_echo_burst)
        self.bus.subscribe("llm.inflight", self._on_llm_inflight)
        self.bus.subscribe("pacer.cancel_pending", lambda _p: self.cancel_pending_llm_replies())

    async def start(self) -> None:
        if self._task is None or self._task.done():
            self._task = asyncio.create_task(self._run())

    async def stop(self) -> None:
        self._llm_inflight = False
        for t in list(self._bg_tasks):
            t.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await t
        self._bg_tasks.clear()
        if self._dead_air_task is not None:
            self._dead_air_task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self._dead_air_task
            self._dead_air_task = None
        if self._task is not None:
            self._task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self._task
            self._task = None

    async def _on_llm_inflight(self, payload: dict[str, Any]) -> None:
        active = bool(payload.get("active"))
        self._llm_inflight = active
        if self._dead_air_task is not None:
            self._dead_air_task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self._dead_air_task
            self._dead_air_task = None
        if active and self.dead_air_max_messages > 0 and self._task is not None and not self._task.done():
            self._dead_air_task = asyncio.create_task(self._dead_air_loop())

    async def _dead_air_loop(self) -> None:
        await asyncio.sleep(max(0.005, self.dead_air_grace_sec * self.delay_scale))
        emitted = 0
        while self._llm_inflight and emitted < self.dead_air_max_messages:
            if not self._buffer and self._drained.is_set():
                msg = self._build_echo_messages(list(_DEAD_AIR_TOKENS), 1)[0]
                await self.bus.publish("ws.broadcast", {"type": "chat_message", "payload": msg})
                emitted += 1
            low, high = self.dead_air_interval_sec
            await asyncio.sleep(max(0.005, random.uniform(low, high) * self.delay_scale))

    async def join(self) -> None:
        await self._drained.wait()

    def set_chat_chaos(self, chat_chaos: float) -> None:
        self.chat_chaos = max(0.1, min(1.0, float(chat_chaos)))

    def set_include_streamers(self, include_streamers: bool) -> None:
        self.include_streamers = bool(include_streamers)

    def set_chat_language(self, chat_language: str) -> None:
        self.chat_language = (chat_language or "en").strip() or "en"

    def _build_echo_messages(self, tokens: list[str], count: int) -> list[dict[str, Any]]:
        handles = get_username_pool().sample_many(count, include_streamers=self.include_streamers)
        return [
            {
                "user": handles[i] if i < len(handles) else f"chatter_{i}",
                "tier": "newcomer",
                "badges": [],
                "color": random.choice(_ECHO_COLORS),
                "text": random.choice(tokens),
                "is_echo": True,
            }
            for i in range(count)
        ]

    async def _on_chat_queued(self, payload: dict[str, Any]) -> None:
        msgs = payload.get("messages", [])
        if not msgs:
            return
        batch = list(msgs)
        # Supplement high-hype (>80) batches with free hype-train echo items (zero extra LLM tokens)
        if self.state.hype > HYPE_TRAIN_THRESHOLD and not all(m.get("is_echo") for m in batch):
            sup_count = max(2, min(5, int(round(3 * (0.5 + self.chat_chaos)))))
            vibe = getattr(getattr(self.state, "stream_context", None), "vibe", "chill")
            echo_items = self._build_echo_messages(build_mood_echo_tokens(vibe, language=self.chat_language), sup_count)
            interleaved: list[dict[str, Any]] = []
            for idx, m in enumerate(batch):
                interleaved.append(m)
                if idx < len(echo_items):
                    interleaved.append(echo_items[idx])
            interleaved.extend(echo_items[len(batch) :])
            batch = interleaved
        await self.enqueue_batch(batch)

    async def _on_echo_burst(self, payload: dict[str, Any]) -> None:
        tokens = [str(t).strip() for t in payload.get("tokens", []) if str(t).strip()]
        raw_count = int(payload.get("count", 4))
        scaled_count = int(round(raw_count * (0.5 + self.chat_chaos)))
        count = max(1, min(12, scaled_count))
        if not tokens:
            return
        await self.enqueue_batch(self._build_echo_messages(tokens, count))

    def _apply_backpressure(self) -> None:
        if len(self._buffer) <= 8:
            return
        # Prune stale low-priority echo items first while keeping real messages
        kept: deque[dict[str, Any]] = deque()
        to_drop = len(self._buffer) - 8
        for item in self._buffer:
            if to_drop > 0 and item.get("is_echo"):
                to_drop -= 1
                continue
            kept.append(item)
        while len(kept) > 12:
            kept.popleft()
        self._buffer = kept

    def cancel_pending_llm_replies(self) -> int:
        """Drop queued un-displayed non-echo LLM replies when the streamer resumes speaking."""
        if not self._buffer:
            return 0
        kept: deque[dict[str, Any]] = deque()
        dropped = 0
        for item in self._buffer:
            if item.get("is_echo"):
                kept.append(item)
            else:
                dropped += 1
        self._buffer = kept
        if not self._buffer:
            self._has_items.clear()
            self._drained.set()
        return dropped

    async def enqueue_batch(self, messages: list[dict[str, Any]]) -> None:
        for m in messages:
            self._buffer.append(dict(m))
        self._apply_backpressure()
        if self._buffer:
            self._drained.clear()
            self._has_items.set()

    def _on_bg_task_done(self, task: asyncio.Task[None]) -> None:
        self._bg_tasks.discard(task)
        if task.cancelled():
            return
        exc = task.exception()
        if exc is not None:
            logger.error("HypePacer background task failed: %s", exc, exc_info=exc)

    def _spawn_bg_task(self, coro: Any) -> None:
        task = asyncio.create_task(coro)
        self._bg_tasks.add(task)
        task.add_done_callback(self._on_bg_task_done)

    async def _send_delayed_correction(self, msg: dict[str, Any], correction: str) -> None:
        await asyncio.sleep(max(0.01, random.uniform(1.0, 2.2) * self.delay_scale))
        follow = {
            "msg_id": uuid.uuid4().hex[:10],
            "user": msg.get("user", "Viewer"),
            "tier": msg.get("tier", "newcomer"),
            "badges": list(msg.get("badges", [])),
            "color": msg.get("color", "#9147FF"),
            "text": correction,
            "is_echo": False,
        }
        await self.bus.publish("ws.broadcast", {"type": "chat_message", "payload": follow})

    async def _send_delayed_snipe(self, msg_id: str, user: str) -> None:
        await asyncio.sleep(max(0.01, random.uniform(1.5, 3.0) * self.delay_scale))
        await self.bus.publish("ws.broadcast", {"type": "chat_delete", "payload": {"msg_id": msg_id, "user": user}})

    async def _run(self) -> None:
        hype_set = frozenset(_HYPE_TOKENS)
        while True:
            await self._has_items.wait()
            while self._buffer:
                msg = self._buffer.popleft()
                msg.setdefault("msg_id", uuid.uuid4().hex[:10])
                correction: Optional[str] = None
                if not msg.get("is_echo") and self.typo_prob > 0.0 and random.random() < self.typo_prob:
                    emote_set = get_emote_manager().get_emote_name_set() | hype_set
                    typo_res = maybe_inject_typo(str(msg.get("text", "")), emotes=emote_set)
                    if typo_res is not None:
                        msg["text"], correction = typo_res
                await self.bus.publish("ws.broadcast", {"type": "chat_message", "payload": msg})
                if correction:
                    self._spawn_bg_task(self._send_delayed_correction(msg, correction))
                if (
                    not msg.get("is_echo")
                    and msg.get("tier") == "newcomer"
                    and self.snipe_prob > 0.0
                    and random.random() < self.snipe_prob
                ):
                    self._spawn_bg_task(self._send_delayed_snipe(msg["msg_id"], str(msg.get("user", ""))))

                delay = sample_organic_delay(
                    hype=self.state.hype,
                    queue_len=len(self._buffer),
                    chat_chaos=self.chat_chaos,
                    delay_scale=self.delay_scale,
                )
                await asyncio.sleep(delay)
            self._has_items.clear()
            self._drained.set()
