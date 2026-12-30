from __future__ import annotations

import asyncio
import logging
import time
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock

import numpy as np
import pytest
from fastapi.testclient import TestClient

from ai.schemas import LLMResponse
from ai.turn_detector import TurnDetector, extract_whisper_log_mel
from ai.turn_models import TurnModelManager
from capture.audio import AudioCapturer
from config import AppConfig
from core.cast import CastManager
from core.chat_effects import ChatpopGate
from core.engine import StreamEngine
from core.event_bus import EventBus
from core.features.registry import FeatureRegistry
from core.memory import StreamMemory
from core.pacing import HypePacer
from core.state import StreamState
from core.ws_server import create_app


def test_audio_capturer_1s_preroll_and_speech_start_callback() -> None:
    emitted: list[np.ndarray] = []
    started: list[bool] = []
    cap = AudioCapturer(
        vad_threshold=0.05,
        silence_sec=0.2,
        min_speech_sec=0.1,
        adaptive_vad=False,
        on_utterance=emitted.append,
        on_speech_start=lambda: started.append(True),
    )
    assert cap._pre_buffer.maxlen == 10

    # 10 quiet pre-roll chunks (1.0s), including soft opening syllable at index 2
    t = np.arange(1600, dtype=np.float32) / 16000.0
    quiet = (0.001 * np.sin(2.0 * np.pi * 220.0 * t)).astype(np.float32)
    soft_syllable = (0.02 * np.sin(2.0 * np.pi * 220.0 * t)).astype(np.float32)
    for i in range(10):
        cap.process_chunk(soft_syllable if i == 2 else quiet)

    # Loud speech (220Hz voice) for 3 chunks -> triggers speech start once, then 2 silent chunks -> emits
    loud = (0.25 * np.sin(2.0 * np.pi * 220.0 * t)).astype(np.float32)
    for _ in range(3):
        cap.process_chunk(loud)
    for _ in range(2):
        cap.process_chunk(quiet)

    assert started == [True]
    assert len(emitted) == 1
    # 10 pre-roll + 3 loud + 2 silent = 15 chunks (24000 samples)
    assert len(emitted[0]) == 15 * 1600
    assert float(np.max(np.abs(emitted[0][2 * 1600 : 3 * 1600]))) >= 0.014


def test_pacer_cancels_pending_llm_replies_on_resume_speech() -> None:
    async def _run() -> None:
        bus = EventBus()
        state = StreamState()
        pacer = HypePacer(bus=bus, state=state, delay_scale=0.01)
        await pacer.enqueue_batch(
            [
                {"user": "u1", "text": "stale reply 1", "is_echo": False},
                {"user": "u2", "text": "KEKW", "is_echo": True},
                {"user": "u3", "text": "stale reply 2", "is_echo": False},
            ]
        )
        dropped = pacer.cancel_pending_llm_replies()
        assert dropped == 2
        assert len(pacer._buffer) == 1
        assert pacer._buffer[0]["is_echo"] is True

    asyncio.run(_run())


def test_extract_whisper_log_mel_shape_alignment_and_dtype() -> None:
    # 1. Short 1.5s audio at 16kHz -> left-padded, right-aligned (1, 80, 800) float32
    t_short = np.arange(24000, dtype=np.float32) / 16000.0
    short_audio = (0.25 * np.sin(2.0 * np.pi * 440.0 * t_short)).astype(np.float32)
    mel_short = extract_whisper_log_mel(short_audio, sample_rate=16000)
    assert mel_short.shape == (1, 80, 800)
    assert mel_short.dtype == np.float32
    assert np.all(np.isfinite(mel_short))
    # Leading frames (left-padded silence) should have lower energy than trailing spoken frames
    assert float(mel_short[0, :, :200].mean()) < float(mel_short[0, :, 680:].mean())

    # 2. Long 12s audio at 16kHz -> truncated to last 8s, still (1, 80, 800)
    long_audio = np.zeros(16000 * 12, dtype=np.float32)
    long_audio[-16000:] = 0.2
    mel_long = extract_whisper_log_mel(long_audio, sample_rate=16000)
    assert mel_long.shape == (1, 80, 800)
    assert mel_long.dtype == np.float32

    # 3. Non-16kHz input (48kHz) -> resamples cleanly to (1, 80, 800)
    audio_48k = np.sin(2.0 * np.pi * 220.0 * (np.arange(48000, dtype=np.float32) / 48000.0)).astype(np.float32)
    mel_48k = extract_whisper_log_mel(audio_48k, sample_rate=48000)
    assert mel_48k.shape == (1, 80, 800)
    assert mel_48k.dtype == np.float32


def test_turn_detector_heuristic_and_mocked_onnx(caplog: pytest.LogCaptureFixture) -> None:
    with caplog.at_level(logging.INFO):
        td = TurnDetector()
    assert td.status_dict()["mode"] == "heuristic"
    assert "[TURN] mode=heuristic" in caplog.text

    assert td.is_text_turn_complete("let's go fight the boss.", silence_sec=0.8) is True
    assert td.is_text_turn_complete("погнали на босса", silence_sec=0.8) is True
    assert td.is_text_turn_complete("I was thinking we should maybe and", silence_sec=0.6) is False
    assert td.is_text_turn_complete("я тут подумал что", silence_sec=0.6) is False
    # Long pause overrides incomplete trailing word
    assert td.is_text_turn_complete("я тут подумал что", silence_sec=1.5) is True

    # Mocked onnxruntime session path feeds [1, 80, 800] float32 & logs decision
    fake_input = MagicMock()
    fake_input.name = "input_features"
    fake_sess = MagicMock()
    fake_sess.get_inputs.return_value = [fake_input]
    fake_sess.run.return_value = [np.array([[0.82]], dtype=np.float32)]

    caplog.clear()
    with caplog.at_level(logging.INFO):
        td_onnx = TurnDetector(threshold=0.5, session=fake_sess)
        assert td_onnx.status_dict()["mode"] == "onnx"
        assert td_onnx.is_audio_turn_complete(np.zeros(16000, dtype=np.float32)) is True

    feed_dict = fake_sess.run.call_args[0][1]
    assert "input_features" in feed_dict
    assert feed_dict["input_features"].shape == (1, 80, 800)
    assert feed_dict["input_features"].dtype == np.float32
    assert "[TURN] decision=" in caplog.text

    fake_sess.run.return_value = [np.array([[0.18]], dtype=np.float32)]
    assert td_onnx.is_audio_turn_complete(np.zeros(16000, dtype=np.float32)) is False

    # Disabled Smart Turn falls back to heuristic mode
    td_onnx.reload(enabled=False)
    assert td_onnx.status_dict()["mode"] == "heuristic"


def test_turn_model_manager_and_api_endpoints(tmp_data_dir: Path) -> None:
    model_file = tmp_data_dir / "models" / "smart-turn-v3.2-cpu.onnx"
    cached_state = {"path": None}
    completed: list[Path] = []

    def _fake_download(cb):
        cb(25, "Downloading...")
        model_file.parent.mkdir(parents=True, exist_ok=True)
        model_file.write_bytes(b"fake-onnx")
        cached_state["path"] = model_file
        cb(100, "Installed")
        return model_file

    mgr = TurnModelManager(
        find_cached_fn=lambda: cached_state["path"],
        download_fn=_fake_download,
    )
    assert mgr.is_installed() is False

    res = mgr.start_install(on_complete=lambda p: completed.append(p))
    assert res["started"] is True
    for _ in range(30):
        if mgr.status()["state"] in ("installed", "error"):
            break
        time.sleep(0.02)

    assert mgr.status()["state"] == "installed"
    assert mgr.is_installed() is True
    assert completed == [model_file]

    # FastAPI endpoints & Dashboard UI elements
    cfg = AppConfig(debug_mode=False)
    state = StreamState()
    cast = CastManager()
    mem = StreamMemory()
    reg = FeatureRegistry()
    bus = EventBus()
    engine = StreamEngine(
        config=cfg,
        state=state,
        cast=cast,
        memory=mem,
        registry=reg,
        bus=bus,
        turn_model_mgr=mgr,
    )
    app = create_app(
        config=cfg,
        state=state,
        cast=cast,
        memory=mem,
        registry=reg,
        bus=bus,
        engine=engine,
        turn_model_mgr=mgr,
    )
    client = TestClient(app)

    r_status = client.get("/api/turn/status")
    assert r_status.status_code == 200
    st = r_status.json()
    assert st["installed"] is True
    assert st["enabled"] is True
    assert st["detector"]["mode"] in ("onnx", "heuristic")

    fake_loop = MagicMock()
    fake_loop.is_closed.return_value = False
    mgr.loop = fake_loop
    r_inst = client.post("/api/turn/install")
    assert r_inst.status_code == 200
    assert r_inst.json()["started"] is True
    assert mgr._thread is not None
    mgr._thread.join(timeout=2.0)
    assert mgr.status()["state"] == "installed"
    assert mgr.status()["error"] == ""

    dash = client.get("/dashboard").text
    assert "smart_turn_enabled" in dash
    assert "turn-status-badge" in dash
    assert "turn-install-btn" in dash


def test_engine_turn_hold_does_not_duplicate_partial_speech_and_skips_heuristic_when_onnx_active(
    tmp_data_dir: Path,
) -> None:
    async def _run() -> None:
        cfg = AppConfig(demo_mode=False, api_key="test-key", api_cooldown_sec=4.0)
        bus = EventBus()
        state = StreamState()
        state.is_live = True
        cast = CastManager(bus=bus)
        mem = StreamMemory()
        reg = FeatureRegistry()

        client = MagicMock()
        client.can_call.return_value = True
        client.analyze = AsyncMock(return_value=LLMResponse(scene_summary="Playing", hype_delta=0, messages=[]))
        stt = MagicMock()
        stt.transcribe_or_wav = AsyncMock(
            side_effect=[
                ("I was thinking that", None),
                ("we should go left", None),
            ]
        )

        engine = StreamEngine(
            config=cfg,
            state=state,
            cast=cast,
            memory=mem,
            registry=reg,
            bus=bus,
            client=client,
            stt=stt,
        )
        # 1. Heuristic mode: first fragment held -> NOT added to recent_speeches yet
        engine._speech_queue.put_nowait((np.zeros(16000, dtype=np.float32), "normal"))
        sleep_s = await engine._run_live_tick()
        assert sleep_s > 0
        assert len(state.recent_speeches) == 0
        client.analyze.assert_not_called()

        # 2. Second fragment arrives -> merged cleanly once in recent_speeches
        engine._speech_queue.put_nowait((np.zeros(16000, dtype=np.float32), "normal"))
        await engine._run_live_tick()
        assert len(state.recent_speeches) == 1
        assert state.recent_speeches[-1][1] == "I was thinking that we should go left"
        client.analyze.assert_awaited_once()

        # 3. When ONNX mode is active, heuristic hold is skipped (single fragment goes straight to LLM)
        fake_sess = MagicMock()
        fake_sess.get_inputs.return_value = [MagicMock(name="input_features")]
        engine.turn_detector = TurnDetector(session=fake_sess, enabled=True)
        stt.transcribe_or_wav = AsyncMock(return_value=("я подумал что", None))
        engine._speech_queue.put_nowait((np.zeros(16000, dtype=np.float32), "normal"))
        await engine._run_live_tick()
        assert client.analyze.await_count == 2

    asyncio.run(_run())


def test_chatpop_gate_cooldown_and_engine_emits_chatpop_during_slow_llm(tmp_data_dir: Path) -> None:
    gate = ChatpopGate(cooldown_sec=30.0)
    assert gate.try_acquire(now=100.0) is True
    assert gate.try_acquire(now=110.0) is False
    assert gate.try_acquire(now=131.0) is True

    async def _run() -> None:
        cfg = AppConfig(demo_mode=False, api_key="test-key", api_cooldown_sec=4.0, chat_language="en")
        bus = EventBus()
        state = StreamState()
        state.is_live = True
        cast = CastManager(bus=bus)
        mem = StreamMemory()
        reg = FeatureRegistry()

        broadcasts: list[dict] = []
        bus.subscribe("ws.broadcast", lambda p: broadcasts.append(p))

        async def slow_analyze(*args, **kwargs):
            await asyncio.sleep(0.18)
            return LLMResponse(scene_summary="Boss fight", hype_delta=5, messages=[])

        client = MagicMock()
        client.can_call.return_value = True
        client.analyze = AsyncMock(side_effect=slow_analyze)
        stt = MagicMock()
        stt.transcribe_or_wav = AsyncMock(return_value=("OH NO WHAT WAS THAT!", None))
        sys_audio = MagicMock()
        sys_audio.consume_cue.return_value = "spike"
        cfg.system_audio_enabled = True

        engine = StreamEngine(
            config=cfg,
            state=state,
            cast=cast,
            memory=mem,
            registry=reg,
            bus=bus,
            client=client,
            stt=stt,
            screen=None,
            audio=None,
            system_audio=sys_audio,
        )
        engine.chatpop_delay_sec = 0.03
        engine._speech_queue.put_nowait((np.zeros(16000, dtype=np.float32), "loud"))
        await engine._run_live_tick()

        chatpops = [b for b in broadcasts if b.get("type") == "chat_message" and b.get("payload", {}).get("is_echo")]
        assert len(chatpops) == 1

    asyncio.run(_run())
