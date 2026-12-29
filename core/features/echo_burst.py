from __future__ import annotations

from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from core.event_bus import EventBus
from core.features.base import BaseFeature
from core.state import StreamState


class EchoBurstEvent(BaseModel):
    model_config = ConfigDict(extra="ignore")

    tokens: list[str] = Field(default_factory=list)
    count: int = Field(default=5, ge=1, le=12)


class EchoBurstFeature(BaseFeature):
    event_type = "echo_burst"

    def prompt_instruction(self) -> str:
        return (
            '- "echo_burst": {"type": "echo_burst", "tokens": ["KEKW", "LULW"], "count": 5} '
            "— emit during hype moments, funny fails, or wins to trigger free chat emote floods."
        )

    def get_context_state(self, state: StreamState) -> dict[str, Any]:
        return {"hype": state.hype}

    async def handle(self, event: dict[str, Any], state: StreamState, bus: EventBus) -> None:
        parsed = EchoBurstEvent.model_validate(event)
        if not parsed.tokens:
            return
        await bus.publish("echo.burst", {"tokens": parsed.tokens, "count": parsed.count})
