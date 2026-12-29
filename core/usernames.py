from __future__ import annotations

import csv
import logging
import random
from functools import lru_cache
from pathlib import Path
from typing import Iterable, Optional

from config import resource_path

logger = logging.getLogger(__name__)

_FALLBACK_HANDLES = (
    "kurogane_tv",
    "mira_chills",
    "sora_gg",
    "tako_lurk",
    "vexed_bunny",
    "renji_plays",
    "nyx_latte",
    "kaito_vibes",
)


class UsernamePool:
    """Offline Twitch-style username pool loaded once from data/usernames.csv."""

    def __init__(self, csv_path: Optional[Path] = None) -> None:
        path = csv_path or resource_path("data/usernames.csv")
        streamers: list[str] = []
        non_streamers: list[str] = []
        streamer_set: set[str] = set()

        if path.exists():
            try:
                with path.open("r", encoding="utf-8", newline="") as fh:
                    reader = csv.reader(fh)
                    header = next(reader, None)
                    if header is not None:
                        for row in reader:
                            if len(row) < 2:
                                continue
                            name = row[0].strip()
                            if not name:
                                continue
                            is_str = row[1].strip().lower() == "true"
                            if is_str:
                                streamers.append(name)
                                streamer_set.add(name.casefold())
                            else:
                                non_streamers.append(name)
            except Exception as exc:
                logger.warning("Failed loading usernames from %s: %s", path, exc)

        if not non_streamers and not streamers:
            non_streamers = list(_FALLBACK_HANDLES)

        self.streamer_handles: tuple[str, ...] = tuple(streamers)
        self.non_streamer_handles: tuple[str, ...] = tuple(non_streamers)
        self.all_handles: tuple[str, ...] = self.streamer_handles + self.non_streamer_handles
        self._streamer_set: frozenset[str] = frozenset(streamer_set)

    def is_streamer(self, username: str) -> bool:
        return username.strip().casefold() in self._streamer_set

    def _pool(self, include_streamers: bool) -> tuple[str, ...]:
        if include_streamers:
            return self.all_handles
        return self.non_streamer_handles or self.all_handles

    def sample_one(
        self,
        include_streamers: bool = True,
        exclude: Optional[Iterable[str]] = None,
    ) -> str:
        pool = self._pool(include_streamers)
        excluded = {e.casefold() for e in exclude} if exclude else set()
        for _ in range(12):
            pick = random.choice(pool)
            if pick.casefold() not in excluded:
                return pick
        return random.choice(pool)

    def sample_many(
        self,
        count: int,
        include_streamers: bool = True,
        exclude: Optional[Iterable[str]] = None,
    ) -> list[str]:
        pool = self._pool(include_streamers)
        excluded = {e.casefold() for e in exclude} if exclude else set()
        picked: list[str] = []
        seen = set(excluded)
        attempts = 0
        max_attempts = max(20, count * 8)
        while len(picked) < count and attempts < max_attempts:
            attempts += 1
            cand = random.choice(pool)
            low = cand.casefold()
            if low not in seen:
                seen.add(low)
                picked.append(cand)
        return picked


@lru_cache(maxsize=1)
def get_username_pool() -> UsernamePool:
    return UsernamePool()
