from __future__ import annotations

import json
from pathlib import Path

from ai.schemas import ChatMessageOut, InteractionUpdate, LLMResponse
from config import AppConfig
from core.cast import CastManager
from core.engine import StreamEngine
from core.event_bus import EventBus
from core.features.registry import FeatureRegistry
from core.memory import StreamMemory
from core.progression import ProgressionManager
from core.state import StreamState


def test_progression_persists_schema_v1_and_extra_ignore(tmp_data_dir: Path) -> None:
    pm = ProgressionManager()
    pm.add_xp(120, reason="Test XP")
    pm.save()

    p = tmp_data_dir / "progression.json"
    assert p.exists()
    raw = json.loads(p.read_text(encoding="utf-8"))
    assert raw["schema_version"] == 1
    raw["future_field"] = "keep_calm"
    p.write_text(json.dumps(raw), encoding="utf-8")

    reloaded = ProgressionManager()
    assert reloaded.store.xp >= 120
    assert reloaded.store.level >= 2


def test_progression_xp_levels_and_channel_ranks(tmp_data_dir: Path) -> None:
    pm = ProgressionManager()
    assert pm.channel_rank()["name"] == "New Streamer"
    base_ceiling = pm.channel_rank()["viewer_ceiling"]

    pm.add_xp(600, reason="Affiliate grind")
    assert pm.channel_rank()["name"] == "Affiliate"
    assert pm.channel_rank()["viewer_ceiling"] > base_ceiling

    pm.add_xp(2000, reason="Partner grind")
    assert pm.channel_rank()["name"] == "Partner"

    pm.add_xp(4000, reason="Star Creator")
    assert pm.channel_rank()["name"] == "Star Creator"
    assert "affiliate_rank" in pm.store.unlocked_achievements


async def test_progression_events_achievements_goals_and_recap(tmp_data_dir: Path) -> None:
    bus = EventBus()
    pm = ProgressionManager(bus=bus)

    pm.on_stream_start()
    assert pm.store.total_streams == 1
    assert "first_stream" in pm.store.unlocked_achievements
    assert len(pm.session_goals) == 3

    # Donations
    await bus.publish("donation.accepted", {"user": "dante_btw", "amount": 15.0})
    await bus.publish("donation.accepted", {"user": "ariavibes", "amount": 60.0})
    assert "first_donation" in pm.store.unlocked_achievements
    assert "mega_whale" in pm.store.unlocked_achievements

    # Challenges & streak
    await bus.publish("challenge.updated", {"status": "completed", "title": "C1", "reward_usd": 20.0})
    await bus.publish("challenge.updated", {"status": "completed", "title": "C2", "reward_usd": 20.0})
    await bus.publish("challenge.updated", {"status": "completed", "title": "C3", "reward_usd": 20.0})
    assert "challenge_winner" in pm.store.unlocked_achievements
    assert "challenge_streak" in pm.store.unlocked_achievements

    await bus.publish("challenge.updated", {"status": "failed", "title": "C4"})
    assert pm.store.challenge_streak == 0

    # Hype Train & Promotion
    pm.record_hype(88)
    assert "hype_conductor" in pm.store.unlocked_achievements
    pm.record_promotion("regular", username="fresh_fox")
    assert "community_builder" in pm.store.unlocked_achievements
    pm.update_peak_viewers(250)

    recap = pm.on_stream_stop()
    assert recap["xp_gained"] > 0
    assert recap["peak_viewers"] == 250
    assert recap["donations_total"] == 75.0
    assert recap["top_donor"] == "ariavibes"
    assert recap["challenges_won"] == 3
    assert recap["challenges_failed"] == 1
    assert recap["new_regulars"] == 1

    pm.reset()
    assert pm.store.xp == 0
    assert pm.store.level == 1
    assert pm.store.unlocked_achievements == []


async def test_cast_promotions_keep_firing_past_20_cap_and_on_interactions(tmp_data_dir: Path) -> None:
    bus = EventBus()
    cfg = AppConfig()
    state = StreamState()
    cast = CastManager(bus=bus)
    memory = StreamMemory()
    registry = FeatureRegistry()
    pm = ProgressionManager(bus=bus)
    engine = StreamEngine(
        config=cfg,
        state=state,
        cast=cast,
        memory=memory,
        registry=registry,
        bus=bus,
        progression=pm,
    )

    pm.on_stream_start(starting_viewers=state.viewers)

    # Overflow promoted_recent past its 20-item cap with 25 distinct promotions
    for i in range(25):
        uname = f"overflow_fan_{i}"
        for _ in range(3):
            cast.upsert_from_message(uname)
    assert len(cast.promoted_recent) == 20
    # Clear any pending promotions from the setup loop if drain_promotions exists
    if hasattr(cast, "drain_promotions"):
        cast.drain_promotions()

    xp_before = pm.store.xp
    assert "community_builder" not in pm.store.unlocked_achievements

    # Pre-seed 2 messages for late_fan; the 3rd via apply_llm_response promotes newcomer -> familiar
    cast.upsert_from_message("late_fan")
    cast.upsert_from_message("late_fan")

    resp_familiar = LLMResponse(
        messages=[ChatMessageOut(user="late_fan", text="hey everyone!")],
    )
    await engine.apply_llm_response(resp_familiar, retrieved_memories=[])

    assert pm.store.xp > xp_before
    assert len(cast.promoted_recent) == 20

    # Now promote late_fan to regular via interaction_updates
    xp_mid = pm.store.xp
    resp_regular = LLMResponse(
        interaction_updates=[
            InteractionUpdate(
                user="late_fan",
                viewer_note="Asked about settings",
                loyalty_boost=6,
            )
        ],
    )
    await engine.apply_llm_response(resp_regular, retrieved_memories=[])

    assert pm.store.xp >= xp_mid + 35
    assert "community_builder" in pm.store.unlocked_achievements
    assert len(cast.promoted_recent) == 20
    recap = pm.on_stream_stop()
    assert recap["new_regulars"] >= 1


async def test_on_stream_start_uses_actual_starting_viewers_and_default_fallback(tmp_data_dir: Path) -> None:
    pm = ProgressionManager()

    pm.on_stream_start(starting_viewers=42)
    recap_low = pm.on_stream_stop()
    assert recap_low["peak_viewers"] == 42

    pm.on_stream_start(starting_viewers=350)
    recap_high = pm.on_stream_stop()
    assert recap_high["peak_viewers"] == 350
    assert pm.store.peak_viewers_all_time >= 350

    pm.on_stream_start()
    recap_default = pm.on_stream_stop()
    assert recap_default["peak_viewers"] == 128

    bus = EventBus()
    cfg = AppConfig(demo_mode=True)
    state = StreamState()
    state.viewers = 64
    cast = CastManager(bus=bus)
    memory = StreamMemory()
    registry = FeatureRegistry()
    pm_eng = ProgressionManager(bus=bus)
    engine = StreamEngine(
        config=cfg,
        state=state,
        cast=cast,
        memory=memory,
        registry=registry,
        bus=bus,
        progression=pm_eng,
    )
    await engine.start()
    recap_eng = await engine.stop()
    assert recap_eng is not None
    assert recap_eng["peak_viewers"] == 64
