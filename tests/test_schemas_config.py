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
    assert cfg.has_camera is False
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


def test_compact_llm_response_parsing_and_null_safety() -> None:
    from ai.client import parse_llm_response

    compact = '{"scene_summary":"Boss down","hype_delta":12,"messages":[{"user":"dante_btw","text":"GG KEKW"},{"user":"newbie_1","text":"hi!","opens_thread":true}]}'
    r1 = parse_llm_response(compact)
    assert r1.scene_summary == "Boss down"
    assert r1.hype_delta == 12
    assert len(r1.messages) == 2
    assert r1.messages[0].opens_thread is False
    assert r1.messages[1].opens_thread is True
    assert r1.events == []
    assert r1.interaction_updates == []
    assert r1.stream_context_update.should_update is False
    assert r1.memorable_moment.should_save is False

    with_nulls = '{"scene_summary":"Nulls","stream_context_update":null,"interaction_updates":null,"memorable_moment":null,"messages":[{"user":"u1","text":"ok","color":null,"badges":null,"opens_thread":null}],"events":null}'
    r2 = parse_llm_response(with_nulls)
    assert r2.scene_summary == "Nulls"
    assert len(r2.messages) == 1
    assert r2.messages[0].color == ""
    assert r2.messages[0].badges == []
    assert r2.messages[0].opens_thread is False

    inferred = '{"scene_summary":"Switch","stream_context_update":{"category":"Hades","topic":"Heat 16","vibe":"tryhard"},"memorable_moment":{"summary":"Cleared Hades hitless","tags":["hades"]},"messages":[]}'
    r3 = parse_llm_response(inferred)
    assert r3.stream_context_update.should_update is True
    assert r3.stream_context_update.category == "Hades"
    assert r3.memorable_moment.should_save is True
    assert r3.memorable_moment.summary == "Cleared Hades hitless"

    explicit_false = '{"scene_summary":"No","stream_context_update":{"should_update":false,"category":"Hades"},"memorable_moment":{"should_save":false,"summary":"Nope"},"messages":[]}'
    r4 = parse_llm_response(explicit_false)
    assert r4.stream_context_update.should_update is False
    assert r4.memorable_moment.should_save is False

    # Single dict values for list fields coerce cleanly to 1-element lists
    single_dicts = (
        '{"scene_summary":"Coerce","interaction_updates":{"user":"fan_1","viewer_note":"said hi","loyalty_boost":2},'
        '"messages":{"user":"fan_1","text":"yo!"},"events":{"type":"echo_burst","tokens":["KEKW"],"count":3}}'
    )
    r5 = parse_llm_response(single_dicts)
    assert len(r5.interaction_updates) == 1
    assert r5.interaction_updates[0].user == "fan_1"
    assert len(r5.messages) == 1
    assert r5.messages[0].text == "yo!"
    assert len(r5.events) == 1
    assert r5.events[0]["type"] == "echo_burst"

    # SKIP escape hatch parsing
    r_skip_word = parse_llm_response("SKIP")
    assert r_skip_word.skip is True
    r_skip_lower = parse_llm_response("  skip  ")
    assert r_skip_lower.skip is True
    r_skip_json = parse_llm_response('{"skip":true}')
    assert r_skip_json.skip is True
    assert r1.skip is False


def test_llm_response_ignores_legacy_next_focus() -> None:
    from ai.client import parse_llm_response

    r_present = parse_llm_response(
        '{"scene_summary":"Boss fight","next_focus":"Watch boss HP bar","messages":[]}'
    )
    assert r_present.scene_summary == "Boss fight"
    assert not hasattr(r_present, "next_focus")

    r_direct = LLMResponse.model_validate({"scene_summary": "Ok", "next_focus": "Legacy"})
    assert r_direct.scene_summary == "Ok"
    assert not hasattr(r_direct, "next_focus")


def test_chat_message_strips_leaked_opens_thread_metadata() -> None:
    from ai.schemas import ChatMessageOut

    m1 = ChatMessageOut.model_validate(
        {"user": "dante_btw", "text": "привет Аш! как день прошел? opens_thread:true"}
    )
    assert m1.text == "привет Аш! как день прошел?"
    assert m1.opens_thread is True

    m2 = ChatMessageOut.model_validate(
        {"user": "u2", "text": "what build is this? (opens_thread: true)"}
    )
    assert m2.text == "what build is this?"
    assert m2.opens_thread is True

    m3 = ChatMessageOut.model_validate(
        {"user": "u3", "text": 'how long have you played? "opens_thread": true'}
    )
    assert m3.text == "how long have you played?"
    assert m3.opens_thread is True

    m4 = ChatMessageOut.model_validate(
        {"user": "u4", "text": "nice dodge, opens_thread:false"}
    )
    assert m4.text == "nice dodge"
    assert m4.opens_thread is False

    m5 = ChatMessageOut.model_validate(
        {"user": "u5", "text": "yo opens_thread=true"}
    )
    assert m5.text == "yo"
    assert m5.opens_thread is True

    m_clean = ChatMessageOut.model_validate(
        {"user": "u6", "text": "solid parry ngl"}
    )
    assert m_clean.text == "solid parry ngl"
    assert m_clean.opens_thread is False


def test_parse_llm_response_repairs_unescaped_windows_backslashes() -> None:
    from ai.client import parse_llm_response

    raw1 = r'{"scene_summary":"Editing D:\Programming\python\StreamSim\ai\prompts.py in VS Code","hype_delta":0,"messages":[{"user":"dev_fan","text":"clean refactor"}]}'
    r1 = parse_llm_response(raw1)
    assert "D:\\Programming\\python\\StreamSim\\ai\\prompts.py" in r1.scene_summary
    assert len(r1.messages) == 1
    assert r1.messages[0].text == "clean refactor"

    raw2 = r'{"scene_summary":"Opened C:\Users\Misterio\file.txt and C:\users\demo","messages":[{"user":"u1","text":"nice"}]}'
    r2 = parse_llm_response(raw2)
    assert "C:\\Users\\Misterio\\file.txt" in r2.scene_summary
    assert "C:\\users\\demo" in r2.scene_summary

    # Properly escaped paths and \uXXXX Unicode escapes remain intact
    raw3 = '{"scene_summary":"C:\\\\Work\\\\test \\u043f\\u0440\\u0438\\u0432\\u0435\\u0442","messages":[]}'
    r3 = parse_llm_response(raw3)
    assert "C:\\Work\\test привет" == r3.scene_summary


def test_atomic_write_text_and_shared_constants(tmp_path: Path) -> None:
    import config
    from core import cast, engine, pacing, progression, state

    target = tmp_path / "nested" / "data.json"
    config.atomic_write_text(target, '{"v":1}')
    assert target.read_text(encoding="utf-8") == '{"v":1}'
    assert not (tmp_path / "nested" / "data.json.tmp").exists()

    config.atomic_write_text(target, '{"v":2}')
    assert target.read_text(encoding="utf-8") == '{"v":2}'

    cfg = AppConfig()
    assert config.DEFAULT_API_BASE_URL == cfg.api_base_url
    assert config.DEFAULT_LLM_MODEL == cfg.model
    assert config.DEFAULT_SERVER_HOST == cfg.server_host
    assert config.DEFAULT_SERVER_PORT == cfg.server_port
    assert config.DEFAULT_CAPTURE_RESOLUTION == cfg.capture_resolution
    assert config.DEFAULT_CAPTURE_JPEG_QUALITY == cfg.capture_jpeg_quality
    assert config.DEFAULT_FRAME_DIFF_THRESHOLD == cfg.frame_diff_threshold
    assert config.DEFAULT_VAD_THRESHOLD == cfg.vad_threshold
    assert config.DEFAULT_VAD_SILENCE_SEC == cfg.vad_silence_sec
    assert config.DEFAULT_LLM_TIMEOUT_SEC == cfg.llm_timeout_sec
    assert config.DEFAULT_API_COOLDOWN_SEC == cfg.api_cooldown_sec

    assert len(cast.CHAT_PALETTE_COLORS) >= 6
    assert cast._NEWCOMER_COLORS is cast.CHAT_PALETTE_COLORS
    assert pacing._ECHO_COLORS is cast.CHAT_PALETTE_COLORS
    assert engine._AMBIENT_COLORS is cast.CHAT_PALETTE_COLORS

    assert state.BASELINE_HYPE == 20
    assert state.DEFAULT_STARTING_VIEWERS == 128
    assert state.DEFAULT_THREAD_TTL_SEC == 90.0
    assert state.DUPLICATE_JACCARD_THRESHOLD == 0.85

    assert pacing.HYPE_TRAIN_THRESHOLD == 80
    assert progression.HYPE_TRAIN_THRESHOLD == 80
    assert progression.DEFAULT_VIEWER_CEILING == progression.CHANNEL_RANKS[0]["viewer_ceiling"]
