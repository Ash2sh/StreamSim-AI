from __future__ import annotations

import re
import time
from collections import Counter, deque
from dataclasses import dataclass, field
from typing import Any, Optional

from ai.schemas import StreamContext
from core.memory_summarizer import SpacedSummarizer
from core.mood import MoodTracker

_DEDUP_TOKEN_RE = re.compile(r"\w+", re.UNICODE)
_THEME_STOPWORDS = frozenset(
    {
        "that", "this", "with", "from", "have", "what", "just", "like", "your", "they", "them",
        "good", "nice", "bro", "chat", "lol", "lmao",
        "чел", "это", "как", "что", "там", "тут", "вот", "просто", "вообще", "давай", "норм",
    }
)

BASELINE_HYPE = 20
DEFAULT_STARTING_VIEWERS = 128
DEFAULT_THREAD_TTL_SEC = 90.0
DUPLICATE_JACCARD_THRESHOLD = 0.85
MAX_CONSECUTIVE_SKIPS = 2
MAX_SCENE_SUMMARY_CHARS = 200
SCENE_DEDUP_JACCARD_THRESHOLD = 0.60
SCENE_DEDUP_OVERLAP_THRESHOLD = 0.75
_UNCHANGED_SCENE_MARKERS = frozenset(
    {
        "unchanged",
        "no change",
        "no changes",
        "nothing changed",
        "same",
        "same screen",
        "static",
        "без изменений",
        "ничего не изменилось",
        "экран не изменился",
        "то же самое",
    }
)


def _norm_tokens(text: str) -> list[str]:
    return _DEDUP_TOKEN_RE.findall(text.casefold())


def _compact_scene_summary(summary: str) -> str:
    clean = " ".join(summary.split())
    if len(clean) <= MAX_SCENE_SUMMARY_CHARS:
        return clean
    first_break = -1
    for sep in (". ", "! ", "? "):
        idx = clean.find(sep, 30, MAX_SCENE_SUMMARY_CHARS)
        if idx != -1:
            first_break = idx + 1
            break
    if first_break != -1:
        return clean[:first_break].strip()
    cut = clean[: MAX_SCENE_SUMMARY_CHARS - 3].rsplit(" ", 1)[0].rstrip(",;:")
    return (cut or clean[: MAX_SCENE_SUMMARY_CHARS - 3]) + "..."


def _is_similar_scene(prev_text: str, new_text: str) -> bool:
    if prev_text.casefold() == new_text.casefold():
        return True
    prev_toks = frozenset(_norm_tokens(prev_text))
    new_toks = frozenset(_norm_tokens(new_text))
    if not prev_toks or not new_toks:
        return False
    inter = len(prev_toks & new_toks)
    union = len(prev_toks | new_toks)
    if union > 0 and (inter / union) >= SCENE_DEDUP_JACCARD_THRESHOLD:
        return True
    min_len = min(len(prev_toks), len(new_toks))
    return min_len >= 3 and (inter / min_len) >= SCENE_DEDUP_OVERLAP_THRESHOLD


@dataclass
class PendingThread:
    user: str
    text: str
    created_at: float = field(default_factory=time.time)


@dataclass
class ActiveChallenge:
    title: str
    description: str
    duration_sec: int
    reward_usd: float
    started_at: float = field(default_factory=time.time)

    @property
    def remaining_sec(self) -> int:
        elapsed = int(time.time() - self.started_at)
        return max(0, self.duration_sec - elapsed)


@dataclass
class ActivePoll:
    poll_id: str
    question: str
    options: list[str]
    votes: list[int]
    started_at: float = field(default_factory=time.time)
    duration_sec: float = 45.0
    ended: bool = False
    winner_index: Optional[int] = None
    resolved_at: float = 0.0

    def to_dict(self, now: Optional[float] = None) -> dict[str, Any]:
        ts = time.time() if now is None else now
        total = sum(self.votes)
        if total > 0:
            pcts = [int(round((v / total) * 100)) for v in self.votes]
        else:
            pcts = [0 for _ in self.votes]
        rem = 0 if self.ended else max(0, int(round(self.duration_sec - (ts - self.started_at))))
        return {
            "poll_id": self.poll_id,
            "question": self.question,
            "options": list(self.options),
            "votes": list(self.votes),
            "percentages": pcts,
            "total_votes": total,
            "remaining_sec": rem,
            "ended": self.ended,
            "winner_index": self.winner_index,
        }


class StreamState:
    """Live in-memory state for the active stream session."""

    def __init__(self) -> None:
        self.is_live: bool = False
        self.demo_mode: bool = False
        self.mic_muted: bool = False
        self.viewers: int = 0
        self.peak_viewers: int = 0
        self.session_started_at: Optional[float] = None
        self.hype: int = BASELINE_HYPE
        self.donations_total: float = 0.0
        self.last_donation_at: float = 0.0
        self.last_donation_user: str = ""
        self.last_challenge_ended_at: float = 0.0
        self.last_poll_ended_at: float = 0.0

        self.stream_context: StreamContext = StreamContext()
        self.mood: MoodTracker = MoodTracker()
        self.chat_paused: bool = False
        self.chat_paused_until: float = 0.0
        self.last_speech_at: Optional[float] = None
        self.active_window: Optional[dict[str, str]] = None
        self.consecutive_skips: int = 0
        self.recent_scenes: deque[tuple[float, str]] = deque(maxlen=10)
        self.recent_speeches: deque[tuple[float, str]] = deque(maxlen=12)
        self.recent_messages: deque[dict[str, Any]] = deque(maxlen=24)
        self.pending_threads: deque[PendingThread] = deque(maxlen=5)
        self.session_timeline: deque[dict[str, Any]] = deque(maxlen=12)
        self.summarizer: SpacedSummarizer = SpacedSummarizer()

        self.active_challenge: Optional[ActiveChallenge] = None
        self.active_poll: Optional[ActivePoll] = None

    def add_scene(self, summary: str) -> None:
        clean = " ".join((summary or "").split())
        if not clean:
            return
        if clean.rstrip(".!").casefold() in _UNCHANGED_SCENE_MARKERS:
            if self.recent_scenes:
                self.recent_scenes[-1] = (time.time(), self.recent_scenes[-1][1])
            return
        compact = _compact_scene_summary(clean)
        now = time.time()
        if self.recent_scenes and _is_similar_scene(self.recent_scenes[-1][1], compact):
            self.recent_scenes[-1] = (now, compact)
            return
        if self.recent_scenes.maxlen and len(self.recent_scenes) >= self.recent_scenes.maxlen:
            _, evicted_scene = self.recent_scenes.popleft()
            self.summarizer.on_evicted_scene(evicted_scene)
        self.recent_scenes.append((now, compact))

    def add_speech(self, transcript: str) -> None:
        if transcript:
            now = time.time()
            self.last_speech_at = now
            self.recent_speeches.append((now, transcript))

    def record_timeline_event(self, category: str, topic: str = "") -> None:
        cat = (category or "").strip()
        top = (topic or "").strip()
        if not cat and not top:
            return
        if self.session_timeline:
            last = self.session_timeline[-1]
            if last.get("category") == cat and last.get("topic") == top:
                return
        self.session_timeline.append(
            {
                "ts": time.time(),
                "category": cat,
                "topic": top,
            }
        )

    def add_message(self, msg: dict[str, Any]) -> None:
        if self.recent_messages.maxlen and len(self.recent_messages) >= self.recent_messages.maxlen:
            evicted = self.recent_messages.popleft()
            self.summarizer.on_evicted_message(evicted)
        self.recent_messages.append(msg)

    def is_duplicate_message(self, user: str, text: str) -> bool:
        """Detect exact same-user repeats and near-duplicate multi-word lines in recent chat."""
        clean = text.strip()
        if not clean:
            return True
        norm_text = clean.casefold()
        user_low = user.strip().casefold()
        toks = _norm_tokens(clean)
        tok_set = frozenset(toks)

        for prev in self.recent_messages:
            prev_text = str(prev.get("text", "")).strip()
            prev_user = str(prev.get("user", "")).strip().casefold()
            if prev_text.casefold() == norm_text and (prev_user == user_low or len(toks) >= 3):
                return True
            if len(toks) >= 4:
                prev_toks = frozenset(_norm_tokens(prev_text))
                if len(prev_toks) >= 4:
                    union_len = len(tok_set | prev_toks)
                    if union_len > 0 and (len(tok_set & prev_toks) / union_len) >= DUPLICATE_JACCARD_THRESHOLD:
                        return True
        return False

    def add_pending_thread(self, user: str, text: str) -> None:
        self.prune_expired_threads()
        self.pending_threads.append(PendingThread(user=user, text=text))

    def resolve_thread(self, user: str) -> None:
        remaining = [t for t in self.pending_threads if t.user.lower() != user.lower()]
        self.pending_threads.clear()
        self.pending_threads.extend(remaining)

    def prune_expired_threads(self, ttl_sec: float = DEFAULT_THREAD_TTL_SEC) -> None:
        now = time.time()
        valid = [t for t in self.pending_threads if (now - t.created_at) <= ttl_sec]
        if len(valid) != len(self.pending_threads):
            self.pending_threads.clear()
            self.pending_threads.extend(valid)

    def adjust_hype(self, delta: int, sensitivity: float = 1.0) -> int:
        scaled = int(round(delta * sensitivity))
        self.hype = max(0, min(100, self.hype + scaled))
        return self.hype

    def should_throttle_questions(self) -> bool:
        if len(self.pending_threads) >= 2:
            return True
        recent = list(self.recent_messages)[-10:]
        q_count = sum(1 for m in recent if "?" in str(m.get("text", "")))
        return q_count >= 2

    def extract_overused_themes(self, min_count: int = 3, limit: int = 4) -> list[str]:
        recent = list(self.recent_messages)[-14:]
        if len(recent) < min_count:
            return []
        counts: Counter[str] = Counter()
        for m in recent:
            words = {
                w.casefold()
                for w in _DEDUP_TOKEN_RE.findall(str(m.get("text", "")))
                if len(w) >= 4 and w.casefold() not in _THEME_STOPWORDS
            }
            for w in words:
                counts[w] += 1
        return [w for w, c in counts.most_common(limit) if c >= min_count]

    def set_chat_paused(self, paused: bool, ttl_sec: float = 90.0) -> None:
        self.chat_paused = bool(paused)
        self.chat_paused_until = (time.monotonic() + max(0.01, float(ttl_sec))) if self.chat_paused else 0.0

    def is_chat_paused(self) -> bool:
        if not self.chat_paused:
            return False
        if self.chat_paused_until > 0.0 and time.monotonic() >= self.chat_paused_until:
            self.chat_paused = False
            self.chat_paused_until = 0.0
            return False
        return True

    def reset_context(self) -> None:
        self.stream_context = StreamContext()
        self.mood.reset()
        self.chat_paused = False
        self.chat_paused_until = 0.0
        self.last_speech_at = None
        self.active_window = None
        self.consecutive_skips = 0
        self.recent_scenes.clear()
        self.recent_speeches.clear()
        self.recent_messages.clear()
        self.pending_threads.clear()
        self.session_timeline.clear()
        self.summarizer.reset()
        self.active_challenge = None
        self.active_poll = None
        self.last_donation_user = ""
        self.last_challenge_ended_at = 0.0
        self.last_poll_ended_at = 0.0
        self.hype = BASELINE_HYPE

    def to_ws_payload(self) -> dict[str, Any]:
        elapsed = int(time.time() - self.session_started_at) if (self.is_live and self.session_started_at) else 0
        return {
            "viewers": self.viewers,
            "peak_viewers": self.peak_viewers,
            "session_elapsed_sec": elapsed,
            "hype": self.hype,
            "donations_total": round(self.donations_total, 2),
            "is_live": self.is_live,
            "mic_muted": self.mic_muted,
            "demo_mode": self.demo_mode,
            "chat_paused": self.is_chat_paused(),
            "mood": self.mood.to_context_dict(),
            "stream_context": self.stream_context.model_dump(),
            "active_challenge": (
                {
                    "title": self.active_challenge.title,
                    "description": self.active_challenge.description,
                    "remaining_sec": self.active_challenge.remaining_sec,
                    "reward_usd": self.active_challenge.reward_usd,
                }
                if self.active_challenge
                else None
            ),
        }
