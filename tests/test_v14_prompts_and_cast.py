from __future__ import annotations

import asyncio
import json
from pathlib import Path
from unittest.mock import MagicMock

from ai.prompts import build_system_prompt
from ai.schemas import ChatMessageOut, LLMResponse, MemorableMoment, StreamContextUpdate
from config import AppConfig
from core.cast import NAME_PAINT_PRESETS, CastManager
from core.engine import StreamEngine
from core.event_bus import EventBus
from core.features.registry import FeatureRegistry
from core.memory import StreamMemory
from core.state import StreamState


def test_prompts_tone_balance_newcomer_variety_memory_triggers_and_voice_switch() -> None:
    reg = FeatureRegistry()
    sys_prompt = build_system_prompt(reg, emotes=["KEKW", "PogChamp"], chat_language="ru")

    assert "TONE BALANCE" in sys_prompt
    # No webcam-hallucinating facial-expression example
    assert "ну и лицо у тебя" not in sys_prompt
    # Newcomer anti-generic-greeting guidance
    assert "привет всем, а что за игра?" in sys_prompt
    # Positive memory saving criteria
    assert "should_save" in sys_prompt and "inside joke" in sys_prompt.lower()
    # Voice-only context update rule
    assert "screen_unchanged" in sys_prompt


def test_legacy_viewers_json_backfills_name_paints_restrained(tmp_data_dir: Path) -> None:
    viewers_path = tmp_data_dir / "viewers.json"
    legacy_data = {
        "schema_version": 1,
        "viewers": {
            "mod_legacy": {"username": "mod_legacy", "tier": "mod", "archetype": "mod", "loyalty": 30, "messages_seen": 50},
            "reg_one": {"username": "reg_one", "tier": "regular", "archetype": "hype", "loyalty": 20, "messages_seen": 30},
            "reg_two": {"username": "reg_two", "tier": "regular", "archetype": "curious", "loyalty": 15, "messages_seen": 20},
            "reg_three": {"username": "reg_three", "tier": "regular", "archetype": "troll", "loyalty": 10, "messages_seen": 12},
            "new_one": {"username": "new_one", "tier": "newcomer", "archetype": "hype", "loyalty": 1, "messages_seen": 1},
        },
    }
    viewers_path.write_text(json.dumps(legacy_data), encoding="utf-8")

    cast = CastManager(path=viewers_path)
    painted = [v for v in cast.viewers.values() if v.name_paint]
    assert len(painted) == 2
    assert all(v.name_paint in NAME_PAINT_PRESETS for v in painted)
    assert cast.viewers["new_one"].name_paint == ""

    # Reloading does not overwrite existing paints
    cast2 = CastManager(path=viewers_path)
    assert [v.name_paint for v in cast2.viewers.values() if v.name_paint] == [v.name_paint for v in painted]


def test_voice_only_stream_context_switch_and_milestone_memory_saving(tmp_data_dir: Path) -> None:
    async def _run() -> None:
        cfg = AppConfig(demo_mode=False, api_key="test-key")
        bus = EventBus()
        state = StreamState()
        state.is_live = True
        state.stream_context.category = "Elden Ring"
        state.active_window = {"process": "eldenring.exe", "title": "Elden Ring"}
        cast = CastManager(bus=bus)
        mem = StreamMemory()
        reg = FeatureRegistry()

        engine = StreamEngine(
            config=cfg,
            state=state,
            cast=cast,
            memory=mem,
            registry=reg,
            bus=bus,
            client=MagicMock(),
        )
        engine._primary_activity_process = "eldenring.exe"

        # 1. Voice-only switch to Just Chatting while screen_unchanged=True and same game process focused
        resp = LLMResponse(
            scene_summary="",
            hype_delta=3,
            stream_context_update=StreamContextUpdate(
                should_update=True,
                category="Just Chatting",
                topic="Chatting about plans",
                vibe="chill",
            ),
            memorable_moment=MemorableMoment(
                should_save=True,
                summary="Switched from Elden Ring to chat Q&A after beat",
                tags=["milestone", "eldenring"],
                importance=4,
            ),
            messages=[ChatMessageOut(user="test_user", text="хороший план")],
        )
        await engine.apply_llm_response(
            resp,
            retrieved_memories=[],
            frame_diff_skipped=True,
            has_fresh_voice=True,
            fresh_speech="окей переключаемся на просто пообщаемся",
        )
        assert state.stream_context.category == "Just Chatting"
        assert state.stream_context.topic == "Chatting about plans"
        assert len(mem.entries) >= 1
        assert any("Elden Ring" in e.summary for e in mem.entries)

        # 2. Switching to a named game also saves a deduplicated milestone memory automatically
        resp2 = LLMResponse(
            scene_summary="Playing Balatro",
            stream_context_update=StreamContextUpdate(
                should_update=True,
                category="Balatro",
                topic="Gold stake run",
                vibe="tryhard",
            ),
        )
        await engine.apply_llm_response(resp2, retrieved_memories=[], frame_diff_skipped=False)
        assert any("Balatro" in e.summary for e in mem.entries)

    asyncio.run(_run())
