from __future__ import annotations

import asyncio
import logging
import time
from typing import Any, Optional

from pydantic import BaseModel, ConfigDict, Field

from ai.schemas import ChallengeAction
from core.event_bus import EventBus
from core.features.base import BaseFeature
from core.state import ActiveChallenge, StreamState

logger = logging.getLogger(__name__)


class ChallengeEvent(BaseModel):
    model_config = ConfigDict(extra="ignore")

    action: ChallengeAction = ChallengeAction.PROPOSE
    title: str = "Chat Challenge"
    description: str = ""
    duration_sec: int = Field(default=120, ge=15, le=600)
    reward_usd: float = Field(default=25.0, ge=5.0, le=200.0)


class ChallengesFeature(BaseFeature):
    event_type = "challenge"

    def __init__(
        self,
        auto_clear_sec: float = 5.0,
        cooldown_sec: float = 45.0,
        hype_trigger_threshold: int = 70,
    ) -> None:
        self.auto_clear_sec = auto_clear_sec
        self.cooldown_sec = cooldown_sec
        self.hype_trigger_threshold = hype_trigger_threshold
        self._clear_task: Optional[asyncio.Task[None]] = None

    def _cancel_clear_task(self) -> None:
        if self._clear_task is not None and not self._clear_task.done():
            self._clear_task.cancel()
        self._clear_task = None

    def cancel_pending(self) -> None:
        self._cancel_clear_task()

    def _on_clear_done(self, task: asyncio.Task[None]) -> None:
        if self._clear_task is task:
            self._clear_task = None
        if task.cancelled():
            return
        exc = task.exception()
        if exc is not None:
            logger.error("Challenge clear task failed: %s", exc, exc_info=exc)

    def _schedule_clear(self, bus: EventBus) -> None:
        self._cancel_clear_task()

        async def _clear() -> None:
            await asyncio.sleep(self.auto_clear_sec)
            await self._broadcast_challenge(bus, status="none")

        try:
            task = asyncio.create_task(_clear())
            self._clear_task = task
            task.add_done_callback(self._on_clear_done)
        except RuntimeError:
            pass

    def prompt_instruction(self) -> str:
        return (
            '- "challenge": {"type": "challenge", "action": "propose|complete|fail", '
            '"title": "...", "description": "...", "duration_sec": 120, "reward_usd": 25.0} '
            "— when hype >= 70 or feature_states.challenge.proposal_encouraged is true and no challenge is active, "
            "actively propose a fun, contextual gameplay challenge! Also mark active challenges complete/fail when clearly resolved."
        )

    def get_context_state(self, state: StreamState) -> dict[str, Any]:
        if state.active_challenge is None:
            now = time.time()
            since = round(now - state.last_challenge_ended_at, 1) if state.last_challenge_ended_at else 999.0
            cooldown_ready = since >= self.cooldown_sec
            high_hype = state.hype >= self.hype_trigger_threshold
            idle_window = state.hype >= 45 and since >= (self.cooldown_sec * 2.0)
            encouraged = cooldown_ready and (high_hype or idle_window)
            if not cooldown_ready:
                reason = "cooldown"
            elif high_hype:
                reason = "high_hype"
            elif idle_window:
                reason = "idle_window"
            else:
                reason = "calm"
            return {
                "status": "none",
                "seconds_since_last": since,
                "cooldown_ready": cooldown_ready,
                "proposal_encouraged": encouraged,
                "reason": reason,
            }
        return {
            "status": "active",
            "title": state.active_challenge.title,
            "remaining_sec": state.active_challenge.remaining_sec,
        }

    async def _broadcast_challenge(
        self,
        bus: EventBus,
        status: str,
        title: str = "",
        description: str = "",
        remaining_sec: int = 0,
        reward_usd: float = 0.0,
    ) -> None:
        payload = {
            "status": status,
            "title": title,
            "description": description,
            "remaining_sec": remaining_sec,
            "reward_usd": reward_usd,
        }
        await bus.publish("ws.broadcast", {"type": "challenge_update", "payload": payload})
        await bus.publish("challenge.updated", payload)

    async def handle(self, event: dict[str, Any], state: StreamState, bus: EventBus) -> None:
        parsed = ChallengeEvent.model_validate(event)
        if parsed.action == ChallengeAction.PROPOSE:
            if state.active_challenge is not None:
                return
            self._cancel_clear_task()
            state.active_challenge = ActiveChallenge(
                title=parsed.title,
                description=parsed.description,
                duration_sec=parsed.duration_sec,
                reward_usd=parsed.reward_usd,
            )
            await self._broadcast_challenge(
                bus,
                status="active",
                title=parsed.title,
                description=parsed.description,
                remaining_sec=parsed.duration_sec,
                reward_usd=parsed.reward_usd,
            )
        elif parsed.action == ChallengeAction.COMPLETE:
            await self.complete(state, bus)
        elif parsed.action == ChallengeAction.FAIL:
            await self.fail(state, bus)

    async def complete(self, state: StreamState, bus: EventBus) -> None:
        chal = state.active_challenge
        if chal is None:
            return
        state.active_challenge = None
        state.last_challenge_ended_at = time.time()
        state.adjust_hype(18)
        state.donations_total += chal.reward_usd
        await self._broadcast_challenge(
            bus,
            status="completed",
            title=chal.title,
            description=chal.description,
            remaining_sec=0,
            reward_usd=chal.reward_usd,
        )
        await bus.publish(
            "donation.accepted",
            {
                "user": "Chat Bounty",
                "amount": chal.reward_usd,
                "tier": "tier2" if chal.reward_usd >= 15.0 else "tier1",
                "voice_style": "female_hype",
                "text": f"Challenge completed: {chal.title}! Enjoy the ${chal.reward_usd:.0f} bounty!",
                "gif_url": "/assets/emotes/GIGACHAD.webp",
            },
        )
        await bus.publish("sfx.play", {"file": "challenge_win.wav"})
        await bus.publish(
            "echo.burst",
            {"tokens": ["EZ", "Clap", "POGGERS", "GIGACHAD"], "count": 6},
        )
        await bus.publish("ws.broadcast", {"type": "state_update", "payload": state.to_ws_payload()})
        self._schedule_clear(bus)

    async def fail(self, state: StreamState, bus: EventBus) -> None:
        chal = state.active_challenge
        if chal is None:
            return
        state.active_challenge = None
        state.last_challenge_ended_at = time.time()
        state.adjust_hype(-12)
        await self._broadcast_challenge(
            bus,
            status="failed",
            title=chal.title,
            description=chal.description,
            remaining_sec=0,
            reward_usd=chal.reward_usd,
        )
        await bus.publish("sfx.play", {"file": "challenge_fail.wav"})
        await bus.publish("echo.burst", {"tokens": ["Sadge", "PepeHands", "LULW"], "count": 6})
        await bus.publish("ws.broadcast", {"type": "state_update", "payload": state.to_ws_payload()})
        self._schedule_clear(bus)

    async def on_tick(self, state: StreamState, bus: EventBus) -> None:
        chal = state.active_challenge
        if chal is None:
            return
        rem = chal.remaining_sec
        if rem <= 0:
            await self.fail(state, bus)
        else:
            await self._broadcast_challenge(
                bus,
                status="active",
                title=chal.title,
                description=chal.description,
                remaining_sec=rem,
                reward_usd=chal.reward_usd,
            )
