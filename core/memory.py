from __future__ import annotations

import json
import logging
import math
import os
import re
import time
from pathlib import Path
from typing import Any, Optional

import numpy as np
from pydantic import BaseModel, ConfigDict, Field

from config import user_data_path

logger = logging.getLogger(__name__)

MAX_MEMORIES = 150
_TOKEN_RE = re.compile(r"\w+", re.UNICODE)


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
        self.path.parent.mkdir(parents=True, exist_ok=True)
        store = MemoryStore(schema_version=1, entries=self.entries)
        tmp_path = self.path.with_suffix(".json.tmp")
        tmp_path.write_text(store.model_dump_json(indent=2), encoding="utf-8")
        os.replace(tmp_path, self.path)

    def _rebuild_index(self) -> None:
        vecs: list[list[float]] = []
        idxs: list[int] = []
        token_cache: list[tuple[frozenset[str], frozenset[str]]] = []
        dim: Optional[int] = None
        for i, entry in enumerate(self.entries):
            tag_tokens: list[str] = []
            for tag in entry.tags:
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
    ) -> MemoryEntry:
        clean_summary = summary.strip()
        clean_tags = [t.casefold().strip() for t in (tags or []) if t.strip()]
        imp = max(1, min(5, int(importance)))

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

    def retrieve(
        self,
        query: str,
        top_k: int = 3,
        query_embedding: Optional[list[float]] = None,
    ) -> list[dict[str, Any]]:
        if not self.entries or top_k <= 0:
            return []

        if query_embedding is not None and self._emb_matrix is not None:
            q = np.asarray(query_embedding, dtype=np.float32)
            q_norm = float(np.linalg.norm(q))
            if q_norm > 0.0 and q.shape[0] == self._emb_matrix.shape[1]:
                q_unit = q / q_norm
                sims = self._emb_matrix @ q_unit
                order = np.argsort(sims)[::-1][:top_k]
                results: list[dict[str, Any]] = []
                for pos in order:
                    entry = self.entries[self._emb_indices[int(pos)]]
                    results.append(
                        {
                            "summary": entry.summary,
                            "tags": entry.tags,
                            "importance": entry.importance,
                            "score": round(float(sims[int(pos)]), 4),
                        }
                    )
                return results

        # Pure-Python BM25-lite / keyword-tag overlap + importance + recency decay
        q_tokens = frozenset(_tokenize(query))
        now = time.time()
        scored: list[tuple[float, MemoryEntry]] = []
        for idx, entry in enumerate(self.entries):
            doc_tokens, tag_tokens = self._token_cache[idx]
            overlap = len(q_tokens & doc_tokens) if q_tokens else 0
            tag_bonus = 1.5 * len(q_tokens & tag_tokens) if q_tokens else 0.0
            age_hours = max(0.0, (now - entry.created_at) / 3600.0)
            recency = 1.0 / (1.0 + 0.05 * age_hours)
            score = (overlap * 2.0) + tag_bonus + (entry.importance * 0.4) + recency
            if overlap > 0 or not q_tokens:
                scored.append((score, entry))

        if not scored:
            scored = [
                ((e.importance * 0.5) + (1.0 / (1.0 + max(0.0, (now - e.created_at) / 3600.0))), e)
                for e in self.entries
            ]

        scored.sort(key=lambda pair: pair[0], reverse=True)
        return [
            {
                "summary": e.summary,
                "tags": e.tags,
                "importance": e.importance,
                "score": round(s, 4),
            }
            for s, e in scored[:top_k]
        ]
