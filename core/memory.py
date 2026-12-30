from __future__ import annotations

import json
import logging
import re
import time
from pathlib import Path
from typing import Any, Optional

import numpy as np
from pydantic import BaseModel, ConfigDict, Field

from config import atomic_write_text, user_data_path

logger = logging.getLogger(__name__)

MAX_MEMORIES = 150
_TOKEN_RE = re.compile(r"\w+", re.UNICODE)
_QUOTE_CHARS = "\"'«»“”„`"


def strip_memory_quotes(text: str) -> str:
    """Strip quote marks on memory writes to prevent quote-repetition loops."""
    clean = str(text or "")
    for ch in _QUOTE_CHARS:
        clean = clean.replace(ch, "")
    return " ".join(clean.split()).strip()


def _tokenize(text: str) -> list[str]:
    return _TOKEN_RE.findall(text.casefold())


def _is_near_duplicate(
    new_norm: str,
    new_tokens: frozenset[str],
    new_tags: frozenset[str],
    ex_norm: str,
    ex_tokens: frozenset[str],
    ex_tags: frozenset[str],
) -> bool:
    if not new_norm or not ex_norm:
        return False
    if new_norm == ex_norm:
        return True
    if not new_tokens or not ex_tokens:
        return False
    inter = len(new_tokens & ex_tokens)
    union = len(new_tokens | ex_tokens)
    jaccard = inter / float(union) if union > 0 else 0.0
    if jaccard >= 0.80:
        return True
    min_len = min(len(new_tokens), len(ex_tokens))
    containment = inter / float(min_len) if min_len > 0 else 0.0
    tags_compatible = (not new_tags or not ex_tags) or bool(new_tags & ex_tags)
    return tags_compatible and min_len >= 3 and (jaccard >= 0.65 or containment >= 0.85)


class MemoryEntry(BaseModel):
    model_config = ConfigDict(extra="ignore")

    summary: str
    tags: list[str] = Field(default_factory=list)
    keywords: list[str] = Field(default_factory=list)
    sticky_ticks: int = Field(default=0, ge=0, le=10)
    cooldown_sec: float = Field(default=180.0, ge=0.0, le=3600.0)
    last_triggered_at: float = 0.0
    sticky_until_tick: int = 0
    importance: int = Field(default=3, ge=1, le=5)
    created_at: float = Field(default_factory=time.time)
    embedding: Optional[list[float]] = None


class MemoryStore(BaseModel):
    model_config = ConfigDict(extra="ignore")

    schema_version: int = 1
    entries: list[MemoryEntry] = Field(default_factory=list)


class StreamMemory:
    """Long-term stream lore & promise store with <1ms hybrid BM25/cosine retrieval."""

    def __init__(self, path: Optional[Path] = None) -> None:
        self.path = path or user_data_path("stream_memory.json")
        self.entries: list[MemoryEntry] = []
        self._emb_matrix: Optional[np.ndarray] = None
        self._emb_indices: list[int] = []
        self._token_cache: list[tuple[frozenset[str], frozenset[str]]] = []
        self.load()

    def load(self) -> None:
        if not self.path.exists():
            self.entries = []
            self._rebuild_index()
            return
        try:
            raw = json.loads(self.path.read_text(encoding="utf-8"))
            store = MemoryStore.model_validate(raw)
            self.entries = store.entries
        except Exception as exc:
            logger.warning("Failed to load stream_memory from %s (%s); starting empty.", self.path, exc)
            self.entries = []
        self._rebuild_index()

    def save(self) -> None:
        store = MemoryStore(schema_version=1, entries=self.entries)
        atomic_write_text(self.path, store.model_dump_json(indent=2))

    def _rebuild_index(self) -> None:
        vecs: list[list[float]] = []
        idxs: list[int] = []
        token_cache: list[tuple[frozenset[str], frozenset[str]]] = []
        dim: Optional[int] = None
        for i, entry in enumerate(self.entries):
            tag_tokens: list[str] = []
            for tag in [*entry.tags, *entry.keywords]:
                clean = tag.casefold().strip()
                if clean:
                    tag_tokens.append(clean)
                    tag_tokens.extend(_tokenize(clean))
            tag_set = frozenset(tag_tokens)
            doc_set = frozenset(_tokenize(entry.summary)) | tag_set
            token_cache.append((doc_set, tag_set))
            if entry.embedding:
                if dim is None:
                    dim = len(entry.embedding)
                if len(entry.embedding) == dim and dim > 0:
                    vecs.append(entry.embedding)
                    idxs.append(i)
        self._token_cache = token_cache
        if vecs:
            mat = np.asarray(vecs, dtype=np.float32)
            norms = np.linalg.norm(mat, axis=1, keepdims=True)
            norms = np.where(norms == 0.0, 1.0, norms)
            self._emb_matrix = mat / norms
            self._emb_indices = idxs
        else:
            self._emb_matrix = None
            self._emb_indices = []

    def add_memory(
        self,
        summary: str,
        tags: Optional[list[str]] = None,
        importance: int = 3,
        embedding: Optional[list[float]] = None,
        keywords: Optional[list[str]] = None,
        sticky_ticks: int = 0,
        cooldown_sec: float = 180.0,
    ) -> MemoryEntry:
        clean_summary = strip_memory_quotes(summary)
        clean_tags = [t.casefold().strip() for t in (tags or []) if t.strip()]
        clean_keywords = [k.casefold().strip() for k in (keywords or []) if str(k).strip()]
        if not clean_keywords and clean_tags:
            clean_keywords = list(clean_tags[:4])
        imp = max(1, min(5, int(importance)))
        sticky = max(0, min(10, int(sticky_ticks)))
        cd = max(0.0, min(3600.0, float(cooldown_sec)))

        new_norm = " ".join(_tokenize(clean_summary))
        new_tokens = frozenset(_tokenize(clean_summary))
        new_tags = frozenset(clean_tags)
        now = time.time()

        for existing in self.entries:
            ex_norm = " ".join(_tokenize(existing.summary))
            ex_tokens = frozenset(_tokenize(existing.summary))
            ex_tags = frozenset(existing.tags)
            if _is_near_duplicate(new_norm, new_tokens, new_tags, ex_norm, ex_tokens, ex_tags):
                existing.importance = max(existing.importance, imp)
                merged_tags = list(dict.fromkeys([*existing.tags, *clean_tags]))
                existing.tags = merged_tags
                if clean_keywords:
                    existing.keywords = list(dict.fromkeys([*existing.keywords, *clean_keywords]))
                existing.sticky_ticks = max(existing.sticky_ticks, sticky)
                if len(clean_summary) > len(existing.summary):
                    existing.summary = clean_summary
                existing.created_at = now
                if existing.embedding is None and embedding is not None:
                    existing.embedding = embedding
                self._rebuild_index()
                return existing

        entry = MemoryEntry(
            summary=clean_summary,
            tags=clean_tags,
            keywords=clean_keywords,
            sticky_ticks=sticky,
            cooldown_sec=cd,
            importance=imp,
            created_at=now,
            embedding=embedding,
        )
        self.entries.append(entry)
        self._prune()
        self._rebuild_index()
        return entry

    def _prune(self) -> None:
        if len(self.entries) <= MAX_MEMORIES:
            return
        now = time.time()
        # Keep highest importance + recency score
        self.entries.sort(
            key=lambda e: (e.importance * 100.0) - ((now - e.created_at) / 3600.0),
            reverse=True,
        )
        self.entries = self.entries[:MAX_MEMORIES]

    def list_entries(self) -> list[dict[str, Any]]:
        return [
            {
                "index": i,
                "summary": e.summary,
                "tags": list(e.tags),
                "keywords": list(e.keywords),
                "sticky_ticks": e.sticky_ticks,
                "cooldown_sec": e.cooldown_sec,
                "importance": e.importance,
                "has_embedding": bool(e.embedding),
            }
            for i, e in enumerate(self.entries)
        ]

    def update_entry(
        self,
        index: int,
        summary: Optional[str] = None,
        tags: Optional[list[str]] = None,
        keywords: Optional[list[str]] = None,
        sticky_ticks: Optional[int] = None,
        cooldown_sec: Optional[float] = None,
        importance: Optional[int] = None,
    ) -> bool:
        if index < 0 or index >= len(self.entries):
            return False
        entry = self.entries[index]
        if summary is not None:
            clean = strip_memory_quotes(summary)
            if clean:
                entry.summary = clean
        if tags is not None:
            entry.tags = [str(t).casefold().strip() for t in tags if str(t).strip()]
        if keywords is not None:
            entry.keywords = [str(k).casefold().strip() for k in keywords if str(k).strip()]
        if sticky_ticks is not None:
            entry.sticky_ticks = max(0, min(10, int(sticky_ticks)))
        if cooldown_sec is not None:
            entry.cooldown_sec = max(0.0, min(3600.0, float(cooldown_sec)))
        if importance is not None:
            entry.importance = max(1, min(5, int(importance)))
        self._rebuild_index()
        return True

    def delete_entry(self, index: int) -> bool:
        if index < 0 or index >= len(self.entries):
            return False
        self.entries.pop(index)
        self._rebuild_index()
        return True

    def retrieve(
        self,
        query: str,
        top_k: int = 3,
        query_embedding: Optional[list[float]] = None,
        tick_index: Optional[int] = None,
        now: Optional[float] = None,
    ) -> list[dict[str, Any]]:
        if not self.entries or top_k <= 0:
            return []

        ts = time.time() if now is None else float(now)

        def _is_sticky(e: MemoryEntry) -> bool:
            return tick_index is not None and e.sticky_until_tick >= tick_index

        def _is_on_cooldown(e: MemoryEntry) -> bool:
            if tick_index is None or _is_sticky(e):
                return False
            return e.cooldown_sec > 0.0 and e.last_triggered_at > 0.0 and (ts - e.last_triggered_at) < e.cooldown_sec

        def _mark_triggered(chosen: list[tuple[float, MemoryEntry]]) -> list[dict[str, Any]]:
            out: list[dict[str, Any]] = []
            for s, e in chosen[:top_k]:
                if tick_index is not None:
                    was_sticky = _is_sticky(e)
                    e.last_triggered_at = ts
                    if e.sticky_ticks > 0 and not was_sticky:
                        e.sticky_until_tick = tick_index + e.sticky_ticks
                out.append(
                    {
                        "summary": e.summary,
                        "tags": e.tags,
                        "importance": e.importance,
                        "score": round(float(s), 4),
                    }
                )
            return out

        if query_embedding is not None and self._emb_matrix is not None:
            q = np.asarray(query_embedding, dtype=np.float32)
            q_norm = float(np.linalg.norm(q))
            if q_norm > 0.0 and q.shape[0] == self._emb_matrix.shape[1]:
                q_unit = q / q_norm
                sims = self._emb_matrix @ q_unit
                order = np.argsort(sims)[::-1]
                emb_scored: list[tuple[float, MemoryEntry]] = []
                for pos in order:
                    entry = self.entries[self._emb_indices[int(pos)]]
                    if _is_on_cooldown(entry):
                        continue
                    emb_scored.append((float(sims[int(pos)]), entry))
                    if len(emb_scored) >= top_k:
                        break
                if emb_scored:
                    return _mark_triggered(emb_scored)

        # Pure-Python BM25-lite / keyword-tag overlap + importance + recency decay
        q_lower = query.casefold()
        q_tokens = frozenset(_tokenize(query))
        scored: list[tuple[float, MemoryEntry]] = []
        for idx, entry in enumerate(self.entries):
            if _is_on_cooldown(entry):
                continue
            sticky_bonus = 6.0 if _is_sticky(entry) else 0.0
            kw_hits = sum(1 for kw in entry.keywords if kw and kw in q_lower)
            doc_tokens, tag_tokens = self._token_cache[idx]
            overlap = len(q_tokens & doc_tokens) if q_tokens else 0
            tag_bonus = 1.5 * len(q_tokens & tag_tokens) if q_tokens else 0.0
            age_hours = max(0.0, (ts - entry.created_at) / 3600.0)
            recency = 1.0 / (1.0 + 0.05 * age_hours)
            score = sticky_bonus + (kw_hits * 3.0) + (overlap * 2.0) + tag_bonus + (entry.importance * 0.4) + recency
            if sticky_bonus > 0.0 or kw_hits > 0 or overlap > 0 or not q_tokens:
                scored.append((score, entry))

        if not scored:
            scored = [
                ((e.importance * 0.5) + (1.0 / (1.0 + max(0.0, (ts - e.created_at) / 3600.0))), e)
                for e in self.entries
                if not _is_on_cooldown(e)
            ]

        scored.sort(key=lambda pair: pair[0], reverse=True)
        return _mark_triggered(scored)
