from __future__ import annotations

import itertools
from typing import TYPE_CHECKING

from ai.schemas import (
    Archetype,
    ChatMessageOut,
    InteractionUpdate,
    LLMResponse,
    MemorableMoment,
    StreamContextUpdate,
    ViewerTier,
)

if TYPE_CHECKING:
    from core.engine import StreamEngine


_DEMO_SCENES: list[LLMResponse] = [
    LLMResponse(
        scene_summary="Streamer booted up the game and is chatting with early viewers",
        hype_delta=8,
        stream_context_update=StreamContextUpdate(
            should_update=True,
            category="Indie Arcade",
            topic="Warm-up run & hanging out with chat",
            vibe="chill",
        ),
        messages=[
            ChatMessageOut(
                user="pixel_aria",
                tier=ViewerTier.REGULAR,
                archetype=Archetype.WHOLESOME,
                badges=["vip", "sub"],
                color="#FF69B4",
                text="yooo evening everyone! how was your day?",
                opens_thread=True,
            ),
            ChatMessageOut(
                user="berlin_pixel",
                tier=ViewerTier.NEWCOMER,
                archetype=Archetype.CURIOUS,
                badges=[],
                color="#DAA520",
                text="first time catching you live, what's the goal today?",
                opens_thread=True,
            ),
            ChatMessageOut(
                user="ModBot_Kai",
                tier=ViewerTier.MOD,
                archetype=Archetype.MOD,
                badges=["mod", "founder"],
                color="#00AD03",
                text="welcome in @berlin_pixel! grab some snacks catJAM",
            ),
        ],
        events=[{"type": "echo_burst", "tokens": ["catJAM", "PogChamp"], "count": 4}],
    ),
    LLMResponse(
        scene_summary="Close call on the first boss, chat goes wild",
        hype_delta=22,
        memorable_moment=MemorableMoment(
            should_save=True,
            summary="Survived boss phase 2 with 1 HP left",
            tags=["boss", "clutch", "1hp"],
            importance=4,
        ),
        messages=[
            ChatMessageOut(
                user="GigaWhale42",
                tier=ViewerTier.REGULAR,
                archetype=Archetype.TROLL,
                badges=["founder", "sub"],
                color="#FF4500",
                text="NO SHOT YOU LIVED THAT OMEGALUL",
            ),
            ChatMessageOut(
                user="frame_perfect",
                tier=ViewerTier.REGULAR,
                archetype=Archetype.BACKSEATER,
                badges=["sub"],
                color="#1E90FF",
                text="frame perfect dodge PogChamp",
            ),
            ChatMessageOut(
                user="snack_gremlin",
                tier=ViewerTier.REGULAR,
                archetype=Archetype.HYPE,
                badges=["prime", "sub"],
                color="#DAA520",
                text="MY HEART RATE MONKAS monkaS",
            ),
        ],
        events=[
            {"type": "echo_burst", "tokens": ["PogChamp", "POGGERS", "monkaS"], "count": 6},
            {
                "type": "donation",
                "user": "GigaWhale42",
                "amount": 15.0,
                "voice_style": "male_energetic",
                "text": "Fifteen bucks says you cannot beat the next stage without healing!",
            },
            {
                "type": "challenge",
                "action": "propose",
                "title": "No Healing Stage",
                "description": "Clear the next stage without using any heals",
                "duration_sec": 90,
                "reward_usd": 25.0,
            },
        ],
    ),
    LLMResponse(
        scene_summary="Streamer answered berlin_pixel and joked with chat",
        hype_delta=-5,
        interaction_updates=[
            InteractionUpdate(
                user="berlin_pixel",
                viewer_note="Joined for the first time and asked about the run goal",
                loyalty_boost=3,
            )
        ],
        messages=[
            ChatMessageOut(
                user="berlin_pixel",
                tier=ViewerTier.FAMILIAR,
                archetype=Archetype.CURIOUS,
                badges=["sub"],
                color="#DAA520",
                text="thanks for the shoutout! locking in for this run Clap",
            ),
            ChatMessageOut(
                user="ModBot_Kai",
                tier=ViewerTier.MOD,
                archetype=Archetype.MOD,
                badges=["mod", "founder"],
                color="#00AD03",
                text="lock in time GIGACHAD",
            ),
        ],
        events=[{"type": "echo_burst", "tokens": ["GIGACHAD", "Clap"], "count": 4}],
    ),
]


class DemoSimulator:
    """Offline stream simulator that exercises regulars, Q&A, pacing, and events without an API key."""

    def __init__(self, engine: "StreamEngine") -> None:
        self.engine = engine
        self._cycle = itertools.cycle(_DEMO_SCENES)

    async def run_one_tick(self) -> None:
        resp = next(self._cycle)
        await self.engine.apply_llm_response(resp, retrieved_memories=[], frame_diff_skipped=False)
