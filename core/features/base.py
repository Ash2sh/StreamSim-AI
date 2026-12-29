from __future__ import annotations

from abc import ABC, abstractmethod
from typing import Any

from core.event_bus import EventBus
from core.state import StreamState


class BaseFeature(ABC):
    """Abstract base class for modular StreamSim chatter features."""

    event_type: str = ""

    @abstractmethod
    def prompt_instruction(self) -> str:
        """Static instruction block assembled once at startup into the system prompt."""

    @abstractmethod
    def get_context_state(self, state: StreamState) -> dict[str, Any]:
        """Compact live state flags injected into the dynamic user snapshot."""

    @abstractmethod
    async def handle(self, event: dict[str, Any], state: StreamState, bus: EventBus) -> None:
        """Validate and process one LLM event item."""

    async def on_tick(self, state: StreamState, bus: EventBus) -> None:
        """Optional periodic hook for timers (e.g., challenge countdown)."""
        return None
