from __future__ import annotations

import logging
from typing import Any

from core.event_bus import EventBus
from core.features.base import BaseFeature
from core.state import StreamState

logger = logging.getLogger(__name__)


class FeatureRegistry:
    """Registry that assembles feature prompts, collects context, and dispatches LLM events."""

    def __init__(self) -> None:
        self._features: dict[str, BaseFeature] = {}

    def register(self, feature: BaseFeature) -> None:
        if not feature.event_type:
            raise ValueError("Feature must define a non-empty event_type")
        self._features[feature.event_type] = feature

    def list_features(self) -> list[str]:
        return list(self._features.keys())

    def get(self, event_type: str) -> BaseFeature | None:
        return self._features.get(event_type)

    def build_prompt_instructions(self) -> str:
        blocks = [f.prompt_instruction().strip() for f in self._features.values()]
        return "\n".join(b for b in blocks if b)

    def collect_context_states(self, state: StreamState) -> dict[str, Any]:
        return {
            name: feature.get_context_state(state)
            for name, feature in self._features.items()
        }

    async def dispatch(
        self,
        events: list[dict[str, Any]],
        state: StreamState,
        bus: EventBus,
    ) -> list[str]:
        dispatched: list[str] = []
        for event in events:
            if not isinstance(event, dict):
                continue
            ev_type = str(event.get("type", "")).strip()
            feature = self._features.get(ev_type)
            if feature is None:
                logger.debug("Ignoring unknown LLM event type: %r", ev_type)
                continue
            try:
                await feature.handle(event, state, bus)
                dispatched.append(ev_type)
            except Exception:
                logger.exception("Feature '%s' failed handling event %r", ev_type, event)
        return dispatched

    async def tick_all(self, state: StreamState, bus: EventBus) -> None:
        for name, feature in self._features.items():
            try:
                await feature.on_tick(state, bus)
            except Exception:
                logger.exception("Feature '%s' failed during on_tick", name)
