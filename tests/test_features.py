from __future__ import annotations

from core.event_bus import EventBus
from core.features.base import BaseFeature
from core.features.registry import FeatureRegistry
from core.state import StreamState


class DummyFeature(BaseFeature):
    event_type = "dummy"

    def __init__(self) -> None:
        self.handled: list[dict] = []
        self.ticks = 0

    def prompt_instruction(self) -> str:
        return "DUMMY_RULE: emit dummy when testing."

    def get_context_state(self, state: StreamState) -> dict:
        return {"dummy_ready": True}

    async def handle(self, event: dict, state: StreamState, bus: EventBus) -> None:
        self.handled.append(event)
        await bus.publish("dummy.handled", event)

    async def on_tick(self, state: StreamState, bus: EventBus) -> None:
        self.ticks += 1


class BrokenFeature(BaseFeature):
    event_type = "broken"

    def prompt_instruction(self) -> str:
        return "BROKEN_RULE"

    def get_context_state(self, state: StreamState) -> dict:
        return {}

    async def handle(self, event: dict, state: StreamState, bus: EventBus) -> None:
        raise ValueError("feature error")


async def test_feature_registry_prompt_context_and_dispatch() -> None:
    bus = EventBus()
    state = StreamState()
    reg = FeatureRegistry()
    dummy = DummyFeature()
    reg.register(dummy)
    reg.register(BrokenFeature())

    assert "DUMMY_RULE" in reg.build_prompt_instructions()
    ctx = reg.collect_context_states(state)
    assert ctx["dummy"] == {"dummy_ready": True}

    published: list[dict] = []
    bus.subscribe("dummy.handled", lambda p: published.append(p))

    dispatched = await reg.dispatch(
        [
            {"type": "dummy", "val": 42},
            {"type": "unknown_future_event", "foo": "bar"},
            {"type": "broken"},
        ],
        state,
        bus,
    )
    assert dispatched == ["dummy"]
    assert dummy.handled == [{"type": "dummy", "val": 42}]
    assert published == [{"val": 42, "type": "dummy"}]

    await reg.tick_all(state, bus)
    assert dummy.ticks == 1
