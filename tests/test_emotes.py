from __future__ import annotations

import json
import random
from pathlib import Path

from fastapi.testclient import TestClient

from core.emotes import CURATED_7TV_PACK, EmoteManager, select_prompt_emotes


def test_curated_7tv_pack_and_emote_manager_offline_cache(tmp_path: Path) -> None:
    assert len(CURATED_7TV_PACK) >= 50
    bundled = tmp_path / "bundled.json"
    bundled.write_text(json.dumps({"KEKW": "/assets/emotes/KEKW.webp", "catJAM": "/assets/emotes/catJAM.webp"}), encoding="utf-8")
    cache_dir = tmp_path / "cache"
    cache_dir.mkdir()
    (cache_dir / "cache_manifest.json").write_text(json.dumps({"xdd": "/assets/emotes-cache/xdd.webp"}), encoding="utf-8")

    mgr = EmoteManager(manifest_path=bundled, cache_dir=cache_dir)
    merged = mgr.get_all_emotes()
    assert merged["KEKW"] == "/assets/emotes/KEKW.webp"
    assert merged["xdd"] == "/assets/emotes-cache/xdd.webp"


def test_select_prompt_emotes_rotates_and_avoids_recently_used() -> None:
    pool = [
        "KEKW", "OMEGALUL", "LULW", "ICANT", "PogChamp", "POGGERS", "GIGACHAD",
        "Clap", "EZ", "catJAM", "pepeJAM", "monkaS", "Sadge", "PepeHands",
        "Aware", "HUH", "COPIUM", "Pepega", "xdd", "modCheck", "BASED", "NOPERS",
    ]
    recent_msgs = [
        {"user": "u1", "text": "KEKW KEKW"},
        {"user": "u2", "text": "so bad OMEGALUL"},
    ]
    selected = select_prompt_emotes(
        available=pool,
        mood_label="funny",
        recent_messages=recent_msgs,
        count=12,
        rng=random.Random(1),
    )
    assert len(selected) == 12
    assert len(set(selected)) == 12
    assert "KEKW" not in selected
    assert "OMEGALUL" not in selected


def test_api_emotes_endpoint_returns_map(tmp_data_dir: Path) -> None:
    from tests.test_api_debug_gating import _make_test_app

    app = _make_test_app(tmp_data_dir, debug_mode=False)
    client = TestClient(app)
    r = client.get("/api/emotes")
    assert r.status_code == 200
    data = r.json()
    assert isinstance(data, dict)
    assert "KEKW" in data


def test_zero_width_emotes_are_bundled_and_excluded_from_standalone_prompt_pool() -> None:
    from core.emotes import ZERO_WIDTH_EMOTES, get_emote_manager

    mgr = get_emote_manager()
    mgr.reload()
    all_emotes = mgr.get_all_emotes()
    root = Path(__file__).resolve().parent.parent
    for zw in sorted(ZERO_WIDTH_EMOTES):
        assert zw in all_emotes, f"Missing zero-width emote {zw} in emotes_manifest.json"
        rel = all_emotes[zw].lstrip("/")
        asset_path = root / "overlay" / "web" / rel
        assert asset_path.exists() and asset_path.stat().st_size > 16

    selected = select_prompt_emotes(available=all_emotes.keys(), mood_label="funny", count=20)
    assert not (set(selected) & ZERO_WIDTH_EMOTES)
