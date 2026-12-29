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
