from __future__ import annotations

import re
import time
from collections import deque
from difflib import SequenceMatcher
from typing import Any, Optional

from core.event_bus import EventBus

_TOKEN_RE = re.compile(r"\w+", re.UNICODE)


def _norm_tokens(text: str) -> list[str]:
    return _TOKEN_RE.findall((text or "").casefold())


class TTSEchoGuard:
    """Content-aware self-echo guard comparing mic transcripts against recent TTS lines (never mutes mic)."""

    def __init__(self, ttl_sec: float = 25.0, bus: Optional[EventBus] = None) -> None:
        self.ttl_sec = max(1.0, float(ttl_sec))
        self._recent: deque[tuple[float, str, list[str]]] = deque(maxlen=12)
        if bus is not None:
            bus.subscribe("tts.spoken", self._on_tts_spoken)

    async def _on_tts_spoken(self, payload: dict[str, Any]) -> None:
        text = str(payload.get("text", "")).strip()
        ts = payload.get("ts")
        self.record_tts(text, ts=float(ts) if isinstance(ts, (int, float)) else None)

    def record_tts(self, text: str, ts: Optional[float] = None) -> None:
        clean = (text or "").strip()
        toks = _norm_tokens(clean)
        if not toks:
            return
        now = time.monotonic() if ts is None else float(ts)
        self._recent.append((now, " ".join(toks), toks))

    def _prune(self, now: float) -> None:
        while self._recent and (now - self._recent[0][0]) > self.ttl_sec:
            self._recent.popleft()

    def is_self_echo(self, transcript: str, now: Optional[float] = None) -> bool:
        toks = _norm_tokens(transcript)
        if len(toks) < 2:
            return False
        cur = time.monotonic() if now is None else float(now)
        self._prune(cur)
        if not self._recent:
            return False

        cand_norm = " ".join(toks)
        cand_set = frozenset(toks)
        for _ts, tts_norm, tts_toks in self._recent:
            if not tts_toks:
                continue
            if cand_norm in tts_norm or tts_norm in cand_norm:
                return True
            tts_set = frozenset(tts_toks)
            overlap = len(cand_set & tts_set)
            min_len = min(len(cand_set), len(tts_set))
            if min_len >= 2 and (overlap / float(min_len)) >= 0.72:
                return True
            if SequenceMatcher(None, cand_norm, tts_norm).ratio() >= 0.75:
                return True
        return False
