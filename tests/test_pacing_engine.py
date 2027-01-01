from __future__ import annotations

import asyncio
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock

import pytest

from ai.schemas import (
    Archetype,
    ChatMessageOut,
    InteractionUpdate,
    LLMResponse,
    MemorableMoment,
    StreamContextUpdate,
    ViewerTier,
)
from config import AppConfig
from core.cast import CastManager
from core.demo_mode import DemoSimulator
from core.engine import StreamEngine
from core.event_bus import EventBus
from core.features.challenges import ChallengesFeature
from core.features.donations import DonationsFeature
from core.features.echo_burst import EchoBurstFeature
from core.features.registry import FeatureRegistry
from core.memory import StreamMemory
from core.pacing import HypePacer, delay_range_for_hype
from core.state import StreamState


def test_hype_pacer_delay_curves() -> None:
    assert delay_range_for_hype(10) == (1.4, 2.8)
    assert delay_range_for_hype(40) == (0.6, 1.4)
    assert delay_range_for_hype(65) == (0.25, 0.6)
    assert delay_range_for_hype(95) == (0.08, 0.25)


async def test_hype_pacer_delivers_and_applies_backpressure() -> None:
    bus = EventBus()
    state = StreamState()
    state.hype = 90
    delivered: list[dict] = []
    bus.subscribe("ws.broadcast", lambda p: delivered.append(p) if p["type"] == "chat_message" else None)

    pacer = HypePacer(bus=bus, state=state, delay_scale=0.01)
    await pacer.start()

    # Queue 12 messages (including stale echo items) -> backpressure prunes low-priority echo items
    batch = [
        {"user": f"e{i}", "tier": "newcomer", "badges": [], "color": "#fff", "text": "KEKW", "is_echo": True}
        for i in range(10)
    ] + [
        {"user": "GigaWhale42", "tier": "regular", "badges": ["sub"], "color": "#FF4500", "text": "real msg", "is_echo": False}
    ]
    await pacer.enqueue_batch(batch)
    await pacer.join()
    await pacer.stop()

    texts = [d["payload"]["text"] for d in delivered]
    assert "real msg" in texts
    assert len(delivered) <= 9


async def test_builtin_features_echo_donations_challenges(tmp_data_dir: Path) -> None:
    bus = EventBus()
    state = StreamState()
    reg = FeatureRegistry()
    echo_feat = EchoBurstFeature()
    dono_feat = DonationsFeature(cooldown_sec=0.0)
    chal_feat = ChallengesFeature()
    reg.register(echo_feat)
    reg.register(dono_feat)
    reg.register(chal_feat)

    events_seen: list[str] = []
    bus.subscribe("echo.burst", lambda _p: events_seen.append("echo"))
    bus.subscribe("donation.accepted", lambda _p: events_seen.append("dono"))
    bus.subscribe("ws.broadcast", lambda p: events_seen.append(f"ws:{p['type']}"))

    await reg.dispatch(
        [
            {"type": "echo_burst", "tokens": ["KEKW", "LULW"], "count": 4},
            {"type": "donation", "user": "GigaWhale42", "amount": 55.0, "voice_style": "male_energetic", "text": "BIG"},
            {"type": "challenge", "action": "propose", "title": "No Heal", "description": "Beat boss", "duration_sec": 60, "reward_usd": 25.0},
        ],
        state,
        bus,
    )

    assert "echo" in events_seen
    assert "dono" in events_seen
    assert state.donations_total == 55.0
    assert state.active_challenge is not None
    assert state.active_challenge.title == "No Heal"

    # Manual complete (F9) triggers reward donation + clears challenge
    await chal_feat.complete(state, bus)
    assert state.active_challenge is None
    assert "ws:challenge_update" in events_seen


async def test_stream_engine_processes_llm_response_and_debug_gating(tmp_data_dir: Path) -> None:
    bus = EventBus()
    state = StreamState()
    cast = CastManager(bus=bus)
    mem = StreamMemory()
    reg = FeatureRegistry()
    reg.register(EchoBurstFeature())
    reg.register(DonationsFeature(cooldown_sec=0.0))
    reg.register(ChallengesFeature())

    cfg = AppConfig(debug_mode=False)
    ws_types: list[str] = []
    bus.subscribe("ws.broadcast", lambda p: ws_types.append(p["type"]))

    engine = StreamEngine(
        config=cfg,
        state=state,
        cast=cast,
        memory=mem,
        registry=reg,
        bus=bus,
        client=MagicMock(),
    )

    resp = LLMResponse(
        scene_summary="Died to Goomba",
        hype_delta=15,
        stream_context_update=StreamContextUpdate(
            should_update=True, category="Mario", topic="Deathless", vibe="funny"
        ),
        interaction_updates=[
            InteractionUpdate(
                user="berlin_pixel",
                viewer_note="Finished university exams",
                loyalty_boost=3,
                also_save_global_memory=True,
                global_summary="berlin_pixel passed their exams on stream",
                global_tags=["community", "exams"],
                importance=4,
            )
        ],
        memorable_moment=MemorableMoment(
            should_save=True,
            summary="Died to first Goomba",
            tags=["mario", "goomba"],
            importance=4,
        ),
        messages=[
            ChatMessageOut(
                user="new_viewer_1",
                tier=ViewerTier.NEWCOMER,
                archetype=Archetype.CURIOUS,
                text="what game is this?",
                opens_thread=True,
            )
        ],
        events=[{"type": "echo_burst", "tokens": ["KEKW"], "count": 3}],
    )

    await engine.apply_llm_response(resp, retrieved_memories=[], frame_diff_skipped=False)

    assert state.stream_context.category == "Mario"
    assert state.hype == 35
    assert "berlin_pixel" in cast.viewers
    assert cast.viewers["berlin_pixel"].tier == ViewerTier.FAMILIAR
    assert len(mem.entries) >= 2
    assert len(state.pending_threads) == 1
    assert "debug_event" not in ws_types

    # Now enable debug_mode -> debug_event IS emitted
    cfg.debug_mode = True
    await engine.apply_llm_response(resp, retrieved_memories=[], frame_diff_skipped=True)
    assert "debug_event" in ws_types


async def test_demo_simulator_produces_offline_ticks(tmp_data_dir: Path) -> None:
    bus = EventBus()
    state = StreamState()
    cast = CastManager(bus=bus)
    mem = StreamMemory()
    reg = FeatureRegistry()
    reg.register(EchoBurstFeature())
    reg.register(DonationsFeature(cooldown_sec=0.0))
    reg.register(ChallengesFeature())

    cfg = AppConfig(demo_mode=True)
    engine = StreamEngine(config=cfg, state=state, cast=cast, memory=mem, registry=reg, bus=bus, client=MagicMock())
    demo = DemoSimulator(engine=engine)
    await demo.run_one_tick()
    assert len(state.recent_messages) > 0


async def test_engine_apply_config_and_hybrid_embeddings(tmp_data_dir: Path) -> None:
    bus = EventBus()
    state = StreamState()
    cast = CastManager(bus=bus)
    mem = StreamMemory()
    reg = FeatureRegistry()
    reg.register(EchoBurstFeature())
    reg.register(DonationsFeature(cooldown_sec=0.0))
    reg.register(ChallengesFeature(auto_clear_sec=0.05))

    cfg = AppConfig(api_key="old-key", embedding_model="text-embedding-3-small")
    mock_client = MagicMock()
    mock_client.embed = AsyncMock(return_value=[0.1, 0.2, 0.3])
    mock_client.last_raw_json = ""
    engine = StreamEngine(config=cfg, state=state, cast=cast, memory=mem, registry=reg, bus=bus, client=mock_client)

    new_cfg = AppConfig(
        api_key="new-key",
        model="gpt-4o",
        api_base_url="http://127.0.0.1:9999/v1",
        custom_instructions="Speak like a cozy speedrunner community.",
    )
    engine.apply_config(new_cfg)
    assert engine.client.api_key == "new-key"
    assert engine.client.model == "gpt-4o"
    assert "cozy speedrunner community" in engine.system_prompt

    # Challenge completion emits reward donation.accepted and auto-clears banner
    dono_events: list[dict] = []
    bus.subscribe("donation.accepted", lambda p: dono_events.append(p))
    chal_feat = reg.get("challenge")
    assert isinstance(chal_feat, ChallengesFeature)
    await chal_feat.handle(
        {"type": "challenge", "action": "propose", "title": "Win", "description": "Go", "duration_sec": 60, "reward_usd": 30.0},
        state,
        bus,
    )
    await chal_feat.complete(state, bus)
    assert len(dono_events) == 1
    assert dono_events[0]["amount"] == 30.0
    await asyncio.sleep(0.1)


def test_hype_pacer_chaos_scaling() -> None:
    pacer = HypePacer(bus=EventBus(), state=StreamState(), chat_chaos=0.6)
    pacer.set_chat_chaos(1.0)
    assert pacer.chat_chaos == 1.0
    pacer.set_chat_chaos(0.1)
    assert pacer.chat_chaos == 0.1


async def test_donation_uses_stored_viewer_voice_style(tmp_data_dir: Path) -> None:
    bus = EventBus()
    state = StreamState()
    cast = CastManager(bus=bus)
    cast.upsert_from_message("steady_donor", voice_style="female_warm")
    dono = DonationsFeature(cooldown_sec=0.0, cast=cast)

    seen: list[dict] = []
    bus.subscribe("donation.accepted", lambda p: seen.append(p))
    await dono.handle(
        {"type": "donation", "user": "steady_donor", "amount": 10.0, "voice_style": "male_deep", "text": "hey!"},
        state,
        bus,
    )
    assert len(seen) == 1
    assert seen[0]["voice_style"] == "female_warm"


async def test_engine_deduplicates_identical_and_near_duplicate_messages(tmp_data_dir: Path) -> None:
    bus = EventBus()
    state = StreamState()
    cast = CastManager(bus=bus)
    mem = StreamMemory()
    reg = FeatureRegistry()
    cfg = AppConfig()
    engine = StreamEngine(config=cfg, state=state, cast=cast, memory=mem, registry=reg, bus=bus, client=MagicMock())

    queued: list[list[dict]] = []
    bus.subscribe("chat.queued", lambda p: queued.append(p["messages"]))

    resp1 = LLMResponse(
        messages=[
            ChatMessageOut(user="user_a", text="that boss dodge was insane bro"),
            ChatMessageOut(user="user_b", text="KEKW"),
        ]
    )
    await engine.apply_llm_response(resp1, retrieved_memories=[])
    assert len(queued[0]) == 2

    # Same user repeats exact line; another user posts near-duplicate multi-word line; short emote still passes
    resp2 = LLMResponse(
        messages=[
            ChatMessageOut(user="user_a", text="that boss dodge was insane bro"),
            ChatMessageOut(user="user_c", text="that boss dodge was insane bro!"),
            ChatMessageOut(user="user_d", text="KEKW"),
        ]
    )
    await engine.apply_llm_response(resp2, retrieved_memories=[])
    assert len(queued[1]) == 1
    assert queued[1][0]["user"] == "user_d"


async def test_high_hype_supplements_echo_and_quiet_ambient(tmp_data_dir: Path) -> None:
    bus = EventBus()
    state = StreamState()
    state.hype = 92
    delivered: list[dict] = []
    bus.subscribe("ws.broadcast", lambda p: delivered.append(p["payload"]) if p["type"] == "chat_message" else None)

    pacer = HypePacer(bus=bus, state=state, delay_scale=0.01, include_streamers=False)
    await pacer.start()
    await bus.publish(
        "chat.queued",
        {"messages": [{"user": "real_chatter", "tier": "regular", "badges": [], "color": "#fff", "text": "LET'S GO", "is_echo": False}]},
    )
    await pacer.join()
    await pacer.stop()
    assert any(m.get("is_echo") for m in delivered)

    # Quiet ambient message when idle without LLM calls
    cast = CastManager(bus=bus)
    mem = StreamMemory()
    reg = FeatureRegistry()
    engine = StreamEngine(config=AppConfig(chat_language="ru"), state=state, cast=cast, memory=mem, registry=reg, bus=bus, client=MagicMock())
    assert "Russian" in engine.system_prompt
    ambient_batches: list[list[dict]] = []
    bus.subscribe("chat.queued", lambda p: ambient_batches.append(p["messages"]))
    emitted = await engine.maybe_emit_quiet_ambient(force=True)
    assert emitted is True
    assert len(ambient_batches) == 1

    engine.apply_config(AppConfig(chat_language="es"))
    assert "Spanish" in engine.system_prompt


async def test_speech_not_dropped_during_cooldown_stt_text_mode_static_screen(
    tmp_data_dir: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    orig_sleep = asyncio.sleep
    ticks = {"n": 0}

    async def fast_sleep(_sec: float) -> None:
        ticks["n"] += 1
        if ticks["n"] >= 8:
            state.is_live = False
        await orig_sleep(0)

    monkeypatch.setattr("core.engine.asyncio.sleep", fast_sleep)

    bus = EventBus()
    state = StreamState()
    state.is_live = True
    cast = CastManager(bus=bus)
    mem = StreamMemory()
    reg = FeatureRegistry()
    cfg = AppConfig(demo_mode=False, api_key="test-key")

    can_call_seq = iter([False, True, True, True])
    analyze_calls: list[dict] = []

    client = MagicMock()
    client.can_call.side_effect = lambda: next(can_call_seq, True)

    async def fake_analyze(system_prompt: str, user_ctx: dict, jpeg_bytes=None, wav_bytes=None):
        analyze_calls.append({"user_ctx": user_ctx, "jpeg_bytes": jpeg_bytes, "wav_bytes": wav_bytes})
        state.is_live = False
        return LLMResponse()

    client.analyze = AsyncMock(side_effect=fake_analyze)

    stt = MagicMock()
    stt.transcribe_or_wav = AsyncMock(return_value=("did you see that clutch?", None))

    screen = MagicMock()
    screen.capture_if_changed.side_effect = lambda _mon, force=False: (
        (b"\xff\xd8fake-jpeg", False) if force else (None, True)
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
        screen=screen,
    )
    engine._speech_queue.put_nowait(MagicMock())

    await asyncio.wait_for(engine._main_loop(), timeout=2.0)

    assert len(analyze_calls) == 1
    screen.capture_if_changed.assert_called_with(cfg.monitor_index, False)
    assert analyze_calls[0]["jpeg_bytes"] is None
    assert analyze_calls[0]["user_ctx"].get("screen_unchanged") is True
    assert analyze_calls[0]["user_ctx"].get("streamer_just_spoke") == "did you see that clutch?"
    assert any(s.get("text") == "did you see that clutch?" for s in analyze_calls[0]["user_ctx"]["recent_speeches"])


async def test_speech_not_dropped_during_cooldown_direct_llm_wav_static_screen(
    tmp_data_dir: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    orig_sleep = asyncio.sleep
    ticks = {"n": 0}

    async def fast_sleep(_sec: float) -> None:
        ticks["n"] += 1
        if ticks["n"] >= 8:
            state.is_live = False
        await orig_sleep(0)

    monkeypatch.setattr("core.engine.asyncio.sleep", fast_sleep)

    bus = EventBus()
    state = StreamState()
    state.is_live = True
    cast = CastManager(bus=bus)
    mem = StreamMemory()
    reg = FeatureRegistry()
    cfg = AppConfig(demo_mode=False, api_key="test-key", stt_mode="direct_llm")

    can_call_seq = iter([False, False, True, True])
    analyze_calls: list[dict] = []

    client = MagicMock()
    client.can_call.side_effect = lambda: next(can_call_seq, True)

    async def fake_analyze(system_prompt: str, user_ctx: dict, jpeg_bytes=None, wav_bytes=None):
        analyze_calls.append({"user_ctx": user_ctx, "jpeg_bytes": jpeg_bytes, "wav_bytes": wav_bytes})
        state.is_live = False
        return LLMResponse()

    client.analyze = AsyncMock(side_effect=fake_analyze)

    stt = MagicMock()
    stt.transcribe_or_wav = AsyncMock(return_value=("", b"RIFFfakeWAVE"))

    screen = MagicMock()
    screen.capture_if_changed.side_effect = lambda _mon, force=False: (
        (b"\xff\xd8fake-jpeg", False) if force else (None, True)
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
        screen=screen,
    )
    engine._speech_queue.put_nowait(MagicMock())

    await asyncio.wait_for(engine._main_loop(), timeout=2.0)

    assert stt.transcribe_or_wav.call_count == 1
    assert len(analyze_calls) == 1
    screen.capture_if_changed.assert_called_with(cfg.monitor_index, False)
    assert analyze_calls[0]["wav_bytes"] == b"RIFFfakeWAVE"
    assert analyze_calls[0]["jpeg_bytes"] is None
    assert analyze_calls[0]["user_ctx"].get("screen_unchanged") is True
    assert analyze_calls[0]["user_ctx"].get("streamer_just_spoke") == "[voice clip attached]"
    assert any(s.get("text") == "[voice clip attached]" for s in analyze_calls[0]["user_ctx"]["recent_speeches"])


async def test_visual_change_attaches_jpeg_and_omits_screen_unchanged(tmp_data_dir: Path) -> None:
    bus = EventBus()
    state = StreamState()
    cast = CastManager(bus=bus)
    mem = StreamMemory()
    reg = FeatureRegistry()
    cfg = AppConfig(demo_mode=False, api_key="test-key")

    analyze_calls: list[dict] = []
    client = MagicMock()
    client.can_call.return_value = True

    async def fake_analyze(system_prompt: str, user_ctx: dict, jpeg_bytes=None, wav_bytes=None):
        analyze_calls.append({"user_ctx": user_ctx, "jpeg_bytes": jpeg_bytes, "wav_bytes": wav_bytes})
        return LLMResponse()

    client.analyze = AsyncMock(side_effect=fake_analyze)
    screen = MagicMock()
    screen.capture_if_changed.return_value = (b"\xff\xd8new-frame", False)

    engine = StreamEngine(
        config=cfg,
        state=state,
        cast=cast,
        memory=mem,
        registry=reg,
        bus=bus,
        client=client,
        screen=screen,
    )
    await engine._run_live_tick()
    assert len(analyze_calls) == 1
    assert analyze_calls[0]["jpeg_bytes"] == b"\xff\xd8new-frame"
    assert "screen_unchanged" not in analyze_calls[0]["user_ctx"]


async def test_slow_inflight_llm_fills_dead_air_and_stops_on_response(tmp_data_dir: Path) -> None:
    from core.progression import ProgressionManager
    from core.usernames import get_username_pool

    bus = EventBus()
    state = StreamState()
    cast = CastManager(bus=bus)
    mem = StreamMemory()
    reg = FeatureRegistry()
    pm = ProgressionManager(bus=bus)
    cfg = AppConfig(demo_mode=False, api_key="test-key", include_streamers=False)

    chat_broadcasts: list[dict] = []
    bus.subscribe(
        "ws.broadcast",
        lambda p: chat_broadcasts.append(p["payload"]) if p["type"] == "chat_message" else None,
    )

    pacer = HypePacer(
        bus=bus,
        state=state,
        delay_scale=0.02,
        include_streamers=False,
        dead_air_grace_sec=1.0,
        dead_air_interval_sec=(1.0, 1.2),
        dead_air_max_messages=4,
    )
    await pacer.start()

    release_llm = asyncio.Event()
    client = MagicMock()
    client.can_call.return_value = True

    async def slow_analyze(system_prompt: str, user_ctx: dict, jpeg_bytes=None, wav_bytes=None):
        await release_llm.wait()
        return LLMResponse()

    client.analyze = AsyncMock(side_effect=slow_analyze)
    screen = MagicMock()
    screen.capture_if_changed.return_value = (b"\xff\xd8frame", False)

    engine = StreamEngine(
        config=cfg,
        state=state,
        cast=cast,
        memory=mem,
        registry=reg,
        bus=bus,
        client=client,
        screen=screen,
        progression=pm,
    )

    initial_viewers = set(cast.viewers.keys())
    initial_xp = pm.store.xp
    pool = get_username_pool()

    tick_task = asyncio.create_task(engine._run_live_tick())
    await asyncio.sleep(0.09)

    # Dead-air emote filler emitted while slow LLM call was in flight
    assert len(chat_broadcasts) >= 1
    assert all(m.get("is_echo") is True for m in chat_broadcasts)
    assert all(not pool.is_streamer(m["user"]) for m in chat_broadcasts)
    assert list(state.recent_messages) == []
    assert set(cast.viewers.keys()) == initial_viewers
    assert pm.store.xp == initial_xp

    release_llm.set()
    await tick_task
    count_at_response = len(chat_broadcasts)
    await asyncio.sleep(0.08)
    assert len(chat_broadcasts) == count_at_response

    # Fast LLM call (< grace period) emits 0 dead-air messages
    chat_broadcasts.clear()
    client.analyze = AsyncMock(return_value=LLMResponse())
    await engine._run_live_tick()
    await asyncio.sleep(0.04)
    assert len(chat_broadcasts) == 0

    await pacer.stop()


async def test_local_api_url_allows_live_mode_without_api_key(
    tmp_data_dir: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from ai.client import is_local_api_url

    assert is_local_api_url("http://127.0.0.1:11434/v1") is True
    assert is_local_api_url("http://localhost:1234/v1") is True
    assert is_local_api_url("http://[::1]:11434/v1") is True
    assert is_local_api_url("http://0.0.0.0:8000/v1") is True
    assert is_local_api_url("https://api.openai.com/v1") is False
    assert is_local_api_url("https://openrouter.ai/api/v1") is False
    assert is_local_api_url("https://evil-localhost.com/v1") is False
    assert is_local_api_url("") is False

    orig_sleep = asyncio.sleep
    ticks = {"n": 0}

    async def fast_sleep(_sec: float) -> None:
        ticks["n"] += 1
        if ticks["n"] >= 6:
            state.is_live = False
        await orig_sleep(0)

    monkeypatch.setattr("core.engine.asyncio.sleep", fast_sleep)

    bus = EventBus()
    state = StreamState()
    state.is_live = True
    cast = CastManager(bus=bus)
    mem = StreamMemory()
    reg = FeatureRegistry()
    cfg = AppConfig(demo_mode=False, api_key="", api_base_url="http://127.0.0.1:11434/v1")

    called = {"n": 0}
    client = MagicMock()
    client.can_call.return_value = True

    async def fake_analyze(system_prompt: str, user_ctx: dict, jpeg_bytes=None, wav_bytes=None):
        called["n"] += 1
        state.is_live = False
        return LLMResponse()

    client.analyze = AsyncMock(side_effect=fake_analyze)
    screen = MagicMock()
    screen.capture_if_changed.return_value = (b"\xff\xd8frame", False)

    engine = StreamEngine(
        config=cfg,
        state=state,
        cast=cast,
        memory=mem,
        registry=reg,
        bus=bus,
        client=client,
        screen=screen,
    )
    assert engine._should_run_demo() is False
    await asyncio.wait_for(engine._main_loop(), timeout=2.0)
    assert called["n"] == 1

    # Remote cloud URL with empty key still falls back to demo
    engine_remote = StreamEngine(
        config=AppConfig(demo_mode=False, api_key="", api_base_url="https://api.openai.com/v1"),
        state=StreamState(),
        cast=cast,
        memory=mem,
        registry=reg,
        bus=bus,
        client=client,
    )
    assert engine_remote._should_run_demo() is True

    # Explicit demo_mode=True stays in demo even with local URL
    engine_demo = StreamEngine(
        config=AppConfig(demo_mode=True, api_key="", api_base_url="http://127.0.0.1:11434/v1"),
        state=StreamState(),
        cast=cast,
        memory=mem,
        registry=reg,
        bus=bus,
        client=client,
    )
    assert engine_demo._should_run_demo() is True


async def test_engine_hydrates_cast_metadata_for_compact_messages(tmp_data_dir: Path) -> None:
    from ai.client import parse_llm_response

    bus = EventBus()
    state = StreamState()
    cast = CastManager(bus=bus)
    mem = StreamMemory()
    reg = FeatureRegistry()
    queued: list[list[dict]] = []
    bus.subscribe("chat.queued", lambda p: queued.append(p["messages"]))

    engine = StreamEngine(
        config=AppConfig(),
        state=state,
        cast=cast,
        memory=mem,
        registry=reg,
        bus=bus,
        client=MagicMock(),
    )

    reg_user = next(k for k, v in cast.viewers.items() if v.tier.value == "regular")
    reg_profile = cast.viewers[reg_user]
    resp = parse_llm_response(
        f'{{"scene_summary":"Nice parry","hype_delta":8,"messages":[{{"user":"{reg_user}","text":"CLEAN"}},{{"user":"fresh_compact","text":"first time here!","opens_thread":true}}]}}'
    )
    await engine.apply_llm_response(resp, retrieved_memories=[])

    assert len(queued) == 1
    by_user = {m["user"]: m for m in queued[0]}
    assert by_user[reg_user]["tier"] == "regular"
    assert by_user[reg_user]["badges"] == reg_profile.badges
    assert by_user[reg_user]["color"] == reg_profile.color

    assert by_user["fresh_compact"]["tier"] == "newcomer"
    assert by_user["fresh_compact"]["badges"] == []
    assert by_user["fresh_compact"]["color"].startswith("#")
    assert len(by_user["fresh_compact"]["color"]) == 7
    assert any(t.user == "fresh_compact" for t in state.pending_threads)


async def test_apply_llm_response_skips_add_scene_when_frame_diff_skipped(tmp_data_dir: Path) -> None:
    bus = EventBus()
    state = StreamState()
    cast = CastManager(bus=bus)
    mem = StreamMemory()
    reg = FeatureRegistry()
    engine = StreamEngine(
        config=AppConfig(),
        state=state,
        cast=cast,
        memory=mem,
        registry=reg,
        bus=bus,
        client=MagicMock(),
    )

    await engine.apply_llm_response(
        LLMResponse(scene_summary="Initial scene in editor", messages=[]),
        retrieved_memories=[],
        frame_diff_skipped=False,
    )
    assert len(state.recent_scenes) == 1

    # Static-screen turn (frame_diff_skipped=True) must NOT append to recent_scenes
    await engine.apply_llm_response(
        LLMResponse(scene_summary="Hallucinated repeat scene", messages=[]),
        retrieved_memories=[],
        frame_diff_skipped=True,
    )
    assert len(state.recent_scenes) == 1
    assert state.recent_scenes[0][1] == "Initial scene in editor"


async def test_apply_llm_response_resolves_misspelled_regulars_and_sanitizes_opens_thread(tmp_data_dir: Path) -> None:
    from core.cast import ViewerProfile

    bus = EventBus()
    state = StreamState()
    cast = CastManager(bus=bus)
    cast.viewers["astat1zm"] = ViewerProfile(
        username="astat1zm",
        tier=ViewerTier.REGULAR,
        archetype=Archetype.HYPE,
        color="#FF4500",
        badges=["sub"],
        loyalty=12,
    )
    mem = StreamMemory()
    reg = FeatureRegistry()
    queued: list[list[dict]] = []
    bus.subscribe("chat.queued", lambda p: queued.append(p["messages"]))

    engine = StreamEngine(
        config=AppConfig(),
        state=state,
        cast=cast,
        memory=mem,
        registry=reg,
        bus=bus,
        client=MagicMock(),
    )

    resp = LLMResponse(
        scene_summary="Chatting on stream",
        interaction_updates=[
            InteractionUpdate(user="astatizm", viewer_note="Asked about day", loyalty_boost=2),
        ],
        messages=[
            ChatMessageOut(user="astatizm", text="привет Аш! как день прошел? opens_thread:true"),
        ],
    )
    await engine.apply_llm_response(resp, retrieved_memories=[], frame_diff_skipped=False)

    # Misspelled regular resolved to canonical profile; no phantom newcomer created
    assert "astatizm" not in cast.viewers
    assert cast.viewers["astat1zm"].loyalty == 14
    assert len(queued) == 1
    assert queued[0][0]["user"] == "astat1zm"
    assert queued[0][0]["tier"] == "regular"
    assert queued[0][0]["text"] == "привет Аш! как день прошел?"
    assert len(state.pending_threads) == 1
    assert state.pending_threads[0].user == "astat1zm"
    assert state.pending_threads[0].text == "привет Аш! как день прошел?"


async def test_is_duplicate_message_blocks_cross_user_verbatim_multiword_repeats(tmp_data_dir: Path) -> None:
    state = StreamState()
    state.add_message({"user": "viewer_a", "text": "кто на этот раз в чате"})

    # Cross-user verbatim 3+ word repeat is blocked
    assert state.is_duplicate_message("viewer_b", "кто на этот раз в чате") is True
    # Short 1-2 word reactions/emotes still pass for other users
    state.add_message({"user": "viewer_c", "text": "KEKW"})
    assert state.is_duplicate_message("viewer_d", "KEKW") is False
    state.add_message({"user": "viewer_e", "text": "nice try"})
    assert state.is_duplicate_message("viewer_f", "nice try") is False


async def test_sticky_primary_activity_guards_against_just_chatting_downgrade(tmp_data_dir: Path) -> None:
    bus = EventBus()
    state = StreamState()
    cast = CastManager(bus=bus)
    mem = StreamMemory()
    reg = FeatureRegistry()
    engine = StreamEngine(
        config=AppConfig(),
        state=state,
        cast=cast,
        memory=mem,
        registry=reg,
        bus=bus,
        client=MagicMock(),
    )

    # Set Elden Ring while eldenring.exe is focused
    state.active_window = {"process": "eldenring.exe", "title": "ELDEN RING"}
    await engine.apply_llm_response(
        LLMResponse(
            scene_summary="Fighting Margit",
            stream_context_update=StreamContextUpdate(
                should_update=True,
                category="Elden Ring",
                topic="Margit attempts",
                vibe="tryhard",
            ),
        ),
        retrieved_memories=[],
    )
    assert state.stream_context.category == "Elden Ring"

    # Casual side-chatter while eldenring.exe is STILL focused tries to downgrade to Just Chatting -> blocked
    await engine.apply_llm_response(
        LLMResponse(
            scene_summary="Streamer talking about coffee while running back to fog gate",
            stream_context_update=StreamContextUpdate(
                should_update=True,
                category="Just Chatting",
                topic="Coffee talk while running back",
                vibe="chill",
            ),
        ),
        retrieved_memories=[],
    )
    assert state.stream_context.category == "Elden Ring"
    assert state.stream_context.topic == "Coffee talk while running back"

    # Switching to a different process (e.g., explorer.exe / Discord.exe) allows changing category to Just Chatting
    state.active_window = {"process": "Discord.exe", "title": "Discord"}
    await engine.apply_llm_response(
        LLMResponse(
            scene_summary="Closed game and chatting on Discord",
            stream_context_update=StreamContextUpdate(
                should_update=True,
                category="Just Chatting",
                topic="Post-game chat",
                vibe="chill",
            ),
        ),
        retrieved_memories=[],
    )
    assert state.stream_context.category == "Just Chatting"


async def test_offline_viewer_count_is_zero_and_resets_on_stop(tmp_data_dir: Path) -> None:
    from core.progression import ProgressionManager

    bus = EventBus()
    state = StreamState()
    assert state.is_live is False
    assert state.viewers == 0
    assert state.peak_viewers == 0

    pm = ProgressionManager(bus=bus)
    engine = StreamEngine(
        config=AppConfig(demo_mode=True),
        state=state,
        cast=CastManager(bus=bus),
        memory=StreamMemory(),
        registry=FeatureRegistry(),
        bus=bus,
        progression=pm,
    )
    await engine.start()
    assert state.is_live is True
    assert state.viewers == 128
    state.viewers = 215
    state.peak_viewers = 215
    pm.update_peak_viewers(215)

    recap = await engine.stop()
    assert state.is_live is False
    assert state.viewers == 0
    assert state.peak_viewers == 215
    assert recap is not None
    assert recap["peak_viewers"] == 215


async def test_engine_speech_queue_overflow_skips_empty_embed_and_logs_chat(tmp_data_dir: Path, caplog) -> None:
    import asyncio
    import logging
    import numpy as np

    bus = EventBus()
    state = StreamState()
    cast = CastManager(bus=bus)
    mem = StreamMemory()
    reg = FeatureRegistry()

    mock_audio = MagicMock()
    mock_audio.last_utterance_volume = "loud"
    mock_client = MagicMock()
    mock_client.can_call.return_value = True
    mock_client.embed = AsyncMock(return_value=[0.1, 0.2])
    mock_client.analyze = AsyncMock(
        return_value=LLMResponse(
            scene_summary="Boss fight",
            stream_context_update=StreamContextUpdate(
                should_update=True,
                category="Balatro",
                topic="Ante 8",
                vibe="tryhard",
            ),
            messages=[ChatMessageOut(user="log_tester", text="NICE PLAY PogChamp")],
        )
    )
    mock_stt = MagicMock()
    mock_stt.transcribe_or_wav = AsyncMock(return_value=("let's go", None))

    engine = StreamEngine(
        config=AppConfig(embedding_model="text-embedding-3-small"),
        state=state,
        cast=cast,
        memory=mem,
        registry=reg,
        bus=bus,
        client=mock_client,
        stt=mock_stt,
        audio=mock_audio,
    )
    engine._event_loop = asyncio.get_running_loop()

    # 1. Queue 6 utterances when maxsize=4 -> drops oldest, retains newest 4 with zero QueueFull errors
    for i in range(6):
        mock_audio.last_utterance_volume = f"vol_{i}"
        engine._on_audio_utterance_threadsafe(np.full(10, float(i), dtype=np.float32))
    await asyncio.sleep(0)

    assert engine._speech_queue.qsize() == 4
    items = []
    while not engine._speech_queue.empty():
        items.append(engine._speech_queue.get_nowait())
    first_vals = [float(it[0][0]) if isinstance(it, tuple) else float(it[0]) for it in items]
    assert first_vals == [2.0, 3.0, 4.0, 5.0]

    # 2. Empty memory skips client.embed()
    engine._speech_queue.put_nowait((np.ones(10, dtype=np.float32), "shouting"))
    with caplog.at_level(logging.INFO, logger="core.engine"):
        await engine._run_live_tick()
    mock_client.embed.assert_not_called()

    # 3. Non-empty memory DOES call client.embed()
    mem.add_memory("Won Ante 8 earlier", tags=["balatro"], importance=4)
    engine._speech_queue.put_nowait((np.ones(10, dtype=np.float32), "normal"))
    await engine._run_live_tick()
    mock_client.embed.assert_awaited_once()

    # 4. Logs emitted [CHAT] and [CONTEXT] cleanly without base64 dumps
    log_text = caplog.text
    assert "[CONTEXT]" in log_text
    assert "Balatro" in log_text
    assert "[CHAT]" in log_text
    assert "log_tester" in log_text
    assert "NICE PLAY PogChamp" in log_text


async def test_engine_skip_escape_hatch_caps_consecutive_skips_and_resets(tmp_data_dir: Path) -> None:
    bus = EventBus()
    state = StreamState()
    cast = CastManager(bus=bus)
    mem = StreamMemory()
    reg = FeatureRegistry()
    queued: list[dict] = []
    bus.subscribe("chat.queued", lambda p: queued.append(p))

    engine = StreamEngine(
        config=AppConfig(),
        state=state,
        cast=cast,
        memory=mem,
        registry=reg,
        bus=bus,
        client=MagicMock(),
    )
    engine.quiet_ambient_sec = 0.0

    # Skip increments consecutive_skips and does not emit LLM chat
    await engine.apply_llm_response(LLMResponse(skip=True), retrieved_memories=[])
    assert state.consecutive_skips == 1
    assert len(state.recent_messages) == 0

    await engine.apply_llm_response(LLMResponse(skip=True), retrieved_memories=[])
    assert state.consecutive_skips == 2

    # Normal response resets consecutive_skips to 0
    await engine.apply_llm_response(
        LLMResponse(scene_summary="Action", messages=[ChatMessageOut(user="fan_1", text="PogChamp")]),
        retrieved_memories=[],
    )
    assert state.consecutive_skips == 0

    state.consecutive_skips = 2
    state.reset_context()
    assert state.consecutive_skips == 0


async def test_hype_pacer_typo_correction_and_mod_snipe_events() -> None:
    bus = EventBus()
    state = StreamState()
    state.hype = 70
    events: list[tuple[str, dict]] = []
    bus.subscribe("ws.broadcast", lambda p: events.append((p["type"], p["payload"])))

    pacer = HypePacer(bus=bus, state=state, delay_scale=0.005, typo_prob=1.0, snipe_prob=1.0)
    await pacer.start()
    await pacer.enqueue_batch(
        [
            {"user": "new_chatter", "tier": "newcomer", "badges": [], "color": "#1E90FF", "text": "insane movement PogChamp", "is_echo": False}
        ]
    )
    await pacer.join()
    await asyncio.sleep(0.08)
    await pacer.stop()

    chat_msgs = [p for t, p in events if t == "chat_message"]
    deletes = [p for t, p in events if t == "chat_delete"]
    assert len(chat_msgs) >= 2
    assert "msg_id" in chat_msgs[0]
    assert any(m["text"].startswith("*") for m in chat_msgs[1:])
    assert len(deletes) == 1
    assert deletes[0]["msg_id"] == chat_msgs[0]["msg_id"]


async def test_tts_echo_guard_suppresses_self_echo_without_muting_mic(tmp_data_dir: Path) -> None:
    import time as _time
    import numpy as np
    from core.echo_guard import TTSEchoGuard

    guard = TTSEchoGuard(ttl_sec=25.0)
    guard.record_tts("Fifteen bucks says you cannot beat the next stage", ts=_time.monotonic())
    assert guard.is_self_echo("Fifteen bucks says you cannot beat the next stage") is True
    assert guard.is_self_echo("beat the next stage") is True
    assert guard.is_self_echo("wait let me grab some water") is False

    # Expired entry does not suppress
    guard_exp = TTSEchoGuard(ttl_sec=10.0)
    guard_exp.record_tts("old donation message", ts=_time.monotonic() - 20.0)
    assert guard_exp.is_self_echo("old donation message") is False

    # Engine suppresses self-echo transcript without muting audio.muted
    bus = EventBus()
    state = StreamState()
    mock_audio = MagicMock()
    mock_audio.muted = False
    mock_audio.last_utterance_volume = "normal"
    mock_stt = MagicMock()
    mock_stt.transcribe_or_wav = AsyncMock(return_value=("fifteen bucks says you cannot beat the next stage", None))
    mock_client = MagicMock()
    mock_client.can_call.return_value = True
    mock_client.analyze = AsyncMock(return_value=LLMResponse())
    mock_screen = MagicMock()
    mock_screen.capture_if_changed.return_value = (None, True)

    engine = StreamEngine(
        config=AppConfig(),
        state=state,
        cast=CastManager(bus=bus),
        memory=StreamMemory(),
        registry=FeatureRegistry(),
        bus=bus,
        client=mock_client,
        stt=mock_stt,
        screen=mock_screen,
        audio=mock_audio,
        active_window_provider=lambda: None,
    )
    await bus.publish("tts.spoken", {"text": "Fifteen bucks says you cannot beat the next stage", "ts": _time.monotonic()})
    engine._speech_queue.put_nowait((np.ones(10, dtype=np.float32), "normal"))
    await engine._run_live_tick()

    assert mock_audio.muted is False
    assert state.mic_muted is False
    assert len(state.recent_speeches) == 0
    mock_client.analyze.assert_not_called()


async def test_engine_active_window_change_forces_capture_and_static_heartbeat_invokes_llm(
    tmp_data_dir: Path,
) -> None:
    bus = EventBus()
    state = StreamState()
    state.is_live = True
    cast = CastManager(bus=bus)
    mem = StreamMemory()
    reg = FeatureRegistry()

    win_state = {"win": {"process": "code.exe", "title": "VS Code"}}
    mock_screen = MagicMock()
    mock_screen.last_activity = "static"
    mock_screen.capture_if_changed.return_value = (None, True)

    mock_client = MagicMock()
    mock_client.can_call.return_value = True
    mock_client.analyze = AsyncMock(
        return_value=LLMResponse(
            scene_summary="Coding in VS Code",
            messages=[ChatMessageOut(user="fan_1", text="what are we building?")],
        )
    )

    engine = StreamEngine(
        config=AppConfig(heartbeat_interval_sec=10.0),
        state=state,
        cast=cast,
        memory=mem,
        registry=reg,
        bus=bus,
        client=mock_client,
        screen=mock_screen,
        active_window_provider=lambda: win_state["win"],
    )

    # 1. Window changed from notepad.exe -> code.exe -> forces capture_if_changed(..., force=True) and calls LLM
    state.active_window = {"process": "notepad.exe", "title": "Notes"}
    await engine._run_live_tick()
    assert mock_screen.capture_if_changed.call_args[0][1] is True
    assert mock_client.analyze.call_count == 1

    # 2. Immediate second tick on static screen with same window -> skips LLM
    mock_screen.capture_if_changed.reset_mock()
    mock_client.analyze.reset_mock()
    await engine._run_live_tick()
    assert mock_screen.capture_if_changed.call_args[0][1] is False
    mock_client.analyze.assert_not_called()

    # 3. After heartbeat_interval_sec elapses on static screen -> invokes LLM with conversational_heartbeat=True & can_skip=False
    engine._last_llm_at -= 15.0
    await engine._run_live_tick()
    assert mock_client.analyze.call_count == 1
    sent_ctx = mock_client.analyze.call_args[0][1]
    assert sent_ctx.get("conversational_heartbeat") is True
    assert "can_skip" not in sent_ctx
    assert isinstance(mock_client.temperature, float)


async def test_engine_local_voice_trigger_handles_mic_check_and_pause(tmp_data_dir: Path) -> None:
    import numpy as np

    bus = EventBus()
    state = StreamState()
    queued: list[list[dict]] = []
    bus.subscribe("chat.queued", lambda p: queued.append(p["messages"]))

    mock_stt = MagicMock()
    mock_stt.transcribe_or_wav = AsyncMock(return_value=("ребят, меня слышно?", None))
    mock_client = MagicMock()
    mock_client.can_call.return_value = True
    mock_client.analyze = AsyncMock(return_value=LLMResponse())
    mock_screen = MagicMock()
    mock_screen.last_activity = "static"
    mock_screen.capture_if_changed.return_value = (None, True)

    engine = StreamEngine(
        config=AppConfig(chat_language="ru"),
        state=state,
        cast=CastManager(bus=bus),
        memory=StreamMemory(),
        registry=FeatureRegistry(),
        bus=bus,
        client=mock_client,
        stt=mock_stt,
        screen=mock_screen,
    )
    engine._speech_queue.put_nowait((np.ones(10, dtype=np.float32), "normal"))
    await engine._run_live_tick()

    assert len(queued) == 1
    assert 3 <= len(queued[0]) <= 4
    mock_client.analyze.assert_not_called()

    # Pause trigger sets state.chat_paused
    mock_stt.transcribe_or_wav = AsyncMock(return_value=("пауза чат, дайте почитать", None))
    engine._speech_queue.put_nowait((np.ones(10, dtype=np.float32), "normal"))
    await engine._run_live_tick()
    assert state.is_chat_paused() is True


async def test_structured_tick_and_llm_logging_excludes_base64(tmp_data_dir: Path, caplog) -> None:
    import logging

    bus = EventBus()
    state = StreamState()
    mock_screen = MagicMock()
    mock_screen.last_activity = "active"
    mock_screen.capture_if_changed.return_value = (b"\xff\xd8fakejpeg", False)
    mock_client = MagicMock()
    mock_client.can_call.return_value = True
    mock_client.last_latency_ms = 420.5
    mock_client.last_error = ""
    mock_client.analyze = AsyncMock(
        return_value=LLMResponse(
            scene_summary="Fighting Malenia in Elden Ring",
            hype_delta=12,
            messages=[ChatMessageOut(user="fan_1", text="close call!")],
        )
    )
    engine = StreamEngine(
        config=AppConfig(),
        state=state,
        cast=CastManager(bus=bus),
        memory=StreamMemory(),
        registry=FeatureRegistry(),
        bus=bus,
        client=mock_client,
        screen=mock_screen,
        active_window_provider=lambda: {"process": "eldenring.exe", "title": "ELDEN RING"},
    )
    with caplog.at_level(logging.INFO, logger="core.engine"):
        await engine._run_live_tick()

    txt = caplog.text
    assert "[TICK]" in txt
    assert "eldenring.exe" in txt
    assert "[LLM]" in txt
    assert "Fighting Malenia in Elden Ring" in txt
    assert "data:image/jpeg;base64" not in txt


async def test_engine_spawn_live_tick_logs_exception_and_aclose_closes_clients(tmp_data_dir: Path, caplog) -> None:
    import logging

    bus = EventBus()
    state = StreamState()
    mock_client = MagicMock()
    mock_client.aclose = AsyncMock()
    mock_stt = MagicMock()
    mock_stt.aclose = AsyncMock()

    engine = StreamEngine(
        config=AppConfig(),
        state=state,
        cast=CastManager(bus=bus),
        memory=StreamMemory(),
        registry=FeatureRegistry(),
        bus=bus,
        client=mock_client,
        stt=mock_stt,
    )

    async def _boom(bypass_cooldown_for_voice: bool = False) -> float:
        raise RuntimeError("boom tick error")

    engine._run_live_tick = _boom  # type: ignore[method-assign]
    with caplog.at_level(logging.ERROR, logger="core.engine"):
        task = engine._spawn_live_tick_task(bypass_cooldown_for_voice=True)
        await asyncio.sleep(0.02)

    assert task.done()
    assert task not in engine._inflight_tasks
    assert "boom tick error" in caplog.text

    await engine.aclose()
    mock_client.aclose.assert_awaited_once()
    mock_stt.aclose.assert_awaited_once()
