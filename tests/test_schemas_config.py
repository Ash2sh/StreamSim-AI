from __future__ import annotations

import json
from pathlib import Path

from ai.schemas import (
    Archetype,
    ChallengeAction,
    LLMResponse,
    StreamContext,
    ViewerTier,
    WSMessage,
)
from config import AppConfig, HotkeyConfig, OverlayGeometry, PromptOverrides, load_config, save_config


def test_config_defaults_and_debug_false(tmp_data_dir: Path) -> None:
    cfg = load_config()
    assert cfg.schema_version == 1
    assert cfg.debug_mode is False
    assert cfg.api_cooldown_sec >= 4.0
    assert isinstance(cfg.overlay_geometry, OverlayGeometry)


def test_config_roundtrip_and_extra_ignore(tmp_data_dir: Path) -> None:
    cfg = AppConfig(
        api_base_url="http://localhost:9999/v1",
        model="gpt-4o-mini",
        debug_mode=True,
        hype_sensitivity=1.25,
    )
    save_config(cfg)

    raw_path = tmp_data_dir / "config.json"
    raw = json.loads(raw_path.read_text(encoding="utf-8"))
    raw["future_unknown_field"] = {"nested": 123}
    raw_path.write_text(json.dumps(raw), encoding="utf-8")

    loaded = load_config()
    assert loaded.api_base_url == "http://localhost:9999/v1"
    assert loaded.debug_mode is True
    assert loaded.hype_sensitivity == 1.25


def test_config_corrupt_file_falls_back_safely(tmp_data_dir: Path) -> None:
    (tmp_data_dir / "config.json").write_text("{broken json!!", encoding="utf-8")
    cfg = load_config()
    assert cfg.schema_version == 1
    assert cfg.debug_mode is False


def test_llm_response_schema_and_unknown_events() -> None:
    payload = {
        "scene_summary": "Player died to Goomba #1",
        "hype_delta": 18,
        "stream_context_update": {
            "should_update": True,
            "category": "Super Mario Bros",
            "topic": "World 1 deathless",
            "vibe": "funny",
        },
        "interaction_updates": [
            {
                "user": "berlin_pixel",
                "viewer_note": "Just finished exams",
                "loyalty_boost": 3,
                "also_save_global_memory": False,
            }
        ],
        "memorable_moment": {
            "should_save": True,
            "summary": "Jinxed himself on Goomba #1",
            "tags": ["mario", "goomba"],
            "importance": 4,
        },
        "messages": [
            {
                "user": "GigaWhale42",
                "tier": "regular",
                "archetype": "troll",
                "badges": ["founder", "sub"],
                "color": "#FF4500",
                "text": "KEKW",
                "opens_thread": False,
            },
            {
                "user": "newbie99",
                "tier": "unknown_tier",
                "archetype": "unknown_arch",
                "text": "hi!",
                "opens_thread": True,
            },
        ],
        "events": [
            {"type": "echo_burst", "tokens": ["KEKW"], "count": 5},
            {"type": "future_poll_event", "question": "A or B?"},
        ],
        "extra_llm_field": "ignored",
    }

    resp = LLMResponse.model_validate(payload)
    assert resp.hype_delta == 18
    assert resp.messages[0].tier == ViewerTier.REGULAR
    assert resp.messages[0].archetype == Archetype.TROLL
    # Unknown enum values coerce safely to defaults
    assert resp.messages[1].tier == ViewerTier.NEWCOMER
    assert resp.messages[1].archetype == Archetype.HYPE
    assert len(resp.events) == 2
    assert resp.events[1]["type"] == "future_poll_event"


def test_ws_message_and_stream_context() -> None:
    ctx = StreamContext(category="Elden Ring", topic="Malenia", vibe="tryhard")
    msg = WSMessage(type="state_update", payload={"stream_context": ctx.model_dump()})
    assert msg.type == "state_update"
    assert ChallengeAction.PROPOSE.value == "propose"


def test_widget_layout_defaults_and_persistence(tmp_data_dir: Path) -> None:
    cfg = load_config()
    assert cfg.widget_layout.chat.left_pct >= 70.0
    assert 30.0 <= cfg.widget_layout.donation.left_pct <= 45.0
    assert cfg.widget_layout.challenge.width > 0
    assert cfg.widget_layout.stats.width > 0

    cfg.widget_layout.chat.left_pct = 68.5
    save_config(cfg)
    reloaded = load_config()
    assert reloaded.widget_layout.chat.left_pct == 68.5


def test_hotkey_config_and_server_defaults(tmp_data_dir: Path) -> None:
    cfg = load_config()
    assert cfg.hotkeys.mic_mute == "ctrl+alt+m"
    assert cfg.hotkeys.edit_mode == "ctrl+alt+e"
    assert cfg.hotkeys.challenge_win == "ctrl+alt+9"
    assert cfg.hotkeys.challenge_fail == "ctrl+alt+0"
    assert cfg.hotkeys.panic_hide == "ctrl+alt+h"
    assert cfg.server_host == "127.0.0.1"
    assert cfg.server_port == 8765

    cfg.hotkeys = HotkeyConfig(edit_mode="ctrl+shift+f8")
    save_config(cfg)
    reloaded = load_config()
    assert reloaded.hotkeys.edit_mode == "ctrl+shift+f8"


def test_stt_tts_llm_extended_config_defaults(tmp_data_dir: Path) -> None:
    cfg = load_config()
    assert cfg.stt_mode == "auto"
    assert cfg.stt_language == "en"
    assert cfg.local_whisper_model == "tiny.en"
    assert cfg.stt_base_url == ""
    assert cfg.stt_api_key == ""
    assert cfg.tts_enabled is True
    assert cfg.sfx_enabled is True
    assert cfg.tts_voice == "auto"
    assert cfg.tts_rate == "+0%"
    assert cfg.tts_pitch == "+0Hz"
    assert cfg.donation_cooldown_sec == 20.0
    assert cfg.llm_temperature == 0.85
    assert cfg.llm_max_tokens == 900
    assert cfg.custom_instructions == ""
    assert cfg.include_streamers is True
    assert cfg.chat_language == "en"
    assert cfg.streamer_name == ""
    assert cfg.streamer_bio == ""
    assert isinstance(cfg.prompt_overrides, PromptOverrides)
    assert cfg.prompt_overrides.core_realism == ""

    cfg.include_streamers = False
    cfg.chat_language = "ru"
    cfg.streamer_name = "NovaLive"
    cfg.streamer_bio = "Cozy indie speedrunner"
    cfg.prompt_overrides.core_realism = "Custom realism block"
    save_config(cfg)
    reloaded = load_config()
    assert reloaded.include_streamers is False
    assert reloaded.chat_language == "ru"
    assert reloaded.streamer_name == "NovaLive"
    assert reloaded.streamer_bio == "Cozy indie speedrunner"
    assert reloaded.prompt_overrides.core_realism == "Custom realism block"
