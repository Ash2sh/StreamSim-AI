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
                user="ariavibes",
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
                user="kaizer_mod",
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
                user="dante_btw",
                tier=ViewerTier.REGULAR,
                archetype=Archetype.TROLL,
                badges=["founder", "sub"],
                color="#FF4500",
                text="NO SHOT YOU LIVED THAT OMEGALUL",
            ),
            ChatMessageOut(
                user="ryuu_fps",
                tier=ViewerTier.REGULAR,
                archetype=Archetype.BACKSEATER,
                badges=["sub"],
                color="#1E90FF",
                text="frame perfect dodge PogChamp",
            ),
            ChatMessageOut(
                user="mochi_irl",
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
                "user": "dante_btw",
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
                user="kaizer_mod",
                tier=ViewerTier.MOD,
                archetype=Archetype.MOD,
                badges=["mod", "founder"],
                color="#00AD03",
                text="lock in time GIGACHAD",
            ),
        ],
        events=[{"type": "echo_burst", "tokens": ["GIGACHAD", "Clap"], "count": 4}],
    ),
    LLMResponse(
        scene_summary="Funny fail — walked straight into an obvious trap",
        hype_delta=14,
        memorable_moment=MemorableMoment(
            should_save=True,
            summary="Walked straight into the most obvious spike trap on stream",
            tags=["fail", "trap", "kekw"],
            importance=3,
        ),
        messages=[
            ChatMessageOut(
                user="dante_btw",
                tier=ViewerTier.REGULAR,
                archetype=Archetype.TROLL,
                badges=["founder", "sub"],
                color="#FF4500",
                text="AIN'T NO WAY BRO WALKED RIGHT INTO THAT KEKW",
            ),
            ChatMessageOut(
                user="ariavibes",
                tier=ViewerTier.REGULAR,
                archetype=Archetype.WHOLESOME,
                badges=["vip", "sub"],
                color="#FF69B4",
                text="it happens to the best of us PepeHands",
            ),
        ],
        events=[{"type": "echo_burst", "tokens": ["KEKW", "OMEGALUL", "LULW", "ICANT"], "count": 6}],
    ),
    LLMResponse(
        scene_summary="Clutch clear — beat the challenge with 2 seconds left",
        hype_delta=20,
        messages=[
            ChatMessageOut(
                user="ryuu_fps",
                tier=ViewerTier.REGULAR,
                archetype=Archetype.BACKSEATER,
                badges=["sub"],
                color="#1E90FF",
                text="CLEANEST CLEAR ALL WEEK EZ Clap",
            ),
            ChatMessageOut(
                user="mochi_irl",
                tier=ViewerTier.REGULAR,
                archetype=Archetype.HYPE,
                badges=["prime", "sub"],
                color="#DAA520",
                text="PAY UP CHAT POGGERS",
            ),
        ],
        events=[
            {"type": "challenge", "action": "complete"},
            {"type": "echo_burst", "tokens": ["EZ", "Clap", "POGGERS"], "count": 6},
        ],
    ),
    LLMResponse(
        scene_summary="Chill post-boss cooldown banter with chat",
        hype_delta=-12,
        messages=[
            ChatMessageOut(
                user="late_night_dev",
                tier=ViewerTier.NEWCOMER,
                archetype=Archetype.CURIOUS,
                badges=[],
                color="#00FF7F",
                text="just tuned in while coding, vibes are immaculate here",
                opens_thread=True,
            ),
            ChatMessageOut(
                user="ariavibes",
                tier=ViewerTier.REGULAR,
                archetype=Archetype.WHOLESOME,
                badges=["vip", "sub"],
                color="#FF69B4",
                text="hydrate check!! take a sip of water catJAM",
            ),
        ],
        events=[],
    ),
]


class DemoSimulator:
    """Offline stream simulator that exercises regulars, Q&A, pacing, and events without an API key."""

    def __init__(self, engine: "StreamEngine") -> None:
        self.engine = engine
        self._cycle = itertools.cycle(_DEMO_SCENES)

    def _remap_demo_handles(self, resp: LLMResponse) -> LLMResponse:
        cast_viewers = getattr(getattr(self.engine, "cast", None), "viewers", {}) or {}
        regs = [v for v in cast_viewers.values() if v.tier.value == "regular"]
        mods = [v for v in cast_viewers.values() if v.tier.value == "mod"]
        if not regs and not mods:
            return resp
        alias_map: dict[str, tuple[str, ViewerTier, list[str], str]] = {}
        if mods:
            m = mods[0]
            alias_map["kaizer_mod"] = (m.username, m.tier, list(m.badges), m.color)
        for idx, legacy_name in enumerate(("dante_btw", "ariavibes", "ryuu_fps", "mochi_irl")):
            if regs:
                r = regs[idx % len(regs)]
                alias_map[legacy_name] = (r.username, r.tier, list(r.badges), r.color)
        if not alias_map:
            return resp

        new_msgs = []
        for msg in resp.messages:
            mapped = alias_map.get(msg.user)
            if mapped:
                u, t, b, c = mapped
                new_msgs.append(msg.model_copy(update={"user": u, "tier": t, "badges": b, "color": c}))
            else:
                new_msgs.append(msg)
        new_events = []
        for ev in resp.events:
            if isinstance(ev, dict) and ev.get("user") in alias_map:
                new_events.append({**ev, "user": alias_map[ev["user"]][0]})
            else:
                new_events.append(ev)
        return resp.model_copy(update={"messages": new_msgs, "events": new_events})

    async def run_one_tick(self) -> None:
        resp = self._remap_demo_handles(next(self._cycle))
        await self.engine.apply_llm_response(resp, retrieved_memories=[], frame_diff_skipped=False)
