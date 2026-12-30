from __future__ import annotations

import json
from pathlib import Path

from ai.schemas import Archetype, ViewerTier
from core.cast import CastManager
from core.event_bus import EventBus


def test_cast_seeds_initial_regulars_and_mod(tmp_data_dir: Path) -> None:
    cast = CastManager()
    assert len(cast.viewers) >= 5
    tiers = [v.tier for v in cast.viewers.values()]
    assert ViewerTier.MOD in tiers
    assert tiers.count(ViewerTier.REGULAR) >= 4


def test_cast_promotions_newcomer_to_familiar_to_regular(tmp_data_dir: Path) -> None:
    cast = CastManager()
    # Upsert newcomer 3 times -> familiar
    for _ in range(3):
        v = cast.upsert_from_message("fresh_fox", archetype=Archetype.CURIOUS, color="#DAA520")
    assert v.tier == ViewerTier.FAMILIAR
    assert "sub" in v.badges

    # Add loyalty/replies -> regular
    cast.record_interaction("fresh_fox", viewer_note="Plays guitar", loyalty_boost=5)
    v = cast.viewers["fresh_fox"]
    assert v.tier == ViewerTier.REGULAR
    assert "Plays guitar" in v.personal_notes


def test_cast_personal_notes_capped_at_5_and_traits_persist(tmp_data_dir: Path) -> None:
    cast = CastManager()
    cast.upsert_from_message("note_user", archetype=Archetype.WHOLESOME, color="#00FF7F")
    for i in range(7):
        cast.record_interaction("note_user", viewer_note=f"note-{i}", loyalty_boost=1)
    cast.viewers["note_user"].traits["timezone"] = "CET"
    cast.save()

    reloaded = CastManager()
    v = reloaded.viewers["note_user"]
    assert len(v.personal_notes) == 5
    assert v.personal_notes == ["note-2", "note-3", "note-4", "note-5", "note-6"]
    assert v.traits["timezone"] == "CET"


def test_cast_prunes_newcomers_over_250_never_regulars(tmp_data_dir: Path) -> None:
    cast = CastManager()
    for i in range(265):
        cast.upsert_from_message(f"newbie_{i}", archetype=Archetype.HYPE, color="#1E90FF")

    newcomers = [v for v in cast.viewers.values() if v.tier == ViewerTier.NEWCOMER]
    assert len(newcomers) <= 250
    # Seed regulars & mod untouched
    regulars_and_mods = [
        v for v in cast.viewers.values() if v.tier in (ViewerTier.REGULAR, ViewerTier.MOD)
    ]
    assert len(regulars_and_mods) >= 5


def test_cast_o1_prompt_sampling(tmp_data_dir: Path) -> None:
    cast = CastManager()
    for i in range(5):
        for _ in range(3):
            cast.upsert_from_message(f"fam_{i}", archetype=Archetype.CURIOUS, color="#DAA520")

    sampled = cast.sample_known_viewers()
    regs = [v for v in sampled if v["tier"] in ("regular", "mod")]
    fams = [v for v in sampled if v["tier"] == "familiar"]
    assert 3 <= len(regs) <= 4
    assert len(fams) <= 2


async def test_cast_donation_event_updates_loyalty_and_promotes(tmp_data_dir: Path) -> None:
    bus = EventBus()
    cast = CastManager(bus=bus)
    cast.upsert_from_message("donor_kid", archetype=Archetype.HYPE, color="#1E90FF")
    assert cast.viewers["donor_kid"].tier == ViewerTier.NEWCOMER

    await bus.publish("donation.accepted", {"user": "donor_kid", "amount": 10.0})
    v = cast.viewers["donor_kid"]
    assert v.total_donated == 10.0
    assert v.tier == ViewerTier.REGULAR


def test_cast_existing_profile_preserves_archetype_and_color(tmp_data_dir: Path) -> None:
    cast = CastManager()
    reg_key = next(k for k, v in cast.viewers.items() if v.tier == ViewerTier.REGULAR)
    orig_arch = cast.viewers[reg_key].archetype
    orig_color = cast.viewers[reg_key].color
    v = cast.upsert_from_message(reg_key, archetype=Archetype.WHOLESOME, color="#000000")
    assert v.archetype == orig_arch
    assert v.color == orig_color

    mod_key = next(k for k, v in cast.viewers.items() if v.tier == ViewerTier.MOD)
    mod_arch = cast.viewers[mod_key].archetype
    mod_color = cast.viewers[mod_key].color
    vm = cast.upsert_from_message(mod_key, archetype=Archetype.SPAMMER, color="#FFFFFF")
    assert vm.archetype == mod_arch
    assert vm.color == mod_color

    # Familiar viewer
    for _ in range(3):
        cast.upsert_from_message("steady_fam", archetype=Archetype.CURIOUS, color="#DAA520")
    vf = cast.upsert_from_message("steady_fam", archetype=Archetype.TROLL, color="#123456")
    assert vf.tier == ViewerTier.FAMILIAR
    assert vf.archetype == Archetype.CURIOUS
    assert vf.color == "#DAA520"


def test_cast_newcomer_strips_privileged_badges(tmp_data_dir: Path) -> None:
    cast = CastManager()
    v1 = cast.upsert_from_message(
        "sneaky_newbie",
        badges=["mod", "vip", "founder", "sub", "prime"],
    )
    assert v1.tier == ViewerTier.NEWCOMER
    assert v1.badges == ["prime"]

    v2 = cast.upsert_from_message(
        "plain_newbie",
        badges=["mod", "vip", "founder", "sub"],
    )
    assert v2.tier == ViewerTier.NEWCOMER
    assert v2.badges == []


def test_cast_passive_messages_cap_at_familiar_without_engagement(tmp_data_dir: Path) -> None:
    cast = CastManager()
    for _ in range(15):
        v = cast.upsert_from_message("quiet_chatter", archetype=Archetype.HYPE, color="#1E90FF")
    assert v.messages_seen == 15
    assert v.streamer_replies == 0
    assert v.total_donated == 0.0
    assert v.tier == ViewerTier.FAMILIAR

    # Genuine engagement promotes to regular
    cast.record_interaction("quiet_chatter", viewer_note="Loves synthwave", loyalty_boost=5)
    assert cast.viewers["quiet_chatter"].tier == ViewerTier.REGULAR


def test_cast_preserves_existing_viewers_json_untouched(tmp_data_dir: Path) -> None:
    existing = {
        "schema_version": 1,
        "viewers": {
            "my_custom_regular": {
                "username": "my_custom_regular",
                "tier": "regular",
                "archetype": "wholesome",
                "color": "#123ABC",
                "badges": ["sub"],
                "voice_style": "female_warm",
                "loyalty": 15,
                "messages_seen": 20,
                "streamer_replies": 4,
                "personal_notes": ["Custom saved note"],
            }
        },
    }
    (tmp_data_dir / "viewers.json").write_text(json.dumps(existing), encoding="utf-8")
    cast = CastManager()
    assert list(cast.viewers.keys()) == ["my_custom_regular"]
    assert cast.viewers["my_custom_regular"].personal_notes == ["Custom saved note"]


def test_cast_sample_known_viewers_includes_presence_and_memory_flags(tmp_data_dir: Path) -> None:
    cast = CastManager()
    for _ in range(3):
        cast.upsert_from_message("fam_recency", archetype=Archetype.CURIOUS, color="#DAA520")

    sampled = cast.sample_known_viewers()
    assert len(sampled) >= 4
    for entry in sampled:
        assert "last_seen_ago_sec" in entry
        assert entry["presence"] in ("active", "returning", "long_time_no_see")
        assert "messages_seen" in entry
        assert "streamer_replies" in entry
        assert "total_donated" in entry
        assert "voice_style" in entry
        if entry["tier"] in ("regular", "mod"):
            assert entry["can_use_long_term_memories"] is True
        else:
            assert entry["can_use_long_term_memories"] is False


def test_procedural_seed_regulars_and_username_sanitization(tmp_data_dir: Path) -> None:
    from core.cast import _seed_regulars, sanitize_username
    from core.usernames import get_username_pool

    old_hardcoded = {"kaizer_mod", "dante_btw", "ariavibes", "ryuu_fps", "mochi_irl"}
    pool_handles = set(get_username_pool().all_handles)

    seed1 = _seed_regulars()
    seed2 = _seed_regulars()
    assert len(seed1) == 5
    assert len(seed2) == 5
    assert set(seed1.keys()).isdisjoint(old_hardcoded)
    assert set(seed2.keys()).isdisjoint(old_hardcoded)
    assert set(seed1.keys()).issubset(pool_handles)
    # Procedural generation varies across fresh resets
    assert set(seed1.keys()) != set(seed2.keys())

    # 1 MOD + 4 REGULARs with varied archetypes and voice styles
    tiers1 = [v.tier for v in seed1.values()]
    assert tiers1.count(ViewerTier.MOD) == 1
    assert tiers1.count(ViewerTier.REGULAR) == 4
    assert len({v.archetype for v in seed1.values()}) >= 4
    assert len({v.voice_style for v in seed1.values()}) >= 3

    # Username sanitization
    assert sanitize_username("ariavibes:") == "ariavibes"
    assert sanitize_username("bob,") == "bob"
    assert sanitize_username("alex.") == "alex"
    assert sanitize_username("@astat1zm:;") == "astat1zm"
    assert sanitize_username("catJAM") is None
    assert sanitize_username("KEKW") is None
    assert sanitize_username("Chat Bounty") is None
    assert sanitize_username("System") is None
    assert sanitize_username("   ") is None

    # Restrained badge display on seeded cast (mod -> ["mod"], regulars -> <=1 badge each)
    for prof in seed1.values():
        if prof.tier == ViewerTier.MOD:
            assert prof.badges == ["mod"]
        else:
            assert len(prof.badges) <= 1

    # Loading corrupted legacy viewers.json strips/cleans invalid usernames
    legacy = {
        "schema_version": 1,
        "viewers": {
            "clean_reg": {"username": "clean_reg", "tier": "regular"},
            "dirty_user:": {"username": "dirty_user:", "tier": "newcomer"},
            "catJAM": {"username": "catJAM", "tier": "newcomer"},
            "Chat Bounty": {"username": "Chat Bounty", "tier": "newcomer"},
        },
    }
    (tmp_data_dir / "viewers.json").write_text(json.dumps(legacy), encoding="utf-8")
    cast = CastManager()
    assert "clean_reg" in cast.viewers
    assert "dirty_user" in cast.viewers
    assert "dirty_user:" not in cast.viewers
    assert "catJAM" not in cast.viewers
    assert "Chat Bounty" not in cast.viewers

    # Newcomers with omitted archetype/voice_style get varied assignments
    archs = set()
    voices = set()
    for i in range(18):
        p = cast.upsert_from_message(f"rand_newbie_{i}", archetype=None, voice_style=None)
        archs.add(p.archetype)
        voices.add(p.voice_style)
    assert len(archs) >= 3
    assert len(voices) >= 3


def test_cast_resolve_username_preserves_regulars_and_mods_without_false_merges(tmp_data_dir: Path) -> None:
    from core.cast import ViewerProfile

    cast = CastManager()
    cast.viewers = {
        "astat1zm": ViewerProfile(username="astat1zm", tier=ViewerTier.REGULAR, archetype=Archetype.HYPE),
        "kaizer_mod": ViewerProfile(username="kaizer_mod", tier=ViewerTier.MOD, archetype=Archetype.MOD),
        "berlin_pixel": ViewerProfile(username="berlin_pixel", tier=ViewerTier.REGULAR, archetype=Archetype.CURIOUS),
        "regular_1": ViewerProfile(username="regular_1", tier=ViewerTier.REGULAR, archetype=Archetype.TROLL),
        "regular_2": ViewerProfile(username="regular_2", tier=ViewerTier.REGULAR, archetype=Archetype.WHOLESOME),
        "tiny": ViewerProfile(username="tiny", tier=ViewerTier.REGULAR, archetype=Archetype.HYPE),
        "newbie_alpha": ViewerProfile(username="newbie_alpha", tier=ViewerTier.NEWCOMER, archetype=Archetype.CURIOUS),
    }

    # Exact case-insensitive match returns canonical handle for any tier
    assert cast.resolve_username("ASTAT1ZM") == "astat1zm"
    assert cast.resolve_username("@Kaizer_Mod:") == "kaizer_mod"
    assert cast.resolve_username("Newbie_Alpha") == "newbie_alpha"

    # 1-2 char misspellings of existing regulars/mods resolve to canonical handle
    assert cast.resolve_username("astatizm") == "astat1zm"
    assert cast.resolve_username("kaiser_mod") == "kaizer_mod"
    assert cast.resolve_username("berlin_pixl") == "berlin_pixel"

    # Numbered siblings do NOT falsely merge
    assert cast.resolve_username("regular_2") == "regular_2"
    assert cast.resolve_username("regular_3") == "regular_3"

    # Short handles (<5 chars) and newcomers do NOT fuzzy-merge
    assert cast.resolve_username("tini") == "tini"
    assert cast.resolve_username("newbie_alfha") == "newbie_alfha"

    # Distinct names do NOT falsely merge
    assert cast.resolve_username("completely_new_user") == "completely_new_user"

    # Ambiguous equidistant tie returns sanitized input unchanged
    cast.viewers["alpha_one"] = ViewerProfile(username="alpha_one", tier=ViewerTier.REGULAR)
    cast.viewers["alpha_two"] = ViewerProfile(username="alpha_two", tier=ViewerTier.REGULAR)
    cast.viewers["alex_pro1"] = ViewerProfile(username="alex_pro1", tier=ViewerTier.REGULAR)
    cast.viewers["alex_pro2"] = ViewerProfile(username="alex_pro2", tier=ViewerTier.REGULAR)
    assert cast.resolve_username("alex_pro3") == "alex_pro3"
