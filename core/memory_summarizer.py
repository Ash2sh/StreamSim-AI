from __future__ import annotations

from collections import Counter, deque
import re
from typing import Any

_SPACE_RE = re.compile(r"\s+")
_QUOTE_CHARS = "\"'«»“”„`"
_WORD_RE = re.compile(r"[A-Za-zА-Яа-яЁё0-9_]{4,}")


def _clean_text(text: str) -> str:
    stripped = str(text or "")
    for ch in _QUOTE_CHARS:
        stripped = stripped.replace(ch, "")
    return _SPACE_RE.sub(" ", stripped).strip()


class SpacedSummarizer:
    """Compresses aged-out messages/scenes once they leave the active short-term window."""

    def __init__(
        self,
        batch_messages: int = 8,
        batch_scenes: int = 3,
        max_summaries: int = 6,
    ) -> None:
        self.batch_messages = max(2, int(batch_messages))
        self.batch_scenes = max(1, int(batch_scenes))
        self.max_summaries = max(1, int(max_summaries))
        self._pending_messages: list[dict[str, Any]] = []
        self._pending_scenes: list[str] = []
        self._summaries: deque[str] = deque(maxlen=self.max_summaries)

    def reset(self) -> None:
        self._pending_messages.clear()
        self._pending_scenes.clear()
        self._summaries.clear()

    def on_evicted_message(self, msg: dict[str, Any]) -> None:
        user = _clean_text(str(msg.get("user", "")))
        text = _clean_text(str(msg.get("text", "")))
        if not text:
            return
        self._pending_messages.append({"user": user, "text": text})
        if len(self._pending_messages) >= self.batch_messages:
            self._flush()

    def on_evicted_scene(self, scene: str) -> None:
        clean = _clean_text(scene)
        if not clean:
            return
        self._pending_scenes.append(clean)
        if len(self._pending_scenes) >= self.batch_scenes:
            self._flush()

    def _flush(self) -> None:
        if not self._pending_messages and not self._pending_scenes:
            return
        parts: list[str] = []
        if self._pending_scenes:
            parts.append(self._pending_scenes[-1][:75])
        if self._pending_messages:
            words: Counter[str] = Counter()
            snippets: list[str] = []
            for m in self._pending_messages:
                t = m["text"]
                for w in _WORD_RE.findall(t.casefold()):
                    words[w] += 1
                if len(snippets) < 2 and len(t.split()) >= 2:
                    snippets.append(f"{m['user']}: {t[:36]}" if m["user"] else t[:36])
            top_topics = [w for w, _ in words.most_common(3)]
            if top_topics:
                parts.append("topics " + "/".join(top_topics))
            elif snippets:
                parts.append("; ".join(snippets))

        summary = _clean_text(" | ".join(p for p in parts if p))[:140]
        self._pending_messages.clear()
        self._pending_scenes.clear()
        if summary and (not self._summaries or self._summaries[-1] != summary):
            self._summaries.append(summary)

    def get_summaries(self, limit: int = 4) -> list[str]:
        if limit <= 0:
            return []
        return list(self._summaries)[-limit:]
