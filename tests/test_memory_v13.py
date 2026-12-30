from __future__ import annotations

import json
from pathlib import Path

from fastapi.testclient import TestClient

from config import AppConfig
from core.cast import CastManager
from core.engine import StreamEngine
from core.event_bus import EventBus
from core.features.registry import FeatureRegistry
from core.memory import StreamMemory, strip_memory_quotes
from core.memory_summarizer import SpacedSummarizer
from core.state import StreamState
from core.ws_server import create_app


def test_strip_memory_quotes_and_backward_compatible_load(tmp_data_dir: Path) -> None:
    assert strip_memory_quotes('Streamer said "never give up" on «boss»') == "Streamer said never give up on boss"
    mem_path = tmp_data_dir / "stream_memory.json"
    # Legacy JSON without keywords/sticky/cooldown fields
    mem_path.write_text(
        json.dumps(
            {
                "schema_version": 1,
                "entries": [
                    {"summary": "Beat Malenia at 1 HP", "tags": ["boss", "elden"], "importance": 5}
                ],
            }
        ),
        encoding="utf-8",
    )
    mem = StreamMemory(path=mem_path)
    assert len(mem.entries) == 1
    assert mem.entries[0].cooldown_sec == 180.0
    assert mem.entries[0].sticky_ticks == 0

    added = mem.add_memory(summary='Chat nicknamed him "BreadMaster"', tags=["meme"], importance=4)
    assert '"' not in added.summary
    assert "BreadMaster" in added.summary


def test_memory_keyword_sticky_and_cooldown_windows(tmp_data_dir: Path) -> None:
    mem = StreamMemory(path=tmp_data_dir / "stream_memory.json")
    mem.add_memory(
        summary="Chat meme about pineapple pizza",
        tags=["food"],
        keywords=["pineapple"],
        sticky_ticks=2,
        cooldown_sec=120.0,
        importance=4,
    )
    mem.add_memory(
        summary="General Elden Ring build note",
        tags=["build"],
        keywords=["katana"],
        sticky_ticks=0,
        cooldown_sec=120.0,
        importance=3,
    )

    now = 1000.0
    # Tick 1: keyword triggers pineapple memory and activates sticky for ticks 2..3
    r1 = mem.retrieve("pineapple", top_k=1, tick_index=1, now=now)
    assert len(r1) == 1 and "pineapple" in r1[0]["summary"].lower()

    # Tick 2: still within sticky_ticks window even without query match
    r2 = mem.retrieve("unrelated", top_k=1, tick_index=2, now=now + 5.0)
    assert len(r2) == 1 and "pineapple" in r2[0]["summary"].lower()

    # Tick 4: sticky expired, cooldown (120s) suppresses pineapple memory
    r4 = mem.retrieve("pineapple", top_k=1, tick_index=4, now=now + 15.0)
    assert all("pineapple" not in item["summary"].lower() for item in r4)

    # Tick 5 after cooldown: eligible again
    r5 = mem.retrieve("pineapple", top_k=1, tick_index=5, now=now + 130.0)
    assert len(r5) == 1 and "pineapple" in r5[0]["summary"].lower()


def test_memory_crud_methods(tmp_data_dir: Path) -> None:
    mem = StreamMemory(path=tmp_data_dir / "stream_memory.json")
    mem.add_memory(summary="First lore", tags=["lore"], keywords=["first"], importance=3)
    assert len(mem.list_entries()) == 1

    ok = mem.update_entry(0, summary='"Updated" lore', keywords=["updated"], cooldown_sec=60.0)
    assert ok is True
    assert mem.entries[0].summary == "Updated lore"
    assert mem.entries[0].keywords == ["updated"]
    assert mem.entries[0].cooldown_sec == 60.0

    assert mem.delete_entry(0) is True
    assert len(mem.entries) == 0


def test_spaced_summarizer_compresses_only_evicted_items() -> None:
    summarizer = SpacedSummarizer(batch_messages=4, batch_scenes=2, max_summaries=4)
    state = StreamState()
    # Fill 24 messages (inside active window -> zero summaries yet)
    for i in range(24):
        state.add_message({"user": f"u{i}", "text": f"msg {i}"})
    assert state.summarizer.get_summaries() == []

    # Push 8 more messages so 8 old messages evict into summarizer
    for i in range(24, 32):
        state.add_message({"user": f"u{i}", "text": f'msg "{i}" boss fight'})
    assert len(state.summarizer.get_summaries()) >= 1
    assert '"' not in state.summarizer.get_summaries()[0]

    # Direct unit test of SpacedSummarizer batching
    for i in range(4):
        summarizer.on_evicted_message({"user": "alice", "text": f'turn "{i}"'})
    assert len(summarizer.get_summaries()) == 1


def test_memories_consumer_api_and_debug_gating(tmp_data_dir: Path) -> None:
    cfg = AppConfig(debug_mode=False)
    state = StreamState()
    cast = CastManager()
    mem = StreamMemory()
    mem.add_memory(summary="Channel lore", tags=["lore"], importance=4)
    reg = FeatureRegistry()
    bus = EventBus()
    engine = StreamEngine(config=cfg, state=state, cast=cast, memory=mem, registry=reg, bus=bus)
    app = create_app(config=cfg, state=state, cast=cast, memory=mem, registry=reg, bus=bus, engine=engine)
    client = TestClient(app)

    # Consumer memory API works when debug_mode=False
    r_get = client.get("/api/memories")
    assert r_get.status_code == 200
    assert r_get.json()["count"] == 1

    r_put = client.put("/api/memories/0", json={"summary": '"Edited" lore', "keywords": ["edited"], "cooldown_sec": 90})
    assert r_put.status_code == 200
    assert mem.entries[0].summary == "Edited lore"

    r_del = client.delete("/api/memories/0")
    assert r_del.status_code == 200
    assert len(mem.entries) == 0

    # Debug memory endpoint remains strictly 403
    assert client.get("/api/debug/memory").status_code == 403


def test_engine_uses_separate_llm_tick_counter_for_sticky_memories(tmp_data_dir: Path) -> None:
    from unittest.mock import AsyncMock, MagicMock
    from ai.schemas import LLMResponse

    cfg = AppConfig(demo_mode=False, api_key="test-key", api_cooldown_sec=4.0)
    state = StreamState()
    state.is_live = True
    cast = CastManager()
    mem = StreamMemory()
    mem.add_memory(summary="Bread meme", tags=["meme"], keywords=["bread"], sticky_ticks=2, cooldown_sec=180.0)
    reg = FeatureRegistry()
    bus = EventBus()
    client = MagicMock()
    client.can_call.return_value = True
    client.analyze = AsyncMock(return_value=LLMResponse(scene_summary="Playing", hype_delta=0, messages=[]))
    engine = StreamEngine(config=cfg, state=state, cast=cast, memory=mem, registry=reg, bus=bus, client=client)

    # Simulate 10 seconds of 1 Hz background ticks
    engine._tick_counter = 10
    assert engine._llm_tick_counter == 0

    import asyncio
    asyncio.run(engine._run_live_tick())
    assert engine._llm_tick_counter == 1
    assert engine._tick_counter == 10
