from __future__ import annotations

import asyncio
import io
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import numpy as np
import pytest
from PIL import Image

from ai.client import LLMClient, parse_llm_response
from ai.prompts import (
    DEFAULT_CORE_REALISM,
    DEFAULT_MEMORY_RULES,
    MAX_PROMPT_RECENT_MESSAGES,
    MAX_PROMPT_RECENT_SCENES,
    build_system_prompt,
    build_user_context,
    get_default_prompts,
)
from ai.schemas import Archetype, LLMResponse
from config import AppConfig, PromptOverrides, WidgetLayout
from ai.stt import (
    MAX_STT_LOG,
    SUPPORTED_LOCAL_WHISPER_MODELS,
    SpeechToText,
    build_stt_initial_prompt,
    normalize_audio_gain,
    resolve_stt_language,
)
from capture.audio import AudioCapturer, compute_rms, compute_vad_rms
from capture.screen import ScreenCapturer, resolve_capture_size, widget_layout_to_rects
from core.cast import CastManager
from core.engine import StreamEngine
from core.event_bus import EventBus
from core.features.registry import FeatureRegistry
from core.memory import StreamMemory
from core.state import StreamState


def _make_fake_mss(frames: list[np.ndarray]):
    idx = {"i": 0}
    sct = MagicMock()
    sct.monitors = [
        {"left": 0, "top": 0, "width": 1920, "height": 1080},
        {"left": 0, "top": 0, "width": 1920, "height": 1080},
    ]

    def grab(_mon):
        arr = frames[min(idx["i"], len(frames) - 1)]
        idx["i"] += 1
        h, w, _ = arr.shape
        return SimpleNamespace(size=(w, h), bgra=arr.tobytes())

    sct.grab.side_effect = grab
    return sct


def test_screen_capturer_reuses_mss_and_skips_identical_frames() -> None:
    f1 = np.zeros((108, 192, 4), dtype=np.uint8)
    f2 = np.zeros((108, 192, 4), dtype=np.uint8)
    f3 = np.full((108, 192, 4), 240, dtype=np.uint8)

    factory_calls = 0

    def factory():
        nonlocal factory_calls
        factory_calls += 1
        return _make_fake_mss([f1, f2, f3])

    cap = ScreenCapturer(mss_factory=factory, diff_threshold=0.02)
    b1, skipped1 = cap.capture_if_changed(monitor_index=1)
    b2, skipped2 = cap.capture_if_changed(monitor_index=1)
    b3, skipped3 = cap.capture_if_changed(monitor_index=1)

    assert factory_calls == 1
    assert skipped1 is False and b1 is not None
    assert skipped2 is True and b2 is None
    assert skipped3 is False and b3 is not None
    # Verify JPEG header & size <= 1024x576
    assert b3[:2] == b"\xff\xd8"
    cap.close()


def _make_tone(freq_hz: float, amp: float = 0.35, n: int = 1600, sr: int = 16000) -> np.ndarray:
    t = np.arange(n, dtype=np.float32) / float(sr)
    return (amp * np.sin(2.0 * np.pi * freq_hz * t)).astype(np.float32)


def test_audio_rms_and_vad_hangover_plus_15s_cap() -> None:
    silence = np.zeros(1600, dtype=np.float32)
    speech = _make_tone(440.0, amp=0.35)
    assert compute_rms(silence) == 0.0
    assert compute_rms(np.full(1600, 0.25, dtype=np.float32)) == pytest.approx(0.25, rel=1e-3)

    emitted: list[np.ndarray] = []
    vad = AudioCapturer(
        sample_rate=16000,
        chunk_samples=1600,
        vad_threshold=0.02,
        silence_sec=0.2,
        max_utterance_sec=15.0,
        on_utterance=emitted.append,
    )

    # Pre-speech silence + 3 speech chunks (0.3s) + hangover silence -> 1 utterance
    vad.process_chunk(silence)
    vad.process_chunk(speech)
    vad.process_chunk(speech)
    vad.process_chunk(speech)
    vad.process_chunk(silence)
    vad.process_chunk(silence)
    vad.process_chunk(silence)
    assert len(emitted) == 1
    assert emitted[0].dtype == np.float32

    # Continuous speech > 15s -> hard cap flushes utterance
    emitted.clear()
    for _ in range(155):  # 155 * 0.1s = 15.5s
        vad.process_chunk(speech)
    assert len(emitted) == 1
    assert len(emitted[0]) <= 15 * 16000 + 1600


def test_screen_capturer_fallback_overlay_mask_ignores_diff_and_redacts_jpeg() -> None:
    f1 = np.full((108, 192, 4), 20, dtype=np.uint8)
    f1[:, :, 3] = 255
    f2 = f1.copy()
    # Change ONLY inside masked overlay region (x >= 120)
    f2[:, 120:, :3] = 250

    # Change background outside mask (x < 120)
    f3 = f2.copy()
    f3[:, :120, :3] = 200

    cap = ScreenCapturer(
        mss_factory=lambda: _make_fake_mss([f1, f2, f3]),
        diff_threshold=0.02,
        overlay_mask_provider=lambda w, h: [(120, 0, w, h)],
    )
    b1, skipped1 = cap.capture_if_changed(monitor_index=1)
    b2, skipped2 = cap.capture_if_changed(monitor_index=1)
    b3, skipped3 = cap.capture_if_changed(monitor_index=1)

    assert skipped1 is False and b1 is not None
    assert skipped2 is True and b2 is None
    assert skipped3 is False and b3 is not None

    img = Image.open(io.BytesIO(b3)).convert("RGB")
    arr = np.asarray(img)
    assert img.size == (1280, 720)
    # Scaled x=120/192 * 1280 = 800 -> masked right region should be dark neutral, left bright
    assert arr[50, 100].mean() > 150
    assert arr[50, 1000].max() < 30

    rects = widget_layout_to_rects(WidgetLayout(), 1920, 1080)
    assert len(rects) == 5
    for x1, y1, x2, y2 in rects:
        assert 0 <= x1 < x2 <= 1920
        assert 0 <= y1 < y2 <= 1080
    cap.close()


def test_screen_capturer_configurable_resolution_and_jpeg_quality(tmp_data_dir: Path) -> None:
    cfg_default = AppConfig()
    assert cfg_default.capture_resolution == "1280x720"
    assert cfg_default.capture_jpeg_quality == 72
    assert resolve_capture_size("960x540") == (960, 540)
    assert resolve_capture_size("1600x900") == (1600, 900)

    rng = np.random.default_rng(7)
    frame = rng.integers(0, 255, size=(1080, 1920, 4), dtype=np.uint8)
    frame[:, :, 3] = 255

    cap_low = ScreenCapturer(
        mss_factory=lambda: _make_fake_mss([frame]),
        target_size=resolve_capture_size("960x540"),
        jpeg_quality=45,
    )
    b_low, _ = cap_low.capture_if_changed(monitor_index=1, force=True)
    cap_low.close()

    cap_high = ScreenCapturer(
        mss_factory=lambda: _make_fake_mss([frame]),
        target_size=resolve_capture_size("1600x900"),
        jpeg_quality=85,
    )
    b_high, _ = cap_high.capture_if_changed(monitor_index=1, force=True)
    cap_high.close()

    assert b_low is not None and b_high is not None
    assert Image.open(io.BytesIO(b_low)).size == (960, 540)
    assert Image.open(io.BytesIO(b_high)).size == (1600, 900)
    assert len(b_high) > len(b_low)

    bus = EventBus()
    engine = StreamEngine(
        config=cfg_default,
        state=StreamState(),
        cast=CastManager(bus=bus),
        memory=StreamMemory(),
        registry=FeatureRegistry(),
        bus=bus,
        screen=ScreenCapturer(),
    )
    engine.apply_config(AppConfig(capture_resolution="1600x900", capture_jpeg_quality=82))
    assert engine.screen is not None
    assert engine.screen.target_size == (1600, 900)
    assert engine.screen.jpeg_quality == 82


def test_screen_capturer_zonal_and_color_aware_diff() -> None:
    # 1. Pure Red-channel flash (Green and Blue unchanged) must trigger capture
    f1 = np.full((108, 192, 4), 10, dtype=np.uint8)
    f1[:, :, 3] = 255
    f2_red = f1.copy()
    f2_red[:, :, 2] = 180

    cap_red = ScreenCapturer(mss_factory=lambda: _make_fake_mss([f1, f2_red]), diff_threshold=0.02)
    _, skip1 = cap_red.capture_if_changed(monitor_index=1)
    b2, skip2 = cap_red.capture_if_changed(monitor_index=1)
    assert skip1 is False
    assert skip2 is False and b2 is not None
    cap_red.close()

    # 2. Small localized corner tile change (1/16 of screen) triggers via zonal max even when global mean < threshold
    z1 = np.full((108, 192, 4), 20, dtype=np.uint8)
    z1[:, :, 3] = 255
    z2 = z1.copy()
    z2[:27, :48, :3] = 70  # global delta ~ (50/255)/16 = 0.012 < 0.02, tile delta ~ 0.196 >> 0.04
    z3 = z2.copy()
    z3[:, 120:, :3] = 240  # change ONLY inside overlay mask

    cap_zone = ScreenCapturer(
        mss_factory=lambda: _make_fake_mss([z1, z2, z3]),
        diff_threshold=0.02,
        overlay_mask_provider=lambda w, h: [(120, 0, w, h)],
    )
    _, s1 = cap_zone.capture_if_changed(monitor_index=1)
    b_zone, s2 = cap_zone.capture_if_changed(monitor_index=1)
    b_mask, s3 = cap_zone.capture_if_changed(monitor_index=1)
    assert s1 is False
    assert s2 is False and b_zone is not None
    assert s3 is True and b_mask is None
    cap_zone.close()


def test_stt_gain_normalization_boosts_quiet_and_clamps_noise() -> None:
    quiet = _make_tone(440.0, amp=0.010)
    norm_q = normalize_audio_gain(quiet)
    assert compute_rms(norm_q) >= 0.06
    assert float(np.max(np.abs(norm_q))) <= 0.95

    near_silent = _make_tone(440.0, amp=0.0004)
    norm_n = normalize_audio_gain(near_silent, max_gain=12.0)
    assert compute_rms(norm_n) / compute_rms(near_silent) <= 12.1

    zeros = np.zeros(1600, dtype=np.float32)
    assert np.all(normalize_audio_gain(zeros) == 0.0)

    loud = _make_tone(440.0, amp=0.95)
    norm_l = normalize_audio_gain(loud)
    assert float(np.max(np.abs(norm_l))) <= 1.0


def test_adaptive_vad_tracks_ambient_noise_floor_and_honors_manual_floor() -> None:
    ambient = _make_tone(440.0, amp=0.0055)  # RMS ~ 0.0039 < 0.005
    slightly_louder_noise = _make_tone(440.0, amp=0.009)  # RMS ~ 0.0064 > 0.005
    real_speech = _make_tone(440.0, amp=0.030)  # RMS ~ 0.0212

    emitted: list[np.ndarray] = []
    vad = AudioCapturer(
        sample_rate=16000,
        chunk_samples=1600,
        vad_threshold=0.005,
        silence_sec=0.2,
        adaptive_vad=True,
        on_utterance=emitted.append,
    )
    for _ in range(12):
        vad.process_chunk(ambient)
    assert vad.noise_floor > 0.003
    assert vad.effective_threshold > 0.005

    for _ in range(4):
        vad.process_chunk(slightly_louder_noise)
    for _ in range(3):
        vad.process_chunk(ambient)
    assert emitted == []

    for _ in range(4):
        vad.process_chunk(real_speech)
    for _ in range(3):
        vad.process_chunk(ambient)
    assert len(emitted) == 1

    vad_static = AudioCapturer(vad_threshold=0.005, adaptive_vad=False)
    for _ in range(10):
        vad_static.process_chunk(ambient)
    assert vad_static.effective_threshold == pytest.approx(0.005)


async def test_faster_whisper_auto_language_initial_prompt_and_vad_filter(tmp_data_dir: Path) -> None:
    assert resolve_stt_language("auto") is None
    assert resolve_stt_language("ru") == "ru"

    prompt = build_stt_initial_prompt(category="Elden Ring", topic="Malenia no-hit", streamer_name="NovaLive")
    assert "Elden Ring" in prompt
    assert "Malenia no-hit" in prompt
    assert "NovaLive" in prompt

    quiet = _make_tone(440.0, amp=0.010)
    fake_whisper = MagicMock()
    fake_whisper.transcribe.return_value = ([SimpleNamespace(text="gg no hit")], None)

    stt = SpeechToText(stt_mode="local", stt_language="auto", local_model=fake_whisper)
    text, wav = await stt.transcribe_or_wav(quiet, sample_rate=16000, initial_prompt=prompt)
    assert text == "gg no hit"
    assert wav is None

    call_args = fake_whisper.transcribe.call_args
    passed_audio = call_args.args[0]
    assert compute_rms(passed_audio) > compute_rms(quiet)
    assert call_args.kwargs["language"] is None
    assert call_args.kwargs["vad_filter"] is True
    assert call_args.kwargs["initial_prompt"] == prompt

    log = stt.get_activity_log()
    assert len(log) == 1
    assert log[0]["mode"] == "local"
    assert log[0]["text"] == "gg no hit"
    assert log[0]["error"] == ""

    # Engine passes contextual initial_prompt into stt.transcribe_or_wav
    bus = EventBus()
    state = StreamState()
    state.stream_context.category = "Elden Ring"
    state.stream_context.topic = "Malenia"
    mock_stt = MagicMock()
    mock_stt.transcribe_or_wav = AsyncMock(return_value=("nice dodge", None))
    mock_client = MagicMock()
    mock_client.can_call.return_value = True
    mock_client.analyze = AsyncMock(return_value=LLMResponse())
    mock_screen = MagicMock()
    mock_screen.capture_if_changed.return_value = (None, True)

    engine = StreamEngine(
        config=AppConfig(api_key="k", streamer_name="NovaLive"),
        state=state,
        cast=CastManager(bus=bus),
        memory=StreamMemory(),
        registry=FeatureRegistry(),
        bus=bus,
        client=mock_client,
        stt=mock_stt,
        screen=mock_screen,
    )
    engine._speech_queue.put_nowait(quiet)
    await engine._run_live_tick()
    assert "Elden Ring" in mock_stt.transcribe_or_wav.call_args.kwargs["initial_prompt"]
    assert "NovaLive" in mock_stt.transcribe_or_wav.call_args.kwargs["initial_prompt"]


async def test_llm_client_configurable_timeout_and_post_completion_cooldown(
    tmp_data_dir: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from pydantic import ValidationError

    assert AppConfig().llm_timeout_sec == 25.0
    assert AppConfig(llm_timeout_sec=60.0).llm_timeout_sec == 60.0
    with pytest.raises(ValidationError):
        AppConfig(llm_timeout_sec=2.0)
    with pytest.raises(ValidationError):
        AppConfig(llm_timeout_sec=150.0)

    bus = EventBus()
    engine = StreamEngine(
        config=AppConfig(llm_timeout_sec=35.0),
        state=StreamState(),
        cast=CastManager(bus=bus),
        memory=StreamMemory(),
        registry=FeatureRegistry(),
        bus=bus,
    )
    assert engine.client.timeout_sec == 35.0
    engine.apply_config(AppConfig(llm_timeout_sec=75.0))
    assert engine.client.timeout_sec == 75.0

    # Controlled monotonic clock to verify post-completion cooldown after slow response
    now = [100.0]
    monkeypatch.setattr("ai.client.time.monotonic", lambda: now[0])

    mock_sdk = MagicMock()
    mock_sdk.chat = MagicMock()
    mock_sdk.chat.completions = MagicMock()

    async def slow_create(**_kwargs):
        now[0] += 8.0  # 8s response > 4.5s cooldown
        return SimpleNamespace(
            choices=[SimpleNamespace(message=SimpleNamespace(content='{"scene_summary": "ok", "messages": []}'))]
        )

    mock_sdk.chat.completions.create = AsyncMock(side_effect=slow_create)
    client = LLMClient(
        base_url="http://127.0.0.1:11434/v1",
        api_key="",
        model="llava",
        cooldown_sec=4.5,
        timeout_sec=30.0,
        sdk_client=mock_sdk,
    )
    await client.analyze("sys", {})
    # At t=108.0 (immediately after completion), cooldown must STILL block!
    assert client.can_call() is False
    assert client.last_error == ""
    assert client.last_timed_out is False

    now[0] += 4.4
    assert client.can_call() is False
    now[0] += 0.2
    assert client.can_call() is True

    # Timeout path also sets cooldown at completion and records telemetry
    async def timeout_create(**_kwargs):
        now[0] += 20.0
        raise asyncio.TimeoutError()

    mock_sdk.chat.completions.create = AsyncMock(side_effect=timeout_create)
    await client.analyze("sys", {})
    assert client.can_call() is False
    assert client.last_timed_out is True
    assert "timeout" in client.last_error.lower()
    dbg = client.get_debug_status()
    assert dbg["last_timed_out"] is True
    assert dbg["timeout_sec"] == 30.0


async def test_compact_system_prompt_and_slim_user_context(tmp_data_dir: Path) -> None:
    reg = FeatureRegistry()
    sys_p = build_system_prompt(reg, emotes=["KEKW"])
    assert "OUTPUT FORMAT: Respond with STRICT valid JSON" in sys_p
    assert "SINGLE compact line" in sys_p
    assert "1 concise sentence" in sys_p.lower() or "concise 1-sentence" in sys_p.lower()
    assert '"events":[...]' in sys_p
    assert '"opens_thread":true' in sys_p
    for removed in ("next_focus", "visual_focus", "opens_thread:false"):
        assert removed not in sys_p
    for optional_obj in ("stream_context_update", "interaction_updates", "memorable_moment", "events"):
        assert optional_obj in sys_p

    state = StreamState()
    cast = CastManager()
    seeded_reg = next(k for k, v in cast.viewers.items() if v.tier.value == "regular")
    state.add_message(
        {
            "user": seeded_reg,
            "tier": "regular",
            "badges": ["founder", "sub"],
            "color": "#FF4500",
            "text": "nice play",
            "is_echo": False,
        }
    )
    for _ in range(3):
        cast.upsert_from_message("no_notes_fam", archetype=Archetype.CURIOUS, color="#DAA520")

    mem = StreamMemory()
    mem.add_memory("Clipped a funny fail", tags=["fail"], importance=4)

    ctx = build_user_context(state=state, cast=cast, memory=mem, registry=reg)
    assert ctx["recent_messages"] == [f"{seeded_reg}: nice play"]
    for kv in ctx["known_viewers"]:
        assert {"user", "tier", "archetype", "presence"}.issubset(kv.keys())
        for dropped in ("color", "badges", "voice_style", "messages_seen", "streamer_replies", "total_donated", "last_seen_ago_sec", "can_use_long_term_memories"):
            assert dropped not in kv
        if kv["user"] == "no_notes_fam":
            assert "personal_notes" not in kv
        elif kv["user"] == seeded_reg:
            assert "personal_notes" in kv

    assert "memory_access_policy" not in ctx
    assert ctx["long_term_memories"] == [{"summary": "Clipped a funny fail"}]
    assert "tags" not in ctx["long_term_memories"][0]

    # Verify LLMClient sends compact JSON without spaces after commas/colons
    mock_sdk = MagicMock()
    mock_sdk.chat = MagicMock()
    mock_sdk.chat.completions = MagicMock()
    mock_sdk.chat.completions.create = AsyncMock(
        return_value=SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content='{"scene_summary":"ok","messages":[]}'))])
    )
    c = LLMClient(base_url="http://127.0.0.1:11434/v1", api_key="", model="llava", sdk_client=mock_sdk)
    await c.analyze(sys_p, ctx)
    sent_text = mock_sdk.chat.completions.create.call_args.kwargs["messages"][1]["content"][0]["text"]
    assert ',"' in sent_text and '":' in sent_text
    assert ', "' not in sent_text


async def test_vision_detail_and_image_before_text_modality_order(tmp_data_dir: Path) -> None:
    assert AppConfig().vision_detail == "high"
    assert AppConfig(vision_detail="auto").vision_detail == "auto"

    bus = EventBus()
    engine = StreamEngine(
        config=AppConfig(vision_detail="auto"),
        state=StreamState(),
        cast=CastManager(bus=bus),
        memory=StreamMemory(),
        registry=FeatureRegistry(),
        bus=bus,
    )
    assert engine.client.vision_detail == "auto"
    engine.apply_config(AppConfig(vision_detail="low"))
    assert engine.client.vision_detail == "low"

    mock_sdk = MagicMock()
    mock_sdk.chat = MagicMock()
    mock_sdk.chat.completions = MagicMock()
    mock_sdk.chat.completions.create = AsyncMock(
        return_value=SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content='{"scene_summary":"ok","messages":[]}'))])
    )
    client = LLMClient(
        base_url="http://127.0.0.1:11434/v1",
        api_key="",
        model="gemma4",
        vision_detail="high",
        sdk_client=mock_sdk,
    )
    await client.analyze("sys", {"k": "v"}, jpeg_bytes=b"\xff\xd8fake", wav_bytes=b"RIFFwave")

    user_parts = mock_sdk.chat.completions.create.call_args.kwargs["messages"][1]["content"]
    assert len(user_parts) == 3
    assert user_parts[0]["type"] == "image_url"
    assert user_parts[0]["image_url"]["detail"] == "high"
    assert user_parts[1]["type"] == "text"
    assert user_parts[2]["type"] == "input_audio"
    assert client.get_debug_status()["vision_detail"] == "high"


def test_vad_rejects_single_spike_short_clip_and_low_freq_rumble_preserves_prespeech() -> None:
    silence = np.zeros(1600, dtype=np.float32)
    voice = _make_tone(440.0, amp=0.35)
    sub_rumble = _make_tone(30.0, amp=0.12)  # raw RMS ~0.085, well above 0.010

    assert AppConfig().vad_threshold == 0.005
    assert AppConfig(vad_threshold=0.0005).vad_threshold == 0.0005
    assert AudioCapturer().highpass_hz == 70.0
    assert compute_vad_rms(sub_rumble) < 0.01

    emitted: list[np.ndarray] = []
    vad = AudioCapturer(
        sample_rate=16000,
        chunk_samples=1600,
        vad_threshold=0.015,
        silence_sec=0.2,
        min_trigger_chunks=2,
        min_speech_sec=0.3,
        on_utterance=emitted.append,
    )

    # 1. Isolated single-chunk spike does not trigger speaking
    vad.process_chunk(silence)
    vad.process_chunk(voice)
    assert vad.is_speaking is False
    vad.process_chunk(silence)
    vad.process_chunk(silence)
    vad.process_chunk(silence)
    assert emitted == []

    # 2. Very short 2-chunk noise (0.2s < 0.3s min_speech_sec) is discarded
    vad.process_chunk(voice)
    vad.process_chunk(voice)
    vad.process_chunk(silence)
    vad.process_chunk(silence)
    vad.process_chunk(silence)
    assert emitted == []

    # 3. Low-frequency 30 Hz sub-rumble is attenuated and does not trigger
    for _ in range(10):
        vad.process_chunk(sub_rumble)
    for _ in range(5):
        vad.process_chunk(silence)
    assert emitted == []

    # 4. Quiet conversational male voice (100 Hz fundamental, amp=0.010 -> raw RMS ~0.0071) triggers reliably
    male_voice = _make_tone(100.0, amp=0.010)
    assert compute_vad_rms(male_voice) >= 0.85 * compute_rms(male_voice)
    vad_male = AudioCapturer(
        sample_rate=16000,
        chunk_samples=1600,
        silence_sec=0.2,
        on_utterance=emitted.append,
    )
    vad_male.process_chunk(silence)
    for _ in range(4):
        vad_male.process_chunk(male_voice)
    assert vad_male.is_speaking is True
    for _ in range(3):
        vad_male.process_chunk(silence)
    assert len(emitted) == 1
    emitted.clear()

    # 5. Real 0.4s speech preserves pre-speech marker chunks intact
    marker1 = _make_tone(440.0, amp=0.005)
    marker2 = _make_tone(440.0, amp=0.006)
    vad2 = AudioCapturer(
        sample_rate=16000,
        chunk_samples=1600,
        vad_threshold=0.02,
        silence_sec=0.2,
        pre_speech_chunks=4,
        on_utterance=emitted.append,
    )
    vad2.process_chunk(marker1)
    vad2.process_chunk(marker2)
    for _ in range(4):
        vad2.process_chunk(voice)
    for _ in range(3):
        vad2.process_chunk(silence)
    assert len(emitted) == 1
    assert np.allclose(emitted[0][:1600], marker1, atol=1e-5)
    assert np.allclose(emitted[0][1600:3200], marker2, atol=1e-5)


def test_vad_silence_sec_hot_reload_via_property_and_engine(tmp_data_dir: Path) -> None:
    silence = np.zeros(1600, dtype=np.float32)
    voice = _make_tone(440.0, amp=0.35)
    emitted: list[np.ndarray] = []

    vad = AudioCapturer(
        sample_rate=16000,
        chunk_samples=1600,
        vad_threshold=0.02,
        silence_sec=0.8,
        on_utterance=emitted.append,
    )
    cfg = AppConfig(vad_threshold=0.02, vad_silence_sec=0.2)
    engine = StreamEngine(
        config=cfg,
        state=StreamState(),
        cast=CastManager(),
        memory=StreamMemory(),
        registry=FeatureRegistry(),
        bus=EventBus(),
        audio=vad,
    )

    # Hot-reload to 0.2s hangover
    engine.apply_config(cfg)
    for _ in range(4):
        vad.process_chunk(voice)
    vad.process_chunk(silence)
    vad.process_chunk(silence)
    assert len(emitted) == 1

    # Hot-reload to 0.5s hangover
    cfg2 = AppConfig(vad_threshold=0.02, vad_silence_sec=0.5)
    engine.apply_config(cfg2)
    for _ in range(4):
        vad.process_chunk(voice)
    vad.process_chunk(silence)
    vad.process_chunk(silence)
    assert len(emitted) == 1  # Still waiting for 0.5s
    vad.process_chunk(silence)
    vad.process_chunk(silence)
    vad.process_chunk(silence)
    assert len(emitted) == 2


def test_prompts_static_system_and_dynamic_user_context(tmp_data_dir: Path) -> None:
    reg = FeatureRegistry()
    sys_prompt_1 = build_system_prompt(reg, emotes=["KEKW", "PogChamp"])
    sys_prompt_2 = build_system_prompt(reg, emotes=["KEKW", "PogChamp"])
    assert sys_prompt_1 == sys_prompt_2
    assert "KEKW" in sys_prompt_1
    assert "PogChamp" in sys_prompt_1

    state = StreamState()
    state.stream_context.category = "Celeste"
    state.stream_context.topic = "Farewell deathless"
    state.add_scene("Died on last screen")
    state.add_speech("noooo I missed the dash")
    state.add_message({"user": "GigaWhale42", "text": "RIP"})
    state.add_pending_thread("berlin_pixel", "how many hours in celeste?")

    cast = CastManager()
    mem = StreamMemory()
    mem.add_memory("Streamer promised 10 pushups per death", tags=["celeste", "pushups"], importance=5)

    user_ctx = build_user_context(
        state=state,
        cast=cast,
        memory=mem,
        registry=reg,
        query="celeste death pushups",
    )
    assert user_ctx["stream_context"]["category"] == "Celeste"
    assert len(user_ctx["recent_scenes"]) == 1
    assert len(user_ctx["recent_speeches"]) == 1
    assert len(user_ctx["recent_messages"]) == 1
    assert len(user_ctx["pending_threads"]) == 1
    assert len(user_ctx["known_viewers"]) >= 3
    assert "pushups" in user_ctx["long_term_memories"][0]["summary"]


def test_prompts_chatter_conversations_memory_scoping_and_language(tmp_data_dir: Path) -> None:
    reg = FeatureRegistry()
    ru_1 = build_system_prompt(reg, emotes=["KEKW", "PogChamp"], chat_language="ru")
    ru_2 = build_system_prompt(reg, emotes=["KEKW", "PogChamp"], chat_language="ru")
    assert ru_1 == ru_2
    assert "Russian" in ru_1
    assert "@mention" in ru_1

    state = StreamState()
    cast = CastManager()
    mem = StreamMemory()
    mem.add_memory("Inside joke", tags=["lore"], importance=5)

    for _ in range(3):
        cast.upsert_from_message("only_familiar", archetype=Archetype.CURIOUS, color="#DAA520")

    ctx = build_user_context(state=state, cast=cast, memory=mem, registry=reg, include_streamers=False)
    assert "suggested_newcomer_handles" in ctx
    assert len(ctx["suggested_newcomer_handles"]) >= 3
    assert "memory_access_policy" not in ctx
    by_user = {kv["user"]: kv for kv in ctx["known_viewers"]}
    assert by_user["only_familiar"]["tier"] == "familiar"
    assert "known_viewers" in DEFAULT_MEMORY_RULES
    assert "memory_access_policy" not in DEFAULT_MEMORY_RULES


def test_prompts_streamer_profile_and_editable_overrides() -> None:
    from core.features.echo_burst import EchoBurstFeature

    reg = FeatureRegistry()
    reg.register(EchoBurstFeature())
    defaults = get_default_prompts(reg)
    for k in ("core_realism", "username_rules", "conversation_rules", "memory_rules", "feature_rules"):
        assert k in defaults and len(defaults[k]) > 10

    p1 = build_system_prompt(
        reg,
        emotes=["KEKW"],
        streamer_name="NovaLive",
        streamer_bio="Cozy indie speedrunner",
    )
    p2 = build_system_prompt(
        reg,
        emotes=["KEKW"],
        streamer_name="NovaLive",
        streamer_bio="Cozy indie speedrunner",
    )
    assert p1 == p2
    assert "NovaLive" in p1
    assert "Cozy indie speedrunner" in p1
    assert "baseline channel identity" in p1

    overridden = build_system_prompt(
        reg,
        emotes=["KEKW"],
        prompt_overrides=PromptOverrides(core_realism="CUSTOM_CORE_BLOCK"),
    )
    assert "CUSTOM_CORE_BLOCK" in overridden
    assert "OUTPUT FORMAT: Respond with STRICT valid JSON" in overridden


def test_defensive_json_parser_handles_fences_prose_and_garbage() -> None:
    fenced = '```json\n{"scene_summary": "boss fight", "hype_delta": 10, "messages": []}\n```'
    parsed = parse_llm_response(fenced)
    assert parsed.scene_summary == "boss fight"
    assert parsed.hype_delta == 10

    prose = 'Sure! Here is the response:\n{"scene_summary": "clutch win", "hype_delta": 15, "messages": []}\nHope that helps!'
    parsed_prose = parse_llm_response(prose)
    assert parsed_prose.scene_summary == "clutch win"
    assert parsed_prose.hype_delta == 15

    broken = parse_llm_response("not valid json at all {{{")
    assert isinstance(broken, LLMResponse)
    assert broken.messages == []


async def test_llm_client_cooldown_timeout_and_wav_audio() -> None:
    mock_sdk = MagicMock()
    mock_sdk.chat = MagicMock()
    mock_sdk.chat.completions = MagicMock()
    mock_sdk.chat.completions.create = AsyncMock(side_effect=asyncio.TimeoutError())

    client = LLMClient(
        base_url="http://127.0.0.1:20128/v1",
        api_key="test",
        model="gpt-4o-mini",
        cooldown_sec=4.5,
        sdk_client=mock_sdk,
    )
    resp = await client.analyze("sys", {"hello": "world"}, wav_bytes=b"RIFFdemoWAVE")
    assert isinstance(resp, LLMResponse)
    assert resp.messages == []
    sent_messages = mock_sdk.chat.completions.create.call_args.kwargs["messages"]
    user_parts = sent_messages[1]["content"]
    assert any(part.get("type") == "input_audio" for part in user_parts)


async def test_stt_modes_api_local_direct_llm_disabled_auto() -> None:
    audio = np.full(16000, 0.1, dtype=np.float32)

    # 1. API mode succeeds
    mock_sdk = MagicMock()
    mock_sdk.audio = MagicMock()
    mock_sdk.audio.transcriptions = MagicMock()
    mock_sdk.audio.transcriptions.create = AsyncMock(return_value=SimpleNamespace(text="hello chat"))

    stt_api = SpeechToText(sdk_client=mock_sdk, stt_model="whisper-1", stt_mode="api")
    text, wav = await stt_api.transcribe_or_wav(audio, sample_rate=16000)
    assert text == "hello chat"
    assert wav is None

    # 2. Local mode calls faster-whisper with language
    fake_whisper = MagicMock()
    fake_whisper.transcribe.return_value = ([SimpleNamespace(text="local whisper")], None)
    stt_local = SpeechToText(stt_mode="local", stt_language="en", local_model=fake_whisper)
    text_loc, wav_loc = await stt_local.transcribe_or_wav(audio, sample_rate=16000)
    assert text_loc == "local whisper"
    assert wav_loc is None
    fake_whisper.transcribe.assert_called_once()

    # 3. Direct LLM mode returns wav_bytes without calling external STT
    stt_direct = SpeechToText(stt_mode="direct_llm")
    text_dir, wav_dir = await stt_direct.transcribe_or_wav(audio, sample_rate=16000)
    assert text_dir == ""
    assert wav_dir is not None and wav_dir[:4] == b"RIFF"

    # 4. Disabled mode returns empty
    stt_off = SpeechToText(stt_mode="disabled")
    text_off, wav_off = await stt_off.transcribe_or_wav(audio, sample_rate=16000)
    assert text_off == ""
    assert wav_off is None

    # 5. Auto mode falls back from failing API/local to wav_bytes
    mock_sdk.audio.transcriptions.create = AsyncMock(side_effect=RuntimeError("offline"))
    stt_auto = SpeechToText(
        sdk_client=mock_sdk,
        stt_mode="auto",
        stt_base_url="http://127.0.0.1:9999/v1",
        local_model=None,
    )
    stt_auto._get_local_model = lambda: None  # type: ignore[method-assign]
    text_auto, wav_auto = await stt_auto.transcribe_or_wav(audio, sample_rate=16000)
    assert text_auto == ""
    assert wav_auto is not None and wav_auto[:4] == b"RIFF"


def test_prompts_screen_unchanged_indicator(tmp_data_dir: Path) -> None:
    reg = FeatureRegistry()
    sys_prompt = build_system_prompt(reg, emotes=["KEKW"])
    assert "long_term_memories" in sys_prompt
    assert "streamer_just_spoke" in sys_prompt
    assert "hallucinat" in sys_prompt.lower()

    state = StreamState()
    cast = CastManager()
    mem = StreamMemory()

    ctx_unchanged = build_user_context(
        state=state,
        cast=cast,
        memory=mem,
        registry=reg,
        fresh_speech="what boss is next?",
        has_fresh_voice=True,
        screen_unchanged=True,
    )
    assert ctx_unchanged.get("streamer_just_spoke") == "what boss is next?"
    assert "reply_priority" not in ctx_unchanged
    assert ctx_unchanged.get("screen_unchanged") is True
    assert "screen_note" not in ctx_unchanged

    ctx_changed = build_user_context(
        state=state,
        cast=cast,
        memory=mem,
        registry=reg,
        screen_unchanged=False,
    )
    assert "screen_unchanged" not in ctx_changed
    assert "streamer_just_spoke" not in ctx_changed


async def test_stt_activity_log_records_history_and_caps_size() -> None:
    audio = np.full(8000, 0.1, dtype=np.float32)  # 0.5s
    fake_whisper = MagicMock()
    fake_whisper.transcribe.return_value = ([SimpleNamespace(text="hello stream")], None)

    stt_local = SpeechToText(stt_mode="local", local_model=fake_whisper)
    await stt_local.transcribe_or_wav(audio, sample_rate=16000)
    log_local = stt_local.get_activity_log()
    assert len(log_local) == 1
    assert log_local[0]["mode"] == "local"
    assert log_local[0]["duration_sec"] == pytest.approx(0.5, abs=0.05)
    assert log_local[0]["latency_ms"] >= 0.0
    assert log_local[0]["text"] == "hello stream"
    assert log_local[0]["error"] == ""
    assert "timestamp" in log_local[0]

    stt_direct = SpeechToText(stt_mode="direct_llm")
    await stt_direct.transcribe_or_wav(audio, sample_rate=16000)
    assert stt_direct.get_activity_log()[0]["text"] == "direct_llm WAV"

    mock_sdk = MagicMock()
    mock_sdk.audio = MagicMock()
    mock_sdk.audio.transcriptions = MagicMock()
    mock_sdk.audio.transcriptions.create = AsyncMock(side_effect=RuntimeError("api down"))
    stt_api = SpeechToText(sdk_client=mock_sdk, stt_mode="api")
    for _ in range(35):
        await stt_api.transcribe_or_wav(audio, sample_rate=16000)
    api_log = stt_api.get_activity_log()
    assert len(api_log) == MAX_STT_LOG
    assert "api down" in api_log[0]["error"]


def test_stt_multilingual_models_and_hot_reload(tmp_data_dir: Path) -> None:
    for m in ("tiny", "base", "small", "medium", "large-v3-turbo", "tiny.en", "base.en", "small.en"):
        assert m in SUPPORTED_LOCAL_WHISPER_MODELS

    bus = EventBus()
    cfg = AppConfig(local_whisper_model="tiny.en")
    engine = StreamEngine(
        config=cfg,
        state=StreamState(),
        cast=CastManager(bus=bus),
        memory=StreamMemory(),
        registry=FeatureRegistry(),
        bus=bus,
    )
    sentinel = MagicMock()
    engine.stt._local_model = sentinel

    # Unrelated config change preserves loaded local whisper model
    engine.apply_config(AppConfig(local_whisper_model="tiny.en", sfx_volume=0.5))
    assert engine.stt._local_model is sentinel

    # Changing local_whisper_model resets _local_model cleanly for lazy reload
    engine.apply_config(AppConfig(local_whisper_model="large-v3-turbo"))
    assert engine.stt.local_whisper_model == "large-v3-turbo"
    assert engine.stt._local_model is None


def test_visual_focus_removed_from_prompt_and_user_context(tmp_data_dir: Path) -> None:
    reg = FeatureRegistry()
    sys_p1 = build_system_prompt(reg, emotes=["KEKW"])
    sys_p2 = build_system_prompt(reg, emotes=["KEKW"])
    assert sys_p1 == sys_p2
    assert "next_focus" not in sys_p1
    assert "visual_focus" not in sys_p1
    assert "streamer_just_spoke" in sys_p1

    state = StreamState()
    cast = CastManager()
    mem = StreamMemory()

    ctx = build_user_context(state=state, cast=cast, memory=mem, registry=reg)
    assert "visual_focus" not in ctx
    assert not hasattr(state, "visual_focus")


def test_prompt_viewer_reaction_and_emote_budget_rules() -> None:
    reg = FeatureRegistry()
    assert "VIEWER REACTION" in DEFAULT_CORE_REALISM
    sys_p1 = build_system_prompt(reg, emotes=["KEKW", "PogChamp", "LULW", "Sadge"])
    sys_p2 = build_system_prompt(reg, emotes=["KEKW", "PogChamp", "LULW", "Sadge"])
    assert sys_p1 == sys_p2
    low = sys_p1.lower()
    assert "60" in sys_p1 and "70%" in sys_p1
    assert "sparingly" in low
    assert "открыл браузер" in low
    assert "терминал видим" in low
    assert "github loaded" in low
    assert "never put json keys or metadata" in low or "never leak" in low
    assert "SINGLE compact line" in sys_p1


def test_build_user_context_token_optimizations(tmp_data_dir: Path) -> None:
    assert MAX_PROMPT_RECENT_SCENES == 4
    assert MAX_PROMPT_RECENT_MESSAGES == 18

    reg = FeatureRegistry()
    state = StreamState()
    cast = CastManager()
    mem = StreamMemory()

    # 1. Empty lists are omitted completely
    empty_ctx = build_user_context(state=state, cast=cast, memory=mem, registry=reg)
    for omitted_key in (
        "recent_scenes",
        "recent_speeches",
        "recent_messages",
        "pending_threads",
        "long_term_memories",
        "memory_access_policy",
        "reply_priority",
        "screen_note",
    ):
        assert omitted_key not in empty_ctx
    assert "stream_context" in empty_ctx
    assert "live_state" in empty_ctx
    assert "feature_states" in empty_ctx

    # 2. Populated lists: recent_scenes capped to last 4, recent_messages capped to last 18 as "user: text"
    distinct_scenes = [
        "Opened Elden Ring main menu",
        "Entered Limgrave outside Church of Elleh",
        "Fighting Tree Sentinel on horseback",
        "Died to Tree Sentinel stomp",
        "Respawned at Site of Grace",
        "Switched to crafting menu",
        "Opened map to Stormveil Castle",
    ]
    for sc in distinct_scenes:
        state.add_scene(sc)
    for i in range(24):
        state.add_message({"user": f"user_{i}", "text": f"msg {i}"})
    state.add_speech("check this out")
    state.add_pending_thread("dante_btw", "what build?")
    mem.add_memory("Beat Malenia hitless", tags=["boss", "win"], importance=5)

    pop_ctx = build_user_context(
        state=state,
        cast=cast,
        memory=mem,
        registry=reg,
        query="Malenia",
        fresh_speech="check this out",
        has_fresh_voice=True,
        screen_unchanged=True,
    )
    assert [s["summary"] for s in pop_ctx["recent_scenes"]] == distinct_scenes[-4:]
    assert len(pop_ctx["recent_messages"]) == 18
    assert pop_ctx["recent_messages"] == [f"user_{i}: msg {i}" for i in range(6, 24)]
    assert len(pop_ctx["recent_speeches"]) == 1
    assert len(pop_ctx["pending_threads"]) == 1
    assert pop_ctx["long_term_memories"] == [{"summary": "Beat Malenia hitless"}]
    assert "tags" not in pop_ctx["long_term_memories"][0]
    # Internal memory entries still retain tags
    assert mem.entries[0].tags == ["boss", "win"]
    assert mem.retrieve("Malenia", top_k=1)[0]["tags"] == ["boss", "win"]

    assert pop_ctx["streamer_just_spoke"] == "check this out"
    assert pop_ctx["screen_unchanged"] is True
    for dropped_key in ("memory_access_policy", "reply_priority", "screen_note"):
        assert dropped_key not in pop_ctx

    # DEFAULT_MEMORY_RULES preserves tier-based scoping without memory_access_policy
    assert "newcomer" in DEFAULT_MEMORY_RULES
    assert "familiar" in DEFAULT_MEMORY_RULES
    assert "regular" in DEFAULT_MEMORY_RULES
    assert "personal_notes" in DEFAULT_MEMORY_RULES
    assert "long_term_memories" in DEFAULT_MEMORY_RULES


def test_active_window_info_sanitization_and_self_ignore() -> None:
    from capture.window_info import get_active_window_info, sanitize_window_title

    assert sanitize_window_title("YouTube - Google Chrome [Incognito]") == "YouTube - Google Chrome"
    assert sanitize_window_title("YouTube - Google Chrome - Incognito") == "YouTube - Google Chrome"
    assert sanitize_window_title("Docs - Microsoft Edge (InPrivate)") == "Docs - Microsoft Edge"
    assert sanitize_window_title("Private Browsing — Mozilla Firefox") == "Mozilla Firefox"
    assert sanitize_window_title("Поиск - Яндекс (Инкогнито)") == "Поиск - Яндекс"
    long_title = "A" * 100
    assert len(sanitize_window_title(long_title)) <= 80

    # Ignores StreamSim-AI's own PID or window title
    assert (
        get_active_window_info(
            get_foreground_hwnd=lambda: 10,
            get_window_title=lambda _h: "Elden Ring",
            get_window_pid=lambda _h: 9999,
            get_process_name=lambda _p: "eldenring.exe",
            own_pid=9999,
        )
        is None
    )
    assert (
        get_active_window_info(
            get_foreground_hwnd=lambda: 10,
            get_window_title=lambda _h: "StreamSim-AI Overlay",
            get_window_pid=lambda _h: 1234,
            get_process_name=lambda _p: "python.exe",
            own_pid=9999,
        )
        is None
    )

    info = get_active_window_info(
        get_foreground_hwnd=lambda: 10,
        get_window_title=lambda _h: "Hollow Knight - [InPrivate]",
        get_window_pid=lambda _h: 4444,
        get_process_name=lambda _p: "hollow_knight.exe",
        own_pid=9999,
    )
    assert info == {
        "process": "hollow_knight.exe",
        "title": "Hollow Knight",
        "raw_title": "Hollow Knight - [InPrivate]",
    }


def test_adaptive_voice_volume_classification() -> None:
    from capture.audio import AudioCapturer, classify_voice_volume

    # Initial utterances with noise-floor fallback
    assert classify_voice_volume(0.008, baseline_rms=0.0, noise_floor=0.002) == "whisper"
    assert classify_voice_volume(0.030, baseline_rms=0.0, noise_floor=0.002) == "normal"
    assert classify_voice_volume(0.120, baseline_rms=0.0, noise_floor=0.002) == "shouting"

    # Established baseline: relative dB classification
    assert classify_voice_volume(0.008, baseline_rms=0.03, noise_floor=0.002) == "whisper"
    assert classify_voice_volume(0.032, baseline_rms=0.03, noise_floor=0.002) == "normal"
    assert classify_voice_volume(0.080, baseline_rms=0.03, noise_floor=0.002) == "loud"
    assert classify_voice_volume(0.150, baseline_rms=0.03, noise_floor=0.002) == "shouting"

    emitted: list[np.ndarray] = []
    cap = AudioCapturer(
        sample_rate=16000,
        chunk_samples=1600,
        vad_threshold=0.005,
        silence_sec=0.1,
        min_speech_sec=0.1,
        adaptive_vad=False,
        on_utterance=emitted.append,
    )
    t = np.arange(1600, dtype=np.float32) / 16000.0
    # Feed normal-level utterances to establish baseline
    for _ in range(3):
        voiced = 0.04 * np.sin(2.0 * np.pi * 440.0 * t).astype(np.float32)
        cap.process_chunk(voiced)
        cap.process_chunk(voiced)
        cap.process_chunk(np.zeros(1600, dtype=np.float32))
    assert len(emitted) == 3
    assert cap.last_utterance_volume == "normal"

    # Loud / shouting utterance
    shout = 0.25 * np.sin(2.0 * np.pi * 440.0 * t).astype(np.float32)
    cap.process_chunk(shout)
    cap.process_chunk(shout)
    cap.process_chunk(np.zeros(1600, dtype=np.float32))
    assert len(emitted) == 4
    assert cap.last_utterance_volume in ("loud", "shouting")

    cap.reset_voice_baseline()
    assert cap._speech_rms_baseline == 0.0
    assert cap.last_utterance_volume == "normal"


def test_user_context_session_signals_timeline_and_expanded_windows(tmp_data_dir: Path) -> None:
    import time
    from datetime import datetime
    from ai.prompts import MAX_PROMPT_RECENT_SPEECHES, day_period_for_hour

    assert MAX_PROMPT_RECENT_SCENES == 4
    assert MAX_PROMPT_RECENT_SPEECHES == 9
    assert MAX_PROMPT_RECENT_MESSAGES == 18

    assert day_period_for_hour(8) == "morning"
    assert day_period_for_hour(14) == "afternoon"
    assert day_period_for_hour(19) == "evening"
    assert day_period_for_hour(2) == "late_night"

    reg = FeatureRegistry()
    state = StreamState()
    state.is_live = True
    state.session_started_at = time.time() - 750  # ~12 min uptime
    cast = CastManager()
    mem = StreamMemory()

    for i in range(11):
        state.add_speech(f"speech {i}")
    state.record_timeline_event("Just Chatting", "Intro")
    state.record_timeline_event("Just Chatting", "Intro")  # duplicate skipped
    state.record_timeline_event("Hades", "Heat 16")

    # Normal voice_volume is omitted; non-normal with speech is included
    ctx_norm = build_user_context(
        state=state,
        cast=cast,
        memory=mem,
        registry=reg,
        active_window={"process": "hades.exe", "title": "Hades"},
        fresh_speech="let's go",
        has_fresh_voice=True,
        voice_volume="normal",
        local_dt=datetime(2026, 12, 30, 23, 15),
    )
    assert "voice_volume" not in ctx_norm
    assert ctx_norm["active_window"] == {"process": "hades.exe", "title": "Hades"}
    assert ctx_norm["session"]["day_period"] == "late_night"
    assert ctx_norm["session"]["local_time"] == "23:15"
    assert ctx_norm["session"]["uptime_min"] >= 12
    assert "sec_since_last_speech" in ctx_norm["session"]
    assert len(ctx_norm["recent_speeches"]) == 9
    assert len(ctx_norm["session_timeline"]) == 2

    ctx_shout = build_user_context(
        state=state,
        cast=cast,
        memory=mem,
        registry=reg,
        fresh_speech="NO WAY!",
        has_fresh_voice=True,
        voice_volume="shouting",
        local_dt=datetime(2026, 12, 30, 9, 5),
    )
    assert ctx_shout["voice_volume"] == "shouting"
    assert ctx_shout["session"]["day_period"] == "morning"


def test_system_prompt_optional_shapes_activity_hierarchy_realism_and_asr() -> None:
    reg = FeatureRegistry()
    sys_p = build_system_prompt(reg, emotes=["KEKW", "PogChamp"])

    # Exact compact JSON key shapes for optional objects in OUTPUT FORMAT
    assert '"stream_context_update":{"should_update":true,"category":"...","topic":"...","vibe":"chill|chaotic|tryhard|funny"}' in sys_p
    assert '"memorable_moment":{"should_save":true,"summary":"...","tags":["..."],"importance":4}' in sys_p
    assert '"interaction_updates":[{"user":"handle","viewer_note":"...","loyalty_boost":3}]' in sys_p
    assert "SINGLE compact line" in sys_p

    # Primary activity hierarchy + sticky rule + no "what game is this?" when known
    low = sys_p.lower()
    assert "sticky" in low or "primary activity" in low
    assert "just chatting" in low
    assert "what game is this" in low
    assert "что за игра" in low

    # Voice delivery, RU/EN Twitch few-shot style, anti-cliché, and Whisper ASR tolerance
    assert "voice_volume" in sys_p
    assert "whisper" in low
    assert "asr" in low
    assert "clich" in low


def test_screen_activity_classification_and_can_skip_prompt_context(tmp_data_dir: Path) -> None:
    from capture.screen import classify_screen_activity
    from core.state import MAX_CONSECUTIVE_SKIPS

    # 1. Pure-NumPy screen activity classification on 36x64 px_diff array
    diff_static = np.zeros((36, 64), dtype=np.int16)
    assert classify_screen_activity(diff_static, diff_thr=0.018, tile_thr=0.036) == "static"

    # Typing: 1 localized tile with small global diff
    diff_typing = np.zeros((36, 64), dtype=np.int16)
    diff_typing[18:27, 16:32] = 35
    assert classify_screen_activity(diff_typing, diff_thr=0.018, tile_thr=0.036) == "typing"

    # Scrolling: top chrome row (row 0 = rows 0..9) static, broad moderate diff in content area
    diff_scroll = np.zeros((36, 64), dtype=np.int16)
    diff_scroll[10:, :] = 22
    assert classify_screen_activity(diff_scroll, diff_thr=0.018, tile_thr=0.036) == "scrolling"

    # Scene change: large global diff
    diff_scene = np.full((36, 64), 120, dtype=np.int16)
    assert classify_screen_activity(diff_scene, diff_thr=0.018, tile_thr=0.036) == "scene_change"

    # build_user_context includes screen_activity when non-"active" and can_skip when allowed
    reg = FeatureRegistry()
    state = StreamState()
    cast = CastManager()
    mem = StreamMemory()
    ctx = build_user_context(
        state=state,
        cast=cast,
        memory=mem,
        registry=reg,
        screen_activity="typing",
        can_skip=True,
    )
    assert ctx["screen_activity"] == "typing"
    assert ctx["can_skip"] is True

    ctx_active = build_user_context(
        state=state,
        cast=cast,
        memory=mem,
        registry=reg,
        screen_activity="active",
        can_skip=False,
    )
    assert "screen_activity" not in ctx_active
    assert ctx_active.get("screen_activity") is None
    assert "can_skip" not in ctx_active
    assert MAX_CONSECUTIVE_SKIPS == 2


def test_user_context_mood_heartbeat_and_6_newcomers(tmp_data_dir: Path) -> None:
    reg = FeatureRegistry()
    state = StreamState()
    cast = CastManager()
    mem = StreamMemory()

    ctx = build_user_context(
        state=state,
        cast=cast,
        memory=mem,
        registry=reg,
        conversational_heartbeat=True,
    )
    assert "chat_mood" in ctx
    assert ctx["conversational_heartbeat"] is True
    assert len(ctx.get("suggested_newcomer_handles", [])) == 6

    sys_p = build_system_prompt(reg, emotes=["KEKW"])
    assert "conversational_heartbeat" in sys_p
    assert "chat_mood" in sys_p
    assert "available_emotes" in ctx
    assert 1 <= len(ctx["available_emotes"]) <= 16


async def test_has_camera_realism_question_throttle_overused_themes_and_thinking_models(
    tmp_data_dir: Path,
) -> None:
    from ai.client import parse_llm_response, should_append_no_think

    reg = FeatureRegistry()
    sys_no_cam = build_system_prompt(reg, emotes=["KEKW"], has_camera=False)
    sys_with_cam = build_system_prompt(reg, emotes=["KEKW"], has_camera=True)

    assert "NO WEBCAM" in sys_no_cam
    assert "NO WEBCAM" not in sys_with_cam

    # RU/EN GOOD vs BAD examples & specific anti-cliché crutches
    for kw in ("GOOD:", "BAD:", "классика", "жиза", "вайб", "легенда", "vibing", "good energy"):
        assert kw in sys_no_cam

    # Question throttling & overused themes (including emote fixation like KEKW)
    state = StreamState()
    cast = CastManager()
    mem = StreamMemory()

    ctx_clean = build_user_context(state=state, cast=cast, memory=mem, registry=reg)
    assert "throttle_questions" not in ctx_clean
    assert "overused_themes" not in ctx_clean

    state.add_message({"user": "u1", "text": "what build is that?"})
    state.add_message({"user": "u2", "text": "are we winning?"})
    for i in range(4):
        state.add_message({"user": f"v{i}", "text": "boss damage crazy KEKW"})

    ctx_busy = build_user_context(state=state, cast=cast, memory=mem, registry=reg)
    assert ctx_busy.get("throttle_questions") is True
    assert "boss" in ctx_busy.get("overused_themes", [])
    assert "kekw" in ctx_busy.get("overused_themes", [])

    # Reasoning model <think> stripping & /no_think detection
    think_raw = '<think>Let me analyze the screen carefully.</think>\n{"scene_summary":"Boss","messages":[]}'
    parsed = parse_llm_response(think_raw)
    assert parsed.scene_summary == "Boss"

    assert should_append_no_think("http://127.0.0.1:11434/v1", "qwen3:8b") is True
    assert should_append_no_think("http://localhost:1234/v1", "deepseek-r1-distill") is True
    assert should_append_no_think("http://127.0.0.1:11434/v1", "llava") is False
    assert should_append_no_think("https://api.openai.com/v1", "qwen3-32b") is False

    mock_sdk = MagicMock()
    mock_sdk.chat = MagicMock()
    mock_sdk.chat.completions = MagicMock()
    mock_sdk.chat.completions.create = AsyncMock(
        return_value=SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content='{"scene_summary":"ok","messages":[]}'))])
    )
    client = LLMClient(base_url="http://127.0.0.1:11434/v1", api_key="", model="qwen3:8b", sdk_client=mock_sdk)
    await client.analyze(sys_no_cam, ctx_clean)
    sent_text = mock_sdk.chat.completions.create.call_args.kwargs["messages"][1]["content"][0]["text"]
    assert sent_text.endswith("\n/no_think")


def test_state_add_scene_deduplication_and_compaction() -> None:
    from core.state import MAX_SCENE_SUMMARY_CHARS

    state = StreamState()

    # 1. Exact & near-duplicate consecutive scenes collapse in place
    state.add_scene("VS Code open editing prompts.py with terminal at bottom.")
    state.add_scene("VS Code open editing prompts.py with terminal at bottom.")
    assert len(state.recent_scenes) == 1

    state.add_scene("VS Code is open editing prompts.py and terminal is at the bottom.")
    assert len(state.recent_scenes) == 1

    # 2. Unchanged markers are ignored and do not append
    state.add_scene("unchanged")
    state.add_scene("без изменений")
    assert len(state.recent_scenes) == 1

    # 3. Genuine transition A -> B -> A preserves distinct transitions
    state.add_scene("Switched to Chrome showing GitHub pull request diff.")
    assert len(state.recent_scenes) == 2
    state.add_scene("Back in VS Code editing schemas.py.")
    assert len(state.recent_scenes) == 3

    # 4. Verbose multi-sentence essay is compacted cleanly <= MAX_SCENE_SUMMARY_CHARS
    verbose = (
        "The user is viewing a terminal window inside VS Code with multiple tabs open on the top bar. "
        "Several unit test results are printed in green and red on the right side of the monitor. "
        "A browser window is partially visible behind the editor showing documentation pages and charts."
    )
    state.add_scene(verbose)
    assert len(state.recent_scenes) == 4
    assert len(state.recent_scenes[-1][1]) <= MAX_SCENE_SUMMARY_CHARS


async def test_whisper_hallucination_filter_and_loop_hardening() -> None:
    from ai.stt import is_whisper_hallucination

    for phantom in (
        "Thank you.",
        "Thanks for watching!",
        "Subscribe to my channel",
        "Спасибо за просмотр",
        "Подписывайтесь на канал",
        "Субтитры сделал DimaTorzok",
        "да да да да да да",
    ):
        assert is_whisper_hallucination(phantom) is True, f"Expected hallucination: {phantom}"

    for real_speech in (
        "thank you guys for the dono!",
        "спасибо за подписку бро",
        "давай попробуем еще раз",
    ):
        assert is_whisper_hallucination(real_speech) is False, f"False positive: {real_speech}"

    audio = _make_tone(440.0, amp=0.05)
    fake_whisper = MagicMock()
    fake_whisper.transcribe.return_value = ([SimpleNamespace(text="Спасибо за просмотр.")], None)
    stt = SpeechToText(stt_mode="local", stt_language="ru", local_model=fake_whisper)
    text, _ = await stt.transcribe_or_wav(audio, sample_rate=16000)
    assert text == ""

    kw = fake_whisper.transcribe.call_args.kwargs
    assert kw["condition_on_previous_text"] is False
    assert kw["no_speech_threshold"] >= 0.5
    assert kw["compression_ratio_threshold"] <= 2.4
    assert kw["repetition_penalty"] >= 1.1


async def test_llm_client_retries_429_rate_limit_with_backoff() -> None:
    class FakeRateLimitError(Exception):
        status_code = 429

    calls = {"n": 0}

    async def flaky_create(**_kwargs):
        calls["n"] += 1
        if calls["n"] <= 2:
            raise FakeRateLimitError("429 Too Many Requests")
        return SimpleNamespace(
            choices=[SimpleNamespace(message=SimpleNamespace(content='{"scene_summary":"Recovered","messages":[]}'))]
        )

    mock_sdk = MagicMock()
    mock_sdk.chat = MagicMock()
    mock_sdk.chat.completions = MagicMock()
    mock_sdk.chat.completions.create = AsyncMock(side_effect=flaky_create)

    client = LLMClient(
        base_url="https://api.openai.com/v1",
        api_key="k",
        model="gpt-4o-mini",
        max_429_retries=2,
        retry_429_base_delay=0.005,
        sdk_client=mock_sdk,
    )
    resp = await client.analyze("sys", {})
    assert calls["n"] == 3
    assert resp.scene_summary == "Recovered"
    assert client.last_error == ""

    # Exhausting retries records last_error cleanly
    mock_sdk.chat.completions.create = AsyncMock(side_effect=FakeRateLimitError("429 Too Many Requests"))
    resp_fail = await client.analyze("sys", {})
    assert resp_fail.messages == []
    assert "429" in client.last_error
