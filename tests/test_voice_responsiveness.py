from __future__ import annotations

import asyncio
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock

import numpy as np

from ai.schemas import LLMResponse
from ai.turn_detector import TurnDetector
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


def test_turn_detector_heuristic_and_mocked_onnx(tmp_path: Path) -> None:
    td = TurnDetector()
    assert td.is_text_turn_complete("let's go fight the boss.", silence_sec=0.8) is True
    assert td.is_text_turn_complete("погнали на босса", silence_sec=0.8) is True
    assert td.is_text_turn_complete("I was thinking we should maybe and", silence_sec=0.6) is False
    assert td.is_text_turn_complete("я тут подумал что", silence_sec=0.6) is False
    # Long pause overrides incomplete trailing word
    assert td.is_text_turn_complete("я тут подумал что", silence_sec=1.5) is True

    # Mocked onnxruntime session path (no torch / webrtcvad)
    fake_sess = MagicMock()
    fake_sess.get_inputs.return_value = [MagicMock(name="input_features")]
    fake_sess.run.return_value = [np.array([[0.82]], dtype=np.float32)]
    td_onnx = TurnDetector(threshold=0.5, session=fake_sess)
    assert td_onnx.is_audio_turn_complete(np.zeros(16000, dtype=np.float32)) is True
    fake_sess.run.return_value = [np.array([[0.18]], dtype=np.float32)]
    assert td_onnx.is_audio_turn_complete(np.zeros(16000, dtype=np.float32)) is False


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
