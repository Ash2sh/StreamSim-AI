from __future__ import annotations

import asyncio
import contextlib
import logging
import random
from collections import deque
from typing import Any, Optional

from core.event_bus import EventBus
from core.state import StreamState

logger = logging.getLogger(__name__)

_ECHO_NAMES = (
    "pixel_wave",
    "turbo_lurk",
    "cafe_latte",
    "neon_owl",
    "retro_byte",
    "glitch_cat",
    "snack_time",
    "chill_fox",
    "moon_drifter",
    "cobalt_gg",
)
_ECHO_COLORS = ("#9147FF", "#1E90FF", "#00FF7F", "#FF69B4", "#DAA520", "#FF4500")


def delay_range_for_hype(hype: int) -> tuple[float, float]:
    if hype <= 25:
        return (1.4, 2.8)
    if hype <= 55:
        return (0.6, 1.4)
    if hype <= 80:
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
    ) -> None:
        self.bus = bus
        self.state = state
        self.delay_scale = delay_scale
        self.chat_chaos = max(0.1, min(1.0, float(chat_chaos)))
        self._buffer: deque[dict[str, Any]] = deque()
        self._has_items = asyncio.Event()
        self._drained = asyncio.Event()
        self._drained.set()
        self._task: Optional[asyncio.Task[None]] = None

        self.bus.subscribe("chat.queued", self._on_chat_queued)
        self.bus.subscribe("echo.burst", self._on_echo_burst)

    async def start(self) -> None:
        if self._task is None or self._task.done():
            self._task = asyncio.create_task(self._run())

    async def stop(self) -> None:
        if self._task is not None:
            self._task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self._task
            self._task = None

    async def join(self) -> None:
        await self._drained.wait()

    async def _on_chat_queued(self, payload: dict[str, Any]) -> None:
        msgs = payload.get("messages", [])
        if msgs:
            await self.enqueue_batch(msgs)

    def set_chat_chaos(self, chat_chaos: float) -> None:
        self.chat_chaos = max(0.1, min(1.0, float(chat_chaos)))

    async def _on_echo_burst(self, payload: dict[str, Any]) -> None:
        tokens = [str(t).strip() for t in payload.get("tokens", []) if str(t).strip()]
        raw_count = int(payload.get("count", 4))
        scaled_count = int(round(raw_count * (0.5 + self.chat_chaos)))
        count = max(1, min(12, scaled_count))
        if not tokens:
            return
        echo_msgs = [
            {
                "user": f"{random.choice(_ECHO_NAMES)}{random.randint(10, 99)}",
                "tier": "newcomer",
                "badges": [],
                "color": random.choice(_ECHO_COLORS),
                "text": random.choice(tokens),
                "is_echo": True,
            }
            for _ in range(count)
        ]
        await self.enqueue_batch(echo_msgs)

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

    async def enqueue_batch(self, messages: list[dict[str, Any]]) -> None:
        for m in messages:
            self._buffer.append(dict(m))
        self._apply_backpressure()
        if self._buffer:
            self._drained.clear()
            self._has_items.set()

    async def _run(self) -> None:
        while True:
            await self._has_items.wait()
            while self._buffer:
                msg = self._buffer.popleft()
                await self.bus.publish("ws.broadcast", {"type": "chat_message", "payload": msg})
                low, high = delay_range_for_hype(self.state.hype)
                # Smoothly accelerate drain if > 5 messages remain; scale by chat_chaos
                accel = 0.5 if len(self._buffer) > 5 else 1.0
                chaos_factor = 1.35 - (0.65 * self.chat_chaos)
                delay = random.uniform(low, high) * accel * chaos_factor * self.delay_scale
                await asyncio.sleep(max(0.002, delay))
            self._has_items.clear()
            self._drained.set()
