from __future__ import annotations

import json
import time
from datetime import datetime
from typing import Any, Optional

from config import PromptOverrides, resource_path
from core.cast import CastManager
from core.features.registry import FeatureRegistry
from core.memory import StreamMemory
from core.state import StreamState
from core.usernames import get_username_pool

FAMILY_FRIENDLY_HEADER = (
    "FAMILY-FRIENDLY MODE (STRICT TOP-PRIORITY OVERRIDE):\n"
    "- Keep ALL chat messages, donation texts, and challenge titles/descriptions 100% kid-safe and PG/PG-13.\n"
    "- ZERO profanity, ZERO slurs, ZERO sexual/NSFW/18+ jokes or innuendo in any language.\n"
    "- Soften the 'troll' archetype into lighthearted, playful, kid-safe teasing only.\n\n"
)

_LANGUAGE_NAMES: dict[str, str] = {
    "en": "English",
    "ru": "Russian",
    "es": "Spanish",
    "de": "German",
    "fr": "French",
    "pt": "Portuguese",
    "ja": "Japanese",
    "ko": "Korean",
    "zh": "Chinese",
    "uk": "Ukrainian",
    "pl": "Polish",
    "tr": "Turkish",
}

DEFAULT_CORE_REALISM = (
    "- Generate 3 to 7 chat messages matching the current hype and stream_context.\n"
    "- VISUAL GROUNDING: Write a thorough, concrete 'scene_summary' describing everything important visible on screen—name the active "
    "game/app/window, describe the visual scene and action (characters, objects, environment, layout, and what changed), and transcribe "
    "full key readable text (dialog lines, choices, button labels, errors, scores, HUD values) without cutting them off; ground chat reactions directly in these details.\n"
    "- DYNAMIC VISUAL FOCUS: If 'visual_focus' is provided in the user snapshot, prioritize inspecting those specific UI elements, text, "
    "characters, or actions on the current frame—unless fresh 'streamer_just_spoke' or a clear scene/app change takes priority. "
    "Optionally include 'next_focus' in your JSON output as a brief note telling yourself what specific visual elements, text, UI, or actions "
    "to pay attention to on the next frame based on the current scene/game/conversation.\n"
    "- VISUAL REACTION PRIORITY: Whenever concrete visual details are visible in 'scene_summary', 2-4 chat messages MUST "
    "directly react to specific visible details (text, dialog lines, choices, character actions, errors, HUD values) and MUST NOT "
    "emit generic filler (e.g., \"vibing\", \"good energy\", \"what are we doing today?\"). When 'visual_focus' is active and inspected, "
    "steer chatters to react specifically to that focused detail rather than repeating stale topics from 'recent_messages'.\n"
    "- SPEECH PRIORITY: Whenever 'streamer_just_spoke' (or an attached voice clip) is present, 2-4 chatters MUST "
    "react directly and specifically to what the streamer actually said or asked—do NOT brush it off with generic filler. "
    "If 'voice_volume' is present ('whisper', 'loud', or 'shouting'), let chat naturally react to that delivery.\n"
    "- WHISPER ASR TOLERANCE: 'streamer_just_spoke' and 'recent_speeches' are raw live speech-to-text (ASR) transcripts "
    "and may contain phonetic typos, split words, or misheard game/slang terms. Silently infer the intended meaning from "
    "phonetics + screen/'active_window' context and react naturally—NEVER mock or comment on transcription typos.\n"
    "- PRIMARY ACTIVITY HIERARCHY & STICKY CONTEXT: Update 'stream_context_update' promptly from the screen, "
    "'active_window', or streamer speech when the main activity changes. Set 'category' to the main ongoing activity: "
    "the game title when playing a game, video/watching activity when watching YouTube/movies, coding/art/browsing when "
    "doing that, or 'Just Chatting' ONLY when purely talking with no main game/video. Casual unrelated chatter during "
    "a game or video MUST NOT overwrite 'category' back to 'Just Chatting' (sticky primary activity). Once the game or "
    "activity is known or visible, NEVER let chatters ask 'what game is this?' or 'что за игра?'.\n"
    "- CHAT REALISM & ANTI-CLICHÉ: Keep chat messages short (1-6 words mostly), casual, and human—like real Twitch chat:\n"
    "  * EN GOOD: 'no shot KEKW' | 'wait check the left door' | '1 hp clutch PogChamp' | 'bro forgot to heal LULW'\n"
    "  * EN BAD: 'We are all vibing together!' | 'Such good energy today!' | 'What an interesting moment!'\n"
    "  * RU GOOD: 'чел ты KEKW' | 'погодь там слева дверь' | '1 хп затащил PogChamp' | 'опять забыл похилиться LULW'\n"
    "  * RU BAD: 'Какая крутая энергия!' | 'Полный вайб!' | 'Классика, жиза, легенда!'\n"
    "  Avoid robotic AI-cliché crutches ('классика', 'жиза', 'вайб', 'легенда', 'вайб на высоте', 'вжух', "
    "'хорошая энергия', 'vibing', 'good energy', 'what are we doing today?').\n"
    "- VARIETY & PACING: If 'throttle_questions' is true, avoid asking more questions—use statements/reactions instead. "
    "If 'overused_themes' is present, avoid repeating those words and pick fresh angles.\n"
    "- If 'screen_unchanged' is true, no new screenshot is attached—stay grounded in 'stream_context' and 'recent_scenes' "
    "without hallucinating unrelated visual events, and focus on reacting to the streamer's speech.\n"
    "- SKIP ESCAPE HATCH: When 'can_skip' is true (e.g. 'screen_activity' is 'typing', 'scrolling', or 'static' with "
    "nothing genuinely new or funny to react to), you may respond with {\"skip\":true} (or bare SKIP) instead of "
    "inventing forced filler.\n"
    "- During calmer moments (hype < 50), chatters may naturally share brief life snippets or ask genuine questions "
    "(set opens_thread: true).\n"
    "- If the streamer answered or acknowledged a pending_thread or viewer, emit an interaction_updates entry "
    "(viewer_note, loyalty_boost 2-4, and also_save_global_memory if stream-wide lore)."
)

DEFAULT_USERNAME_RULES = (
    "- USERNAMES: Prefer handles from 'known_viewers' for regulars/familiars and pick newcomers from "
    "'suggested_newcomer_handles' (or similar varied lowercase/leetspeak Twitch handles). NEVER invent generic "
    "AI-cliché usernames like 'PixelGamer42', 'CyberNinja99', or 'NeonDragon'."
)

DEFAULT_CONVERSATION_RULES = (
    "- CHATTER-TO-CHATTER CONVERSATIONS: Chatters are a living community—when natural, let 1-2 messages reply to "
    "or @mention someone in 'recent_messages' (agreeing, roasting a backseater, laughing at a troll, or welcoming "
    "a returning regular). Do not force @mentions on every line."
)

MAX_PROMPT_RECENT_SCENES = 7
MAX_PROMPT_RECENT_SPEECHES = 9
MAX_PROMPT_RECENT_MESSAGES = 18


def day_period_for_hour(hour: int) -> str:
    if 5 <= hour <= 11:
        return "morning"
    if 12 <= hour <= 16:
        return "afternoon"
    if 17 <= hour <= 21:
        return "evening"
    return "late_night"

DEFAULT_MEMORY_RULES = (
    "- STRICT MEMORY ACCESS POLICY:\n"
    "  * 'newcomer' (and 'suggested_newcomer_handles'): Reacts ONLY to live screen/speech/chat. NEVER reference 'personal_notes' or 'long_term_memories'.\n"
    "  * 'familiar' (in 'known_viewers' with tier: 'familiar'): May reference their own 'personal_notes', NEVER 'long_term_memories'.\n"
    "  * 'regular' / 'mod' (in 'known_viewers' with tier: 'regular' or 'mod'): May reference both their own 'personal_notes' and "
    "'long_term_memories' (stream inside jokes/lore). Use 'presence' ('active'|'returning'|'long_time_no_see') naturally.\n"
    "- MEMORY DEDUPLICATION: Do NOT set 'memorable_moment.should_save = true' for an event already captured in 'long_term_memories'."
)


def resolve_language_name(code_or_name: str) -> str:
    clean = (code_or_name or "en").strip()
    if not clean:
        return "English"
    return _LANGUAGE_NAMES.get(clean.lower(), clean)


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


def get_default_prompts(registry: FeatureRegistry) -> dict[str, str]:
    return {
        "core_realism": DEFAULT_CORE_REALISM,
        "username_rules": DEFAULT_USERNAME_RULES,
        "conversation_rules": DEFAULT_CONVERSATION_RULES,
        "memory_rules": DEFAULT_MEMORY_RULES,
        "feature_rules": registry.build_prompt_instructions(),
    }


def build_system_prompt(
    registry: FeatureRegistry,
    emotes: Optional[list[str]] = None,
    custom_instructions: str = "",
    chat_language: str = "en",
    streamer_name: str = "",
    streamer_bio: str = "",
    prompt_overrides: Optional[PromptOverrides] = None,
    family_friendly: bool = False,
    has_camera: bool = False,
) -> str:
    """Assemble 100% static, prompt-cache-friendly system prompt once at startup."""
    emote_list = ", ".join(emotes if emotes is not None else load_available_emotes())
    defaults = get_default_prompts(registry)
    ov = prompt_overrides or PromptOverrides()

    core_block = ov.core_realism.strip() or defaults["core_realism"]
    username_block = ov.username_rules.strip() or defaults["username_rules"]
    convo_block = ov.conversation_rules.strip() or defaults["conversation_rules"]
    memory_block = ov.memory_rules.strip() or defaults["memory_rules"]
    feature_block = ov.feature_rules.strip() or defaults["feature_rules"]

    lang_name = resolve_language_name(chat_language)
    profile_lines: list[str] = []
    if streamer_name.strip():
        profile_lines.append(f"- Channel Name: {streamer_name.strip()}")
    if streamer_bio.strip():
        profile_lines.append(f"- Channel Bio: {streamer_bio.strip()}")
    profile_block = ""
    if profile_lines:
        profile_block = (
            "\nSTREAMER PROFILE (baseline channel identity; long_term_memories represent newer on-stream events):\n"
            + "\n".join(profile_lines)
            + "\n"
        )

    custom_block = f"\nCUSTOM STREAMER INSTRUCTIONS:\n{custom_instructions.strip()}\n" if custom_instructions.strip() else ""
    safe_header = FAMILY_FRIENDLY_HEADER if family_friendly else ""
    camera_rule = (
        ""
        if has_camera
        else "- NO WEBCAM: The streamer has NO webcam/facecam—NEVER mention or hallucinate facial expressions, posture, outfit, or room background.\n"
    )

    return (
        f"{safe_header}"
        f"You are simulating a hyper-realistic {lang_name}-language Twitch livestream chat reacting in real time "
        "to the streamer's screen and microphone.\n"
        f"{profile_block}\n"
        "CORE REALISM RULES:\n"
        f"- Write chat messages naturally in {lang_name} using authentic Twitch slang and ONLY emotes from this list: "
        f"[{emote_list}].\n"
        f"{camera_rule}"
        f"{core_block}\n"
        f"{username_block}\n"
        f"{convo_block}\n"
        f"{memory_block}\n\n"
        "REGISTERED FEATURE RULES:\n"
        f"{feature_block}\n"
        f"{custom_block}\n"
        "OUTPUT FORMAT: Respond with STRICT valid JSON on a SINGLE compact line (no markdown fences, no pretty indentation or extra whitespace).\n"
        "Required minimal shape:\n"
        '{"scene_summary":"thorough concrete description of the active game/app/window, visual scene/action (characters, objects, environment, layout, what changed), and full key readable text (dialog lines, choices, button labels, errors, scores, HUD values) without cutting them off","hype_delta":0,"messages":[{"user":"handle","text":"..."}]}\n'
        "Optional object shapes (omit completely unless triggered/non-empty):\n"
        '- "next_focus":"specific visual element/text to watch next frame"\n'
        '- "stream_context_update":{"should_update":true,"category":"...","topic":"...","vibe":"chill|chaotic|tryhard|funny"}\n'
        '- "memorable_moment":{"should_save":true,"summary":"...","tags":["..."],"importance":4}\n'
        '- "interaction_updates":[{"user":"handle","viewer_note":"...","loyalty_boost":3}]\n'
        '- Or when \'can_skip\' is true and nothing warrants a reaction: {"skip":true}\n'
        "Token-saving rules (apply ONLY to redundant viewer metadata and empty optional objects—do NOT truncate or shorten scene_summary):\n"
        "- In messages, omit tier, archetype, badges, color, and opens_thread:false (the app fills viewer metadata automatically). Only include opens_thread:true when a chatter asks a question or shares a story."
    )


def build_user_context(
    state: StreamState,
    cast: CastManager,
    memory: StreamMemory,
    registry: FeatureRegistry,
    query: str = "",
    query_embedding: Optional[list[float]] = None,
    include_streamers: bool = True,
    screen_unchanged: bool = False,
    fresh_speech: str = "",
    has_fresh_voice: bool = False,
    active_window: Optional[dict[str, str]] = None,
    voice_volume: str = "normal",
    local_dt: Optional[datetime] = None,
    screen_activity: str = "active",
    can_skip: bool = False,
) -> dict[str, Any]:
    """Build compact single-turn snapshot for the user message."""
    now = time.time()
    state.prune_expired_threads()

    scenes = [
        {"ago_sec": max(0, int(now - ts)), "summary": text}
        for ts, text in list(state.recent_scenes)[-MAX_PROMPT_RECENT_SCENES:]
    ]
    speeches = [
        {"ago_sec": max(0, int(now - ts)), "text": text}
        for ts, text in list(state.recent_speeches)[-MAX_PROMPT_RECENT_SPEECHES:]
    ]
    raw_messages = [
        m
        for m in state.recent_messages
        if m.get("user") and m.get("text")
    ][-MAX_PROMPT_RECENT_MESSAGES:]
    messages = [f"{m['user']}: {m['text']}" for m in raw_messages]
    pending = [
        {"user": t.user, "text": t.text, "ago_sec": max(0, int(now - t.created_at))}
        for t in state.pending_threads
    ]

    raw_known = cast.sample_known_viewers()
    known_names = {v["user"] for v in raw_known}
    suggested_newcomers = get_username_pool().sample_many(
        5,
        include_streamers=include_streamers,
        exclude=known_names,
    )

    known_viewers: list[dict[str, Any]] = []
    for v in raw_known:
        entry: dict[str, Any] = {
            "user": v["user"],
            "tier": v["tier"],
            "archetype": v["archetype"],
            "presence": v["presence"],
        }
        if v.get("personal_notes"):
            entry["personal_notes"] = v["personal_notes"]
        known_viewers.append(entry)

    effective_query = query.strip() or " ".join(
        [state.stream_context.category, state.stream_context.topic]
        + [s["summary"] for s in scenes[-2:]]
    )
    raw_memories = memory.retrieve(effective_query, top_k=3, query_embedding=query_embedding)
    memories = [
        {"summary": m["summary"]}
        for m in raw_memories
        if m.get("summary")
    ]

    dt = local_dt or datetime.now()
    uptime_min = (
        max(0, int((now - state.session_started_at) // 60))
        if (state.is_live and state.session_started_at)
        else 0
    )
    session_meta: dict[str, Any] = {
        "uptime_min": uptime_min,
        "local_time": dt.strftime("%H:%M"),
        "day_period": day_period_for_hour(dt.hour),
    }
    if state.last_speech_at is not None:
        session_meta["sec_since_last_speech"] = max(0, int(now - state.last_speech_at))

    timeline = [
        {
            "ago_min": max(0, int((now - float(ev.get("ts", now))) // 60)),
            "category": ev.get("category", ""),
            "topic": ev.get("topic", ""),
        }
        for ev in state.session_timeline
    ]

    ctx: dict[str, Any] = {
        "stream_context": state.stream_context.model_dump(),
        "live_state": {"viewers": state.viewers, "hype": state.hype},
        "session": session_meta,
        "feature_states": registry.collect_context_states(state),
    }
    if active_window:
        ctx["active_window"] = active_window
    if timeline:
        ctx["session_timeline"] = timeline
    if scenes:
        ctx["recent_scenes"] = scenes
    if speeches:
        ctx["recent_speeches"] = speeches
    if messages:
        ctx["recent_messages"] = messages
    if pending:
        ctx["pending_threads"] = pending
    if known_viewers:
        ctx["known_viewers"] = known_viewers
    if suggested_newcomers:
        ctx["suggested_newcomer_handles"] = suggested_newcomers
    if memories:
        ctx["long_term_memories"] = memories
    if state.visual_focus.strip():
        ctx["visual_focus"] = state.visual_focus.strip()
    if has_fresh_voice or fresh_speech.strip():
        ctx["streamer_just_spoke"] = fresh_speech.strip() or "[voice clip attached]"
        if voice_volume and voice_volume != "normal":
            ctx["voice_volume"] = voice_volume
    if screen_unchanged:
        ctx["screen_unchanged"] = True
    if screen_activity and screen_activity != "active":
        ctx["screen_activity"] = screen_activity
    if can_skip:
        ctx["can_skip"] = True
    if state.should_throttle_questions():
        ctx["throttle_questions"] = True
    overused = state.extract_overused_themes()
    if overused:
        ctx["overused_themes"] = overused
    return ctx
