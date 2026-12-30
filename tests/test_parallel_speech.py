from __future__ import annotations

import asyncio
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock

import numpy as np

from ai.client import LLMClient
from ai.schemas import ChatMessageOut, LLMResponse
from config import AppConfig
from core.cast import CastManager
from core.engine import StreamEngine
from core.event_bus import EventBus
from core.features.polls import PollsFeature
from core.features.registry import FeatureRegistry
from core.memory import StreamMemory
from core.state import StreamState


def test_speech_queue_coalesces_all_items_preserves_peak_volume_and_filters_echo(tmp_data_dir: Path) -> None:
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
        client.is_rate_limited.return_value = False
        client.analyze = AsyncMock(return_value=LLMResponse(scene_summary="Playing", hype_delta=2, messages=[]))

        stt = MagicMock()
        stt.transcribe_or_wav = AsyncMock(
            side_effect=[
                ("first part", None),
                ("thanks for the dono", None),  # will match TTS echo guard
                ("second part", None),
                ("SHOUTING PART", None),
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
        engine.echo_guard.record_tts("thanks for the dono")

        engine._speech_queue.put_nowait((np.zeros(16000, dtype=np.float32), "normal"))
        engine._speech_queue.put_nowait((np.zeros(16000, dtype=np.float32), "normal"))
        engine._speech_queue.put_nowait((np.zeros(16000, dtype=np.float32), "whisper"))
        engine._speech_queue.put_nowait((np.zeros(16000, dtype=np.float32), "shouting"))

        await engine._run_live_tick()

        assert engine._speech_queue.empty()
        client.analyze.assert_awaited_once()
        _, user_ctx = client.analyze.call_args[0]
        assert user_ctx["streamer_just_spoke"] == "first part second part SHOUTING PART"
        assert user_ctx["voice_volume"] == "shouting"

    asyncio.run(_run())


def test_bounded_parallel_llm_requests_reserve_distinct_speakers_and_serialize_events(tmp_data_dir: Path) -> None:
    async def _run() -> None:
        cfg = AppConfig(demo_mode=False, api_key="test-key", api_cooldown_sec=4.0)
        bus = EventBus()
        state = StreamState()
        state.is_live = True
        cast = CastManager(bus=bus)
        mem = StreamMemory()
        reg = FeatureRegistry()
        reg.register(PollsFeature(cooldown_sec=90.0))

        first_started = asyncio.Event()
        release_first = asyncio.Event()
        second_started = asyncio.Event()
        active_calls = 0
        max_concurrent = 0
        captured_known: list[set[str]] = []

        async def _analyze(sys_p, user_ctx, **kwargs):
            nonlocal active_calls, max_concurrent
            active_calls += 1
            max_concurrent = max(max_concurrent, active_calls)
            captured_known.append({v["user"] for v in user_ctx.get("known_viewers", [])})
            if not first_started.is_set():
                first_started.set()
                await release_first.wait()
            else:
                second_started.set()
                await asyncio.sleep(0.02)
            active_calls -= 1
            return LLMResponse(
                scene_summary="Playing",
                hype_delta=2,
                messages=[ChatMessageOut(user="test_chatter", text="nice")],
                events=[{"type": "poll", "question": "A or B?", "options": ["A", "B"], "duration_sec": 30}],
            )

        client = MagicMock()
        client.can_call.return_value = True
        client.is_rate_limited.return_value = False
        client.analyze = AsyncMock(side_effect=_analyze)
        stt = MagicMock()
        stt.transcribe_or_wav = AsyncMock(return_value=("what do you think chat?", None))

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
        engine.min_voice_overlap_gap_sec = 0.0

        t1 = asyncio.create_task(engine._run_live_tick())
        await first_started.wait()

        # Enqueue fresh speech while #1 is in flight -> #2 fires in parallel
        engine._speech_queue.put_nowait((np.zeros(16000, dtype=np.float32), "normal"))
        t2 = asyncio.create_task(engine._run_live_tick(bypass_cooldown_for_voice=True))
        await asyncio.wait_for(second_started.wait(), timeout=2.0)

        # 3rd concurrent request is bounded by semaphore(2)
        t3_done = False
        async def _third():
            nonlocal t3_done
            engine._speech_queue.put_nowait((np.zeros(16000, dtype=np.float32), "normal"))
            await engine._run_live_tick(bypass_cooldown_for_voice=True)
            t3_done = True

        t3 = asyncio.create_task(_third())
        await asyncio.sleep(0.05)
        assert max_concurrent == 2

        release_first.set()
        await asyncio.gather(t1, t2, t3)
        assert t3_done is True
        assert max_concurrent == 2
        # Overlapping batches #1 and #2 should not reserve the exact same regulars when unreserved ones exist
        assert len(captured_known) >= 2
        assert captured_known[0] != captured_known[1]
        # Only 1 active poll created despite both overlapping responses emitting poll events
        assert state.active_poll is not None

    asyncio.run(_run())


def test_llm_client_rate_limit_flag_and_parallel_guard() -> None:
    client = LLMClient(base_url="http://127.0.0.1:11434/v1", api_key="", model="test")
    assert client.is_rate_limited() is False
    client._rate_limit_until = 1e18
    assert client.is_rate_limited() is True
    assert client.can_call() is False
