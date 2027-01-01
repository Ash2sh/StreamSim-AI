from __future__ import annotations

import asyncio
import json
import logging
import time
from collections import deque
from pathlib import Path
from typing import Any, Optional

from pydantic import BaseModel, ConfigDict, Field

from config import atomic_write_text, user_data_path
from core.event_bus import EventBus
from core.pacing import HYPE_TRAIN_THRESHOLD

logger = logging.getLogger(__name__)

CHANNEL_RANKS: list[dict[str, Any]] = [
    {"name": "New Streamer", "min_xp": 0, "viewer_ceiling": 250, "growth_bonus": 0, "perk": "Starter Channel"},
    {"name": "Affiliate", "min_xp": 500, "viewer_ceiling": 600, "growth_bonus": 1, "perk": "Subscriber Badges & +1 Viewer Drift"},
    {"name": "Partner", "min_xp": 2000, "viewer_ceiling": 1500, "growth_bonus": 2, "perk": "Verified Check & +2 Viewer Drift"},
    {"name": "Star Creator", "min_xp": 5000, "viewer_ceiling": 5000, "growth_bonus": 4, "perk": "Front-Page Discovery & +4 Viewer Drift"},
]
DEFAULT_VIEWER_CEILING = int(CHANNEL_RANKS[0]["viewer_ceiling"])

ACHIEVEMENTS: list[dict[str, str]] = [
    {"id": "first_stream", "title": "Going Live", "desc": "Start your first stream session"},
    {"id": "first_donation", "title": "Tip Jar Open", "desc": "Receive your first viewer donation"},
    {"id": "mega_whale", "title": "Mega Whale", "desc": "Receive a $50+ donation"},
    {"id": "hype_conductor", "title": "Hype Train Conductor", "desc": "Reach 80%+ Hype Train"},
    {"id": "challenge_winner", "title": "Clutch Performer", "desc": "Complete a viewer challenge"},
    {"id": "challenge_streak", "title": "Unstoppable", "desc": "Win 3 challenges in a row"},
    {"id": "community_builder", "title": "Community Builder", "desc": "Promote a viewer to Regular"},
    {"id": "affiliate_rank", "title": "Twitch Affiliate", "desc": "Reach Affiliate rank (500 XP)"},
]


def xp_for_level(level: int) -> int:
    return 100 * level


class ProgressionStore(BaseModel):
    model_config = ConfigDict(extra="ignore")

    schema_version: int = 1
    xp: int = 0
    level: int = 1
    total_streams: int = 0
    total_donations_usd: float = 0.0
    total_challenges_won: int = 0
    total_challenges_failed: int = 0
    challenge_streak: int = 0
    best_challenge_streak: int = 0
    peak_viewers_all_time: int = 0
    unlocked_achievements: list[str] = Field(default_factory=list)


class ProgressionManager:
    """Offline persistent XP, Channel Rank, Achievements, Session Goals & Recap tracker."""

    def __init__(self, path: Optional[Path] = None, bus: Optional[EventBus] = None) -> None:
        self.path = path or user_data_path("progression.json")
        self.bus = bus
        self.store = ProgressionStore()
        self.activity_feed: deque[dict[str, Any]] = deque(maxlen=30)
        self.session_goals: list[dict[str, Any]] = []
        self.last_recap: Optional[dict[str, Any]] = None

        self._session_xp: int = 0
        self._session_peak_viewers: int = 0
        self._session_donations: float = 0.0
        self._session_donors: dict[str, float] = {}
        self._session_wins: int = 0
        self._session_fails: int = 0
        self._session_new_regulars: int = 0
        self._session_achievements: list[str] = []
        self._hype_train_awarded: bool = False

        self.load()
        self._init_session_goals()
        if bus is not None:
            bus.subscribe("donation.accepted", self._on_donation)
            bus.subscribe("challenge.updated", self._on_challenge)

    def load(self) -> None:
        if not self.path.exists():
            self.store = ProgressionStore()
            return
        try:
            raw = json.loads(self.path.read_text(encoding="utf-8"))
            self.store = ProgressionStore.model_validate(raw)
        except Exception as exc:
            logger.warning("Failed to load progression from %s (%s); starting fresh.", self.path, exc)
            self.store = ProgressionStore()

    def save(self) -> None:
        atomic_write_text(self.path, self.store.model_dump_json(indent=2))

    def reset(self) -> None:
        self.store = ProgressionStore()
        self.activity_feed.clear()
        self.last_recap = None
        self._init_session_goals()
        self.save()

    def _init_session_goals(self) -> None:
        self.session_goals = [
            {"id": "goal_hype", "title": f"Trigger a Hype Train ({HYPE_TRAIN_THRESHOLD}%+)", "current": 0, "target": HYPE_TRAIN_THRESHOLD, "done": False, "xp": 50},
            {"id": "goal_chal", "title": "Complete 1 Chat Challenge", "current": 0, "target": 1, "done": False, "xp": 60},
            {"id": "goal_dono", "title": "Raise $25 in Donations", "current": 0, "target": 25, "done": False, "xp": 50},
        ]

    def _update_goal(self, goal_id: str, value: int, additive: bool = False) -> None:
        for g in self.session_goals:
            if g["id"] != goal_id or g["done"]:
                continue
            g["current"] = (g["current"] + value) if additive else max(g["current"], value)
            if g["current"] >= g["target"]:
                g["current"] = g["target"]
                g["done"] = True
                self.add_xp(int(g["xp"]), reason=f"Goal: {g['title']}")

    def channel_rank(self) -> dict[str, Any]:
        rank = CHANNEL_RANKS[0]
        for r in CHANNEL_RANKS:
            if self.store.xp >= r["min_xp"]:
                rank = r
        return dict(rank)

    def _level_progress(self) -> tuple[int, int]:
        """Return (xp_into_current_level, xp_needed_for_next_level)."""
        rem = self.store.xp
        lvl = 1
        while rem >= xp_for_level(lvl):
            rem -= xp_for_level(lvl)
            lvl += 1
        return rem, xp_for_level(lvl)

    def _push_activity(self, kind: str, text: str) -> None:
        self.activity_feed.appendleft({"ts": int(time.time()), "kind": kind, "text": text})

    def unlock_achievement(self, ach_id: str) -> bool:
        if ach_id in self.store.unlocked_achievements:
            return False
        self.store.unlocked_achievements.append(ach_id)
        self._session_achievements.append(ach_id)
        title = next((a["title"] for a in ACHIEVEMENTS if a["id"] == ach_id), ach_id)
        self._push_activity("achievement", f"Unlocked Achievement: {title}!")
        return True

    def add_xp(self, amount: int, reason: str = "") -> None:
        if amount <= 0:
            return
        old_level = self.store.level
        old_rank = self.channel_rank()["name"]
        self.store.xp += amount
        self._session_xp += amount

        # Recompute level
        rem = self.store.xp
        lvl = 1
        while rem >= xp_for_level(lvl):
            rem -= xp_for_level(lvl)
            lvl += 1
        self.store.level = lvl

        if reason:
            self._push_activity("xp", f"+{amount} XP ({reason})")
        if lvl > old_level:
            self._push_activity("level", f"Level Up! Reached Level {lvl}")
        new_rank = self.channel_rank()["name"]
        if new_rank != old_rank:
            self._push_activity("rank", f"Rank Up! Promoted to {new_rank}")
        if self.store.xp >= 500:
            self.unlock_achievement("affiliate_rank")

    def on_stream_start(self, starting_viewers: int = 128) -> None:
        self.store.total_streams += 1
        self.last_recap = None
        self._session_xp = 0
        self._session_peak_viewers = max(0, int(starting_viewers))
        if self._session_peak_viewers > self.store.peak_viewers_all_time:
            self.store.peak_viewers_all_time = self._session_peak_viewers
        self._session_donations = 0.0
        self._session_donors = {}
        self._session_wins = 0
        self._session_fails = 0
        self._session_new_regulars = 0
        self._session_achievements = []
        self._hype_train_awarded = False
        self._init_session_goals()
        self.unlock_achievement("first_stream")
        self._push_activity("stream", "Stream went LIVE!")
        self.save()

    def on_stream_stop(self) -> dict[str, Any]:
        top_donor = ""
        if self._session_donors:
            top_donor = max(self._session_donors.items(), key=lambda kv: kv[1])[0]
        recap = {
            "xp_gained": self._session_xp,
            "peak_viewers": self._session_peak_viewers,
            "donations_total": round(self._session_donations, 2),
            "top_donor": top_donor,
            "challenges_won": self._session_wins,
            "challenges_failed": self._session_fails,
            "new_regulars": self._session_new_regulars,
            "achievements_unlocked": list(self._session_achievements),
            "level": self.store.level,
            "rank": self.channel_rank()["name"],
        }
        self.last_recap = recap
        self._push_activity("stream", f"Stream ended (+{self._session_xp} XP)")
        self.save()
        return recap

    def update_peak_viewers(self, viewers: int) -> None:
        if viewers > self._session_peak_viewers:
            self._session_peak_viewers = viewers
        if viewers > self.store.peak_viewers_all_time:
            self.store.peak_viewers_all_time = viewers

    def record_hype(self, hype: int) -> None:
        self._update_goal("goal_hype", hype, additive=False)
        if hype >= HYPE_TRAIN_THRESHOLD and not self._hype_train_awarded:
            self._hype_train_awarded = True
            self.unlock_achievement("hype_conductor")
            self.add_xp(40, reason="Hype Train")
        elif hype < 50:
            self._hype_train_awarded = False

    def record_promotion(self, new_tier: str, username: str = "") -> None:
        if new_tier == "regular":
            self._session_new_regulars += 1
            self.unlock_achievement("community_builder")
            self.add_xp(35, reason=f"{username or 'Viewer'} became Regular")
        elif new_tier == "familiar":
            self.add_xp(10, reason=f"{username or 'Viewer'} became Familiar")

    def record_live_minute(self) -> None:
        self.add_xp(15, reason="Live Stream Minute")
        self.save()

    async def _on_donation(self, payload: dict[str, Any]) -> None:
        user = str(payload.get("user", "Anonymous"))
        amount = float(payload.get("amount", 0.0))
        if amount <= 0:
            return
        self.store.total_donations_usd += amount
        self._session_donations += amount
        self._session_donors[user] = self._session_donors.get(user, 0.0) + amount
        self.unlock_achievement("first_donation")
        if amount >= 50.0:
            self.unlock_achievement("mega_whale")
        self._update_goal("goal_dono", int(round(amount)), additive=True)
        self.add_xp(max(15, int(amount * 2)), reason=f"${amount:.0f} from {user}")
        await asyncio.to_thread(self.save)

    async def _on_challenge(self, payload: dict[str, Any]) -> None:
        status = str(payload.get("status", ""))
        title = str(payload.get("title", "Challenge"))
        if status == "completed":
            self.store.total_challenges_won += 1
            self.store.challenge_streak += 1
            self.store.best_challenge_streak = max(
                self.store.best_challenge_streak, self.store.challenge_streak
            )
            self._session_wins += 1
            self.unlock_achievement("challenge_winner")
            if self.store.challenge_streak >= 3:
                self.unlock_achievement("challenge_streak")
            self._update_goal("goal_chal", 1, additive=True)
            streak_bonus = (self.store.challenge_streak - 1) * 15
            self.add_xp(50 + streak_bonus, reason=f"Challenge Won: {title}")
            await asyncio.to_thread(self.save)
        elif status == "failed":
            self.store.total_challenges_failed += 1
            self.store.challenge_streak = 0
            self._session_fails += 1
            self._push_activity("challenge", f"Challenge Failed: {title}")
            await asyncio.to_thread(self.save)

    def to_payload(self) -> dict[str, Any]:
        xp_cur, xp_next = self._level_progress()
        return {
            "xp": self.store.xp,
            "level": self.store.level,
            "level_xp": xp_cur,
            "level_xp_next": xp_next,
            "rank": self.channel_rank(),
            "total_streams": self.store.total_streams,
            "total_donations_usd": round(self.store.total_donations_usd, 2),
            "total_challenges_won": self.store.total_challenges_won,
            "challenge_streak": self.store.challenge_streak,
            "best_challenge_streak": self.store.best_challenge_streak,
            "peak_viewers_all_time": self.store.peak_viewers_all_time,
            "unlocked_achievements": list(self.store.unlocked_achievements),
            "achievements_catalog": ACHIEVEMENTS,
            "session_goals": list(self.session_goals),
            "activity_feed": list(self.activity_feed),
            "last_recap": self.last_recap,
        }
