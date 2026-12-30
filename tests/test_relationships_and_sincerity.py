from __future__ import annotations

from pathlib import Path

from ai.prompts import build_system_prompt, build_user_context
from ai.schemas import Archetype, ViewerTier
from core.cast import CastManager, ViewerProfile, compute_bond_tier
from core.features.registry import FeatureRegistry
from core.memory import StreamMemory
from core.sincerity import detect_sincerity_mode
from core.state import StreamState


def test_compute_bond_tier_progression() -> None:
    assert compute_bond_tier(1, ViewerTier.NEWCOMER) == "stranger"
    assert compute_bond_tier(4, ViewerTier.FAMILIAR) == "acquaintance"
    assert compute_bond_tier(12, ViewerTier.REGULAR) == "regular"
    assert compute_bond_tier(26, ViewerTier.REGULAR) == "companion"
    assert compute_bond_tier(16, ViewerTier.MOD) == "companion"


def test_balanced_turn_selection_prioritizes_mentions_and_rotates_recent(tmp_data_dir: Path) -> None:
    cast = CastManager()
    # Add 5 regulars so rotation is observable
    for i in range(5):
        uname = f"reg_user_{i}"
        cast.viewers[uname] = ViewerProfile(
            username=uname,
            tier=ViewerTier.REGULAR,
            archetype=Archetype.HYPE,
            messages_seen=15 + i,
            loyalty=12,
        )

    # Mark two regulars as having spoken in the last tick
    cast.record_turn_speakers(["reg_user_0", "reg_user_1"])

    sampled = cast.sample_known_viewers(
        regular_count=3,
        familiar_count=1,
        mentioned_users=["reg_user_0"],
    )
    sampled_names = [v["user"] for v in sampled]
    # Directly mentioned viewer is prioritized despite speaking recently
    assert "reg_user_0" in sampled_names
    # Every sampled viewer includes bond tier
    for v in sampled:
        assert v["bond"] in ("stranger", "acquaintance", "regular", "companion")

    # Unmentioned recently-spoken reg_user_1 should be deprioritized when cooled-down regulars exist
    assert "reg_user_1" not in sampled_names


def test_sincerity_gate_detects_serious_en_and_ru_topics() -> None:
    assert detect_sincerity_mode("honestly I'm really burnt out and struggling lately") is True
    assert detect_sincerity_mode("если честно, у меня умер кот и мне тяжело") is True
    assert detect_sincerity_mode("real talk guys, my dad is in the hospital") is True
    assert detect_sincerity_mode("погнали затащим этого босса ахаха") is False
    assert detect_sincerity_mode("let's go chat, one more run!") is False


def test_prompts_include_bond_sincerity_and_emit_flag_only_when_active(tmp_data_dir: Path) -> None:
    reg = FeatureRegistry()
    sys_prompt = build_system_prompt(reg, emotes=["KEKW"], chat_language="en")
    assert "BOND & SINCERITY" in sys_prompt

    state = StreamState()
    cast = CastManager()
    mem = StreamMemory()

    ctx_normal = build_user_context(state, cast, mem, reg, sincerity_mode=False)
    assert "sincerity_mode" not in ctx_normal

    ctx_sincere = build_user_context(state, cast, mem, reg, sincerity_mode=True)
    assert ctx_sincere.get("sincerity_mode") is True
