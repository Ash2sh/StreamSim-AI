from __future__ import annotations

import json
from pathlib import Path

from core.event_bus import EventBus
from core.progression import ProgressionManager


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
