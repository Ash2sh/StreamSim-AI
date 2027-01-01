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


async def test_donations_prompt_has_no_hardcoded_donor_and_tracks_last_donor() -> None:
    from core.features.donations import DonationsFeature

    bus = EventBus()
    state = StreamState()
    feat = DonationsFeature(cooldown_sec=0.0)

    assert "GigaWhale42" not in feat.prompt_instruction()
    assert feat.get_context_state(state)["last_donor"] == ""

    await feat.handle(
        {"type": "donation", "user": "ariavibes", "amount": 10.0, "text": "keep going!"},
        state,
        bus,
    )
    assert feat.get_context_state(state)["last_donor"] == "ariavibes"


async def test_challenges_context_encourages_proposal_on_high_hype_and_tracks_cooldown() -> None:
    import time
    from core.features.challenges import ChallengesFeature

    bus = EventBus()
    state = StreamState()
    feat = ChallengesFeature(cooldown_sec=45.0, hype_trigger_threshold=70)

    instr = feat.prompt_instruction()
    assert "proposal_encouraged" in instr
    assert "70" in instr

    state.hype = 85
    ctx_high = feat.get_context_state(state)
    assert ctx_high["status"] == "none"
    assert ctx_high["proposal_encouraged"] is True
    assert ctx_high["reason"] == "high_hype"

    await feat.handle(
        {"type": "challenge", "action": "propose", "title": "No Heal", "duration_sec": 60, "reward_usd": 20.0},
        state,
        bus,
    )
    await feat.complete(state, bus)

    state.hype = 90
    ctx_cd = feat.get_context_state(state)
    assert ctx_cd["cooldown_ready"] is False
    assert ctx_cd["proposal_encouraged"] is False

    state.last_challenge_ended_at = time.time() - 60.0
    state.hype = 75
    ctx_ready = feat.get_context_state(state)
    assert ctx_ready["cooldown_ready"] is True
    assert ctx_ready["proposal_encouraged"] is True


def test_donation_gifs_deduplicated_and_point_to_existing_emotes() -> None:
    import json
    from pathlib import Path
    from core.features.donations import _pick_gif_for_tier

    root = Path(__file__).resolve().parent.parent
    gifs_dir = root / "overlay" / "web" / "assets" / "gifs"
    assert list(gifs_dir.glob("*.webp")) == []

    manifest = json.loads((gifs_dir / "gifs_manifest.json").read_text(encoding="utf-8"))
    for tier in ("tier1", "tier2", "tier3"):
        urls = manifest.get(tier, [])
        assert len(urls) >= 2
        for url in urls:
            assert url.startswith("/assets/emotes/")
            assert (root / "overlay" / "web" / url.lstrip("/")).exists()

    for tier in ("tier1", "tier2", "tier3"):
        picked = _pick_gif_for_tier(tier)
        assert picked.startswith("/assets/emotes/")
        assert (root / "overlay" / "web" / picked.lstrip("/")).exists()
