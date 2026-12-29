from __future__ import annotations

import json
import time
from typing import Any, Optional

from config import resource_path
from core.cast import CastManager
from core.features.registry import FeatureRegistry
from core.memory import StreamMemory
from core.state import StreamState


def load_available_emotes() -> list[str]:
    manifest_path = resource_path("overlay/web/assets/emotes/emotes_manifest.json")
    if manifest_path.exists():
        try:
            data = json.loads(manifest_path.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                return sorted(data.keys())
        except Exception:
            pass
    return ["KEKW", "OMEGALUL", "PogChamp", "catJAM", "monkaS", "Sadge", "LULW", "EZ", "Clap"]


def build_system_prompt(
    registry: FeatureRegistry,
    emotes: Optional[list[str]] = None,
    custom_instructions: str = "",
) -> str:
    """Assemble 100% static, prompt-cache-friendly system prompt once at startup."""
    emote_list = ", ".join(emotes if emotes is not None else load_available_emotes())
    feature_blocks = registry.build_prompt_instructions()
    custom_block = f"\nCUSTOM STREAMER INSTRUCTIONS:\n{custom_instructions.strip()}\n" if custom_instructions.strip() else ""

    return (
        "You are simulating a hyper-realistic English-language Twitch livestream chat reacting in real time "
        "to the streamer's screen and microphone.\n\n"
        "CORE REALISM RULES:\n"
        "- Generate 3 to 7 authentic Twitch chat messages matching the current hype and stream_context.\n"
        "- If an audio clip is attached in the user message, listen closely and react directly to what the streamer said.\n"
        "- Use real Twitch slang and ONLY emotes from this list: "
        f"[{emote_list}].\n"
        "- Respect viewer tiers:\n"
        "  * 'newcomer': first-time or casual chatter. Reacts ONLY to live screen/speech. NEVER reference long_term_memories.\n"
        "  * 'familiar': returning viewer who may reference their own personal_notes.\n"
        "  * 'regular' / 'mod': loyal community members who know inside jokes and CAN reference long_term_memories.\n"
        "- During calmer moments (hype < 50), chatters may naturally share brief life snippets or ask genuine questions "
        "(set opens_thread: true).\n"
        "- If the streamer answered or acknowledged a pending_thread or viewer, emit an interaction_updates entry "
        "(viewer_note, loyalty_boost 2-4, and also_save_global_memory if stream-wide lore).\n"
        "- If the game/topic/vibe changed, set stream_context_update.should_update = true.\n\n"
        "REGISTERED FEATURE RULES:\n"
        f"{feature_blocks}\n"
        f"{custom_block}\n"
        "OUTPUT FORMAT: Respond with STRICT valid JSON matching this schema (no markdown fences):\n"
        "{\n"
        '  "scene_summary": "concise 1-sentence summary of what happened",\n'
        '  "hype_delta": 0,\n'
        '  "stream_context_update": {"should_update": false, "category": "", "topic": "", "vibe": "chill"},\n'
        '  "interaction_updates": [{"user": "", "viewer_note": "", "loyalty_boost": 2, "also_save_global_memory": false, "global_summary": "", "global_tags": [], "importance": 3}],\n'
        '  "memorable_moment": {"should_save": false, "summary": "", "tags": [], "importance": 3},\n'
        '  "messages": [{"user": "name", "tier": "newcomer|familiar|regular|mod", "archetype": "troll|hype|mod|backseater|spammer|wholesome|curious", "badges": [], "color": "#9147FF", "text": "...", "opens_thread": false}],\n'
        '  "events": []\n'
        "}"
    )


def build_user_context(
    state: StreamState,
    cast: CastManager,
    memory: StreamMemory,
    registry: FeatureRegistry,
    query: str = "",
    query_embedding: Optional[list[float]] = None,
) -> dict[str, Any]:
    """Build compact single-turn snapshot for the user message."""
    now = time.time()
    state.prune_expired_threads()

    scenes = [
        {"ago_sec": max(0, int(now - ts)), "summary": text}
        for ts, text in state.recent_scenes
    ]
    speeches = [
        {"ago_sec": max(0, int(now - ts)), "text": text}
        for ts, text in state.recent_speeches
    ]
    messages = list(state.recent_messages)
    pending = [
        {"user": t.user, "text": t.text, "ago_sec": max(0, int(now - t.created_at))}
        for t in state.pending_threads
    ]

    effective_query = query.strip() or " ".join(
        [state.stream_context.category, state.stream_context.topic]
        + [s["summary"] for s in scenes[-2:]]
    )
    memories = memory.retrieve(effective_query, top_k=3, query_embedding=query_embedding)

    return {
        "stream_context": state.stream_context.model_dump(),
        "live_state": {"viewers": state.viewers, "hype": state.hype},
        "recent_scenes": scenes,
        "recent_speeches": speeches,
        "recent_messages": messages,
        "pending_threads": pending,
        "known_viewers": cast.sample_known_viewers(),
        "long_term_memories": memories,
        "feature_states": registry.collect_context_states(state),
    }
