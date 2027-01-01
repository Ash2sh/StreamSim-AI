from __future__ import annotations

import re
import time
from datetime import datetime
from typing import Any, Optional

from config import PromptOverrides
from core.cast import CastManager
from core.emotes import get_emote_manager
from core.features.registry import FeatureRegistry
from core.memory import StreamMemory
from core.state import StreamState
from core.usernames import get_username_pool

_MENTION_RE = re.compile(r"@([A-Za-z0-9_]{2,32})")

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
    "- Generate 3 to 7 chat messages matching hype and stream_context.\n"
    "- SCENE SUMMARY: Write 1 concise sentence (<=20 words) describing what changed or is happening on screen, quoting any key error/dialog/score. "
    "If 'screen_unchanged' is true, omit 'scene_summary' or keep it empty—do NOT invent visual changes.\n"
    "- VOICE FIRST: When 'streamer_just_spoke' (or an audio clip) is present, 2-4 chatters MUST directly react to or answer what the streamer said. "
    "React to 'voice_volume' ('whisper'|'loud'|'shouting') naturally. 'streamer_just_spoke' and 'recent_speeches' are raw ASR—infer phonetic typos silently without mocking them.\n"
    "- TONE BALANCE: By default, the majority of chatters (wholesome, curious, mod, regular viewers) engage genuinely, attentively, and seriously with what the streamer says or asks. "
    "Keep joking, irony, and playful teasing limited to 1-2 fitting voices (troll or playful regulars) rather than drowning out normal conversation.\n"
    "- VIEWER REACTION, NOT UI NARRATION: Chatters are real viewers reacting, joking, and bantering—NEVER narrate UI state like captions "
    "(BAD: \"открыл браузер\", \"терминал видим\", \"студию видим\", \"github loaded\", \"browser is open\"). React to the meaning, drama, fail, or joke.\n"
    "- EMOTE BUDGET: 60-70% of messages MUST be natural plain text (or occasional Unicode emoji / ')') with ZERO Twitch emotes. "
    "Use an allowed Twitch emote on at most 1-2 messages per batch, and vary across the whole list—never repeat the same emote.\n"
    "- STYLE & ANTI-CLICHÉ (vary length naturally, 2-14 words, mixing grounded attentive replies with hype/banter):\n"
    "  * EN GOOD: 'Wait that actually makes a lot of sense, keep going' | 'check the left door first before pulling' | '1 hp and a dream PogChamp' | 'honestly fair take, I had the same issue'\n"
    "  * EN BAD: 'We are all vibing together!' | 'Such good energy today!' | 'What an interesting moment!'\n"
    "  * RU GOOD: 'согласен, звучит логично, расскажи подробнее' | 'погодь там слева проход был, чекни' | '1 хп затащил KEKW' | 'кстати реально полезная штука, тоже юзал'\n"
    "  * RU BAD: 'Какая крутая энергия!' | 'Полный вайб!' | 'Классика, жиза, легенда!'\n"
    "  Avoid AI-cliché filler ('классика', 'жиза', 'вайб', 'легенда', 'вжух', 'хорошая энергия', 'vibing', 'good energy', 'what are we doing today?').\n"
    "- STICKY ACTIVITY: Update 'stream_context_update' from screen/'active_window'/speech when the primary activity changes "
    "(game title, video, coding/browsing, or 'Just Chatting' ONLY when purely chatting with no main game/app). "
    "If the streamer explicitly announces switching games, topics, or just chatting in 'streamer_just_spoke', update 'stream_context_update' immediately even when 'screen_unchanged' is true or no window is focused. "
    "Never ask 'what game is this?' / 'что за игра?' once known.\n"
    "- PACING & SKIP: Respect 'throttle_questions' (use statements, not questions), avoid words in 'overused_themes', and match 'chat_mood'. "
    "If 'conversational_heartbeat' is true, naturally initiate light banter, ask a contextual question, or check in on the streamer instead of staying silent. "
    "If 'desktop_audio' is present ('spike'|'loud_action'|'music'|'quiet'), react to the sound/music energy naturally. "
    "When 'can_skip' is true and nothing warrants a reaction, reply {\"skip\":true}.\n"
    "- THREADS & INTERACTIONS: In calmer moments (hype < 50), 1 chatter may ask a genuine question or share a brief life snippet "
    "(put the boolean \"opens_thread\":true on that message object). When the streamer answers a pending_thread or viewer, emit an 'interaction_updates' entry.\n"
    "- BOND & SINCERITY: 'known_viewers.bond' shows closeness: 'stranger'/'acquaintance' stay casual; 'regular'/'companion' can banter, mildly disagree, playfully tease, or callback past jokes. "
    "If 'sincerity_mode' is true, drop all teasing/roasting and respond warmly and empathetically."
)

DEFAULT_USERNAME_RULES = (
    "- USERNAMES: Mix regulars from 'known_viewers' (exact handles) with 2-3 newcomers from 'suggested_newcomer_handles' "
    "(or similar varied lowercase handles) per batch. Never invent cliché handles like 'PixelGamer42' or 'CyberNinja99'.\n"
    "- NEWCOMER VARIETY: Newcomers should react directly to what is happening on screen or what the streamer just said—"
    "NEVER spam generic greeting templates like 'привет всем, а что за игра?', 'hey everyone, what game is this?', or 'just tuned in'."
)

DEFAULT_CONVERSATION_RULES = (
    "- COMMUNITY BANTER: When natural, let 1-2 messages reply to or @mention someone in 'recent_messages' "
    "(agreeing, roasting a backseater, or welcoming a returning regular)."
)

MAX_PROMPT_RECENT_SCENES = 4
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
    "- MEMORY SCOPING:\n"
    "  * 'newcomer' / 'suggested_newcomer_handles': live screen/speech/chat only; NEVER reference 'personal_notes' or 'long_term_memories'.\n"
    "  * 'familiar' (from 'known_viewers'): may use their own 'personal_notes', NEVER 'long_term_memories'.\n"
    "  * 'regular' / 'mod' (from 'known_viewers'): may use their own 'personal_notes' and 'long_term_memories', reflecting 'presence' naturally.\n"
    "- SAVE MEMORABLE MOMENTS: Set 'memorable_moment.should_save = true' whenever a genuinely notable moment happens "
    "(funny fail, inside joke, streamer promise, clutch/boss win, notable viewer story, or major topic/game milestone) not already in 'long_term_memories'. Do not spam on routine ticks."
)


def resolve_language_name(code_or_name: str) -> str:
    clean = (code_or_name or "en").strip()
    if not clean:
        return "English"
    return _LANGUAGE_NAMES.get(clean.lower(), clean)


def load_available_emotes() -> list[str]:
    return get_emote_manager().get_emote_names()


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
    raw_emotes = emotes if emotes is not None else load_available_emotes()
    emote_list = ", ".join(raw_emotes[:24])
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
        f"- Write chat messages naturally in {lang_name}. When using a Twitch emote (sparingly), prefer 'available_emotes' from the user context (or: "
        f"[{emote_list}]).\n"
        f"{camera_rule}"
        f"{core_block}\n"
        f"{username_block}\n"
        f"{convo_block}\n"
        f"{memory_block}\n\n"
        "REGISTERED FEATURE RULES:\n"
        f"{feature_block}\n"
        f"{custom_block}\n"
        "OUTPUT FORMAT: Respond with STRICT valid JSON on a SINGLE compact line (no markdown fences, no extra whitespace; escape any literal backslashes as \\\\).\n"
        '{"scene_summary":"1 concise sentence (<=20 words) on what changed","hype_delta":0,"messages":[{"user":"handle","text":"chat text only"},{"user":"handle2","text":"question?","opens_thread":true}]}\n'
        "Optional top-level keys (omit unless triggered):\n"
        '- "stream_context_update":{"should_update":true,"category":"...","topic":"...","vibe":"chill|chaotic|tryhard|funny"}\n'
        '- "memorable_moment":{"should_save":true,"summary":"...","tags":["..."],"importance":4}\n'
        '- "interaction_updates":[{"user":"handle","viewer_note":"...","loyalty_boost":3}]\n'
        '- "events":[...]\n'
        '- Or when \'can_skip\' is true and nothing warrants a reaction: {"skip":true}\n'
        'In "messages", "text" MUST contain ONLY the viewer\'s chat message—never put JSON keys or metadata (like opens_thread) inside "text".'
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
    conversational_heartbeat: bool = False,
    desktop_audio: str = "normal",
    sincerity_mode: bool = False,
    mentioned_users: Optional[list[str]] = None,
    tick_index: Optional[int] = None,
    privacy_paused: bool = False,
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

    if mentioned_users is None:
        mentioned_users = _MENTION_RE.findall(" ".join(messages[-6:] + [fresh_speech]))
    raw_known = cast.sample_known_viewers(mentioned_users=mentioned_users)
    known_names = {v["user"] for v in raw_known}
    suggested_newcomers = get_username_pool().sample_many(
        6,
        include_streamers=include_streamers,
        exclude=known_names,
    )

    known_viewers: list[dict[str, Any]] = []
    for v in raw_known:
        entry: dict[str, Any] = {
            "user": v["user"],
            "tier": v["tier"],
            "bond": v.get("bond", "acquaintance"),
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
    raw_memories = memory.retrieve(
        effective_query,
        top_k=3,
        query_embedding=query_embedding,
        tick_index=tick_index,
        now=now,
    )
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
        "chat_mood": state.mood.to_context_dict(),
        "session": session_meta,
        "feature_states": registry.collect_context_states(state),
    }
    if active_window:
        clean_win = {k: v for k, v in active_window.items() if k != "raw_title"}
        if clean_win:
            ctx["active_window"] = clean_win
    if privacy_paused:
        ctx["privacy_paused"] = True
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
    earlier_summary = state.summarizer.get_summaries(3)
    if earlier_summary:
        ctx["earlier_summary"] = earlier_summary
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
    if conversational_heartbeat:
        ctx["conversational_heartbeat"] = True
    if desktop_audio and desktop_audio != "normal":
        ctx["desktop_audio"] = desktop_audio
    if sincerity_mode:
        ctx["sincerity_mode"] = True
    rotated_emotes = get_emote_manager().select_for_prompt(
        mood_label=state.mood.mood_label(),
        recent_messages=state.recent_messages,
        count=14,
    )
    if rotated_emotes:
        ctx["available_emotes"] = rotated_emotes
    if state.should_throttle_questions():
        ctx["throttle_questions"] = True
    overused = state.extract_overused_themes()
    if overused:
        ctx["overused_themes"] = overused
    return ctx
