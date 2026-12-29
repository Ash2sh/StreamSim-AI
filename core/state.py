from __future__ import annotations

import time
from collections import deque
from dataclasses import dataclass, field
from typing import Any, Optional

from ai.schemas import StreamContext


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


class StreamState:
    """Live in-memory state for the active stream session."""

    def __init__(self) -> None:
        self.is_live: bool = False
        self.demo_mode: bool = False
        self.mic_muted: bool = False
        self.viewers: int = 128
        self.hype: int = 20
        self.donations_total: float = 0.0
        self.last_donation_at: float = 0.0

        self.stream_context: StreamContext = StreamContext()
        self.recent_scenes: deque[tuple[float, str]] = deque(maxlen=5)
        self.recent_speeches: deque[tuple[float, str]] = deque(maxlen=4)
        self.recent_messages: deque[dict[str, Any]] = deque(maxlen=12)
        self.pending_threads: deque[PendingThread] = deque(maxlen=5)

        self.active_challenge: Optional[ActiveChallenge] = None

    def add_scene(self, summary: str) -> None:
        if summary:
            self.recent_scenes.append((time.time(), summary))

    def add_speech(self, transcript: str) -> None:
        if transcript:
            self.recent_speeches.append((time.time(), transcript))

    def add_message(self, msg: dict[str, Any]) -> None:
        self.recent_messages.append(msg)

    def add_pending_thread(self, user: str, text: str) -> None:
        self.prune_expired_threads()
        self.pending_threads.append(PendingThread(user=user, text=text))

    def resolve_thread(self, user: str) -> None:
        remaining = [t for t in self.pending_threads if t.user.lower() != user.lower()]
        self.pending_threads.clear()
        self.pending_threads.extend(remaining)

    def prune_expired_threads(self, ttl_sec: float = 90.0) -> None:
        now = time.time()
        valid = [t for t in self.pending_threads if (now - t.created_at) <= ttl_sec]
        if len(valid) != len(self.pending_threads):
            self.pending_threads.clear()
            self.pending_threads.extend(valid)

    def adjust_hype(self, delta: int, sensitivity: float = 1.0) -> int:
        scaled = int(round(delta * sensitivity))
        self.hype = max(0, min(100, self.hype + scaled))
        return self.hype

    def reset_context(self) -> None:
        self.stream_context = StreamContext()
        self.recent_scenes.clear()
        self.recent_speeches.clear()
        self.recent_messages.clear()
        self.pending_threads.clear()
        self.active_challenge = None
        self.hype = 20

    def to_ws_payload(self) -> dict[str, Any]:
        return {
            "viewers": self.viewers,
            "hype": self.hype,
            "donations_total": round(self.donations_total, 2),
            "is_live": self.is_live,
            "mic_muted": self.mic_muted,
            "demo_mode": self.demo_mode,
            "stream_context": self.stream_context.model_dump(),
        }
