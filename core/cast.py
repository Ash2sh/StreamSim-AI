from __future__ import annotations

import json
import logging
import random
import re
import time
from collections import deque
from pathlib import Path
from typing import Any, Iterable, Optional

from pydantic import BaseModel, ConfigDict, Field

from ai.schemas import Archetype, ViewerTier
from config import atomic_write_text, resource_path, user_data_path
from core.event_bus import EventBus
from core.usernames import get_username_pool

logger = logging.getLogger(__name__)

MAX_NEWCOMERS = 250
MAX_PERSONAL_NOTES = 5
NEWCOMER_ALLOWED_BADGES = frozenset({"prime"})
VOICE_STYLES = (
    "male_energetic",
    "male_deep",
    "male_calm",
    "female_warm",
    "female_hype",
    "female_sassy",
)
NEWCOMER_ARCHETYPES = (
    Archetype.HYPE,
    Archetype.CURIOUS,
    Archetype.WHOLESOME,
    Archetype.TROLL,
    Archetype.BACKSEATER,
    Archetype.SPAMMER,
)
_SYSTEM_USER_BLACKLIST = frozenset({"chat bounty", "system", "moderator", "nightbot", "streamelements"})
_FALLBACK_EMOTE_NAMES = frozenset(
    {"kekw", "omegalul", "pogchamp", "poggers", "catjam", "pepejam", "monkas", "sadge", "lulw", "ez", "clap", "gigachad", "modcheck", "pepehands", "icant"}
)
_EMOTE_NAMES_CACHE: Optional[frozenset[str]] = None
CHAT_PALETTE_COLORS = (
    "#9147FF",
    "#1E90FF",
    "#00FF7F",
    "#FF69B4",
    "#DAA520",
    "#FF4500",
    "#5EEAD4",
    "#FF7F50",
)
_NEWCOMER_COLORS = CHAT_PALETTE_COLORS
NAME_PAINT_PRESETS = ("sunset", "cyber", "aurora", "gold", "neon")


def compute_bond_tier(messages_seen: int, tier: ViewerTier, badges: Optional[list[str]] = None) -> str:
    """Derive relationship bond depth (stranger -> acquaintance -> regular -> companion)."""
    is_vip_or_mod = tier == ViewerTier.MOD or ("vip" in (badges or ()))
    if messages_seen >= 25 or (is_vip_or_mod and messages_seen >= 15):
        return "companion"
    if messages_seen >= 10 or tier in (ViewerTier.REGULAR, ViewerTier.MOD):
        return "regular"
    if messages_seen >= 3 or tier == ViewerTier.FAMILIAR:
        return "acquaintance"
    return "stranger"


def _get_emote_names_lower() -> frozenset[str]:
    global _EMOTE_NAMES_CACHE
    if _EMOTE_NAMES_CACHE is None:
        names = set(_FALLBACK_EMOTE_NAMES)
        manifest = resource_path("overlay/web/assets/emotes/emotes_manifest.json")
        if manifest.exists():
            try:
                data = json.loads(manifest.read_text(encoding="utf-8"))
                if isinstance(data, dict):
                    names.update(str(k).strip().casefold() for k in data.keys())
            except Exception:
                pass
        _EMOTE_NAMES_CACHE = frozenset(names)
    return _EMOTE_NAMES_CACHE


def sanitize_username(raw: str) -> Optional[str]:
    """Strip '@' and trailing punctuation, and reject emotes, system/bounty labels, or invalid handles."""
    clean = (raw or "").strip()
    while clean and clean[-1] in (":", ",", ";", "."):
        clean = clean[:-1].strip()
    if clean.startswith("@"):
        clean = clean[1:].strip()
    if not clean or " " in clean or len(clean) > 32:
        return None
    low = clean.casefold()
    if low in _SYSTEM_USER_BLACKLIST or low in _get_emote_names_lower():
        return None
    return clean


def _edit_distance(a: str, b: str, max_dist: int = 2) -> int:
    if a == b:
        return 0
    if abs(len(a) - len(b)) > max_dist:
        return max_dist + 1
    prev = list(range(len(b) + 1))
    for i, ca in enumerate(a, 1):
        curr = [i]
        row_min = i
        for j, cb in enumerate(b, 1):
            cost = 0 if ca == cb else 1
            val = min(curr[j - 1] + 1, prev[j] + 1, prev[j - 1] + cost)
            curr.append(val)
            if val < row_min:
                row_min = val
        if row_min > max_dist:
            return max_dist + 1
        prev = curr
    return prev[-1]


def _fold_leetspeak(s: str) -> str:
    return s.translate(str.maketrans({"0": "o", "1": "i", "l": "i", "3": "e", "4": "a", "5": "s", "7": "t"}))


def _strip_trailing_digits(s: str) -> str:
    return re.sub(r"\d+$", "", s)


def _pick_newcomer_color(username: str) -> str:
    idx = sum(ord(ch) for ch in username.lower()) % len(_NEWCOMER_COLORS)
    return _NEWCOMER_COLORS[idx]


class ViewerProfile(BaseModel):
    model_config = ConfigDict(extra="ignore")

    username: str
    tier: ViewerTier = ViewerTier.NEWCOMER
    archetype: Archetype = Archetype.HYPE
    color: str = "#9147FF"
    badges: list[str] = Field(default_factory=list)
    voice_style: str = "male_energetic"
    loyalty: int = 0
    messages_seen: int = 0
    streamer_replies: int = 0
    total_donated: float = 0.0
    personal_notes: list[str] = Field(default_factory=list)
    traits: dict[str, Any] = Field(default_factory=dict)
    name_paint: str = ""
    first_seen: float = Field(default_factory=time.time)
    last_seen: float = Field(default_factory=time.time)


class ViewersStore(BaseModel):
    model_config = ConfigDict(extra="ignore")

    schema_version: int = 1
    viewers: dict[str, ViewerProfile] = Field(default_factory=dict)


_ARCHETYPE_SEED_NOTES: dict[Archetype, str] = {
    Archetype.MOD: "Longtime channel mod who keeps chat in check",
    Archetype.TROLL: "Loves roasting obvious gameplay fails with playful banter",
    Archetype.WHOLESOME: "Always asks how the streamer's day is going",
    Archetype.BACKSEATER: "Obsessed with optimal strats and frame data",
    Archetype.HYPE: "Brings high energy and spams emotes during clutches",
    Archetype.CURIOUS: "Always curious about settings, builds, and lore",
}


def _seed_regulars() -> dict[str, ViewerProfile]:
    now = time.time()
    handles = get_username_pool().sample_many(5, include_streamers=False)
    while len(handles) < 5:
        handles.append(f"regular_{len(handles) + 1}")

    colors = list(CHAT_PALETTE_COLORS)
    random.shuffle(colors)
    voices = list(VOICE_STYLES)
    random.shuffle(voices)
    reg_archetypes = [Archetype.TROLL, Archetype.WHOLESOME, Archetype.BACKSEATER, Archetype.HYPE, Archetype.CURIOUS]
    random.shuffle(reg_archetypes)

    profiles: list[ViewerProfile] = [
        ViewerProfile(
            username=handles[0],
            tier=ViewerTier.MOD,
            archetype=Archetype.MOD,
            color="#00AD03",
            badges=["mod"],
            voice_style=voices[0],
            loyalty=25,
            messages_seen=40,
            streamer_replies=10,
            personal_notes=[_ARCHETYPE_SEED_NOTES[Archetype.MOD]],
            last_seen=now,
        )
    ]

    # Restrained badge display: most viewers unbadged or 1 badge at most
    reg_badges_pool = [["founder"], ["vip"], ["sub"], []]
    for i in range(4):
        arch = reg_archetypes[i]
        profiles.append(
            ViewerProfile(
                username=handles[i + 1],
                tier=ViewerTier.REGULAR,
                archetype=arch,
                color=colors[i % len(colors)],
                badges=list(reg_badges_pool[i]),
                voice_style=voices[(i + 1) % len(voices)],
                loyalty=11 + (3 - i) * 3,
                messages_seen=15 + (3 - i) * 5,
                streamer_replies=3 + (3 - i),
                total_donated=50.0 if i == 0 else 0.0,
                personal_notes=[_ARCHETYPE_SEED_NOTES.get(arch, "Longtime stream regular")],
                name_paint=NAME_PAINT_PRESETS[i % len(NAME_PAINT_PRESETS)] if i < 2 else "",
                last_seen=now,
            )
        )
    return {v.username: v for v in profiles}


class CastManager:
    """Manages persistent dynamic viewer profiles, promotions, and O(1) prompt sampling."""

    def __init__(self, path: Optional[Path] = None, bus: Optional[EventBus] = None) -> None:
        self.path = path or user_data_path("viewers.json")
        self.viewers: dict[str, ViewerProfile] = {}
        self.promoted_recent: list[str] = []
        self._pending_promotions: list[tuple[str, str, str]] = []
        self._recent_speakers: deque[set[str]] = deque(maxlen=3)
        self._reserved_speakers: set[str] = set()
        self.load()
        if bus is not None:
            bus.subscribe("donation.accepted", self._on_donation_accepted)

    def load(self) -> None:
        self._pending_promotions.clear()
        if not self.path.exists():
            self.viewers = _seed_regulars()
            self.save()
            return
        try:
            raw = json.loads(self.path.read_text(encoding="utf-8"))
            store = ViewersStore.model_validate(raw)
            cleaned: dict[str, ViewerProfile] = {}
            for raw_name, profile in store.viewers.items():
                sanitized = sanitize_username(raw_name) or sanitize_username(profile.username)
                if not sanitized:
                    continue
                profile.username = sanitized
                if sanitized not in cleaned:
                    cleaned[sanitized] = profile
            self.viewers = cleaned or _seed_regulars()
            if self._backfill_name_paints():
                self.save()
        except Exception as exc:
            logger.warning("Failed to load viewers from %s (%s); seeding defaults.", self.path, exc)
            self.viewers = _seed_regulars()

    def _backfill_name_paints(self) -> bool:
        """Assign restrained 7TV name paints to up to 2 top regulars/mods when loaded from legacy files."""
        eligible = [v for v in self.viewers.values() if v.tier in (ViewerTier.REGULAR, ViewerTier.MOD)]
        if not eligible:
            return False
        painted_count = sum(1 for v in eligible if v.name_paint)
        target_count = min(2, len(eligible))
        if painted_count >= target_count:
            return False
        candidates = sorted(
            (v for v in eligible if not v.name_paint),
            key=lambda v: (v.total_donated, v.loyalty, v.messages_seen),
            reverse=True,
        )
        changed = False
        for idx, v in enumerate(candidates[: target_count - painted_count]):
            v.name_paint = NAME_PAINT_PRESETS[(painted_count + idx) % len(NAME_PAINT_PRESETS)]
            changed = True
        return changed

    def save(self) -> None:
        store = ViewersStore(schema_version=1, viewers=self.viewers)
        atomic_write_text(self.path, store.model_dump_json(indent=2))

    def _find_key(self, username: str) -> Optional[str]:
        if username in self.viewers:
            return username
        low = username.lower()
        for k in self.viewers:
            if k.lower() == low:
                return k
        return None

    def get_viewer(self, username: str) -> Optional[ViewerProfile]:
        key = self._find_key(username)
        return self.viewers.get(key) if key is not None else None

    def resolve_username(self, raw_username: str) -> Optional[str]:
        """Sanitize a handle and conservatively snap 1-2 char typos back to existing regulars/mods."""
        clean = sanitize_username(raw_username)
        if not clean:
            return None
        exact = self._find_key(clean)
        if exact is not None:
            return exact

        clean_low = clean.casefold()
        if len(clean_low) < 5:
            return clean
        clean_folded = _fold_leetspeak(clean_low)
        clean_stem = _strip_trailing_digits(clean_low)

        best_dist = 99
        best_matches: list[str] = []
        for k, v in self.viewers.items():
            if v.tier not in (ViewerTier.REGULAR, ViewerTier.MOD):
                continue
            cand_low = k.casefold()
            if len(cand_low) < 5:
                continue
            if clean_low[-1].isdigit() and cand_low[-1].isdigit() and clean_stem == _strip_trailing_digits(cand_low):
                continue
            max_len = max(len(clean_low), len(cand_low))
            max_d = 1 if max_len < 9 else 2
            dist = min(
                _edit_distance(clean_low, cand_low, max_dist=max_d),
                _edit_distance(clean_folded, _fold_leetspeak(cand_low), max_dist=max_d),
            )
            if dist > max_d:
                continue
            if (1.0 - (dist / max_len)) < 0.78:
                continue
            if dist < best_dist:
                best_dist = dist
                best_matches = [k]
            elif dist == best_dist:
                best_matches.append(k)

        return best_matches[0] if len(best_matches) == 1 else clean

    def _evaluate_promotion(self, v: ViewerProfile) -> None:
        if v.tier == ViewerTier.MOD:
            if "mod" not in v.badges:
                v.badges.append("mod")
            return

        old_tier = v.tier
        has_engagement = v.streamer_replies > 0 or v.total_donated > 0
        if has_engagement and (
            v.loyalty >= 7 or (v.streamer_replies >= 2 and v.messages_seen >= 5) or v.total_donated > 0
        ):
            v.tier = ViewerTier.REGULAR
            if "sub" not in v.badges:
                v.badges.append("sub")
            if v.total_donated >= 50.0 and "vip" not in v.badges:
                v.badges.append("vip")
        elif v.messages_seen >= 3 or v.streamer_replies >= 1 or v.loyalty >= 3:
            if v.tier == ViewerTier.NEWCOMER:
                v.tier = ViewerTier.FAMILIAR
            if "sub" not in v.badges:
                v.badges.append("sub")

        if v.tier != old_tier:
            self.promoted_recent.append(f"{v.username}:{old_tier.value}->{v.tier.value}")
            if len(self.promoted_recent) > 20:
                self.promoted_recent = self.promoted_recent[-20:]
            self._pending_promotions.append((v.username, old_tier.value, v.tier.value))

    def drain_promotions(self) -> list[tuple[str, str, str]]:
        """Return and clear promotions recorded since the last drain."""
        pending = list(self._pending_promotions)
        self._pending_promotions.clear()
        return pending

    def _prune_newcomers(self) -> None:
        newcomers = [v for v in self.viewers.values() if v.tier == ViewerTier.NEWCOMER]
        if len(newcomers) <= MAX_NEWCOMERS:
            return
        candidates = [v for v in newcomers if v.streamer_replies == 0 and v.total_donated == 0]
        candidates.sort(key=lambda v: v.last_seen)
        to_remove = len(newcomers) - MAX_NEWCOMERS
        for v in candidates[:to_remove]:
            self.viewers.pop(v.username, None)

    def upsert_from_message(
        self,
        username: str,
        archetype: Optional[Archetype] = None,
        color: str = "#9147FF",
        badges: Optional[list[str]] = None,
        voice_style: Optional[str] = None,
    ) -> ViewerProfile:
        clean_name = sanitize_username(username) or username.strip()
        key = self._find_key(clean_name)
        now = time.time()
        if key is None:
            safe_badges = [b for b in dict.fromkeys(badges or []) if b in NEWCOMER_ALLOWED_BADGES]
            resolved_color = (color or "").strip() or _pick_newcomer_color(clean_name)
            resolved_arch = archetype if archetype is not None else random.choice(NEWCOMER_ARCHETYPES)
            resolved_voice = (voice_style or "").strip() or random.choice(VOICE_STYLES)
            v = ViewerProfile(
                username=clean_name,
                tier=ViewerTier.NEWCOMER,
                archetype=resolved_arch,
                color=resolved_color,
                badges=safe_badges,
                voice_style=resolved_voice,
                loyalty=1,
                messages_seen=1,
                first_seen=now,
                last_seen=now,
            )
            self.viewers[clean_name] = v
        else:
            v = self.viewers[key]
            v.messages_seen += 1
            if v.loyalty < 3:
                v.loyalty += 1
            v.last_seen = now
            if not v.color and color:
                v.color = color

        self._evaluate_promotion(v)
        self._prune_newcomers()
        return v

    def record_interaction(
        self,
        username: str,
        viewer_note: str = "",
        loyalty_boost: int = 2,
    ) -> ViewerProfile:
        clean_name = sanitize_username(username) or username.strip()
        key = self._find_key(clean_name)
        if key is None:
            v = self.upsert_from_message(clean_name)
        else:
            v = self.viewers[key]
        v.streamer_replies += 1
        v.loyalty += max(0, loyalty_boost)
        v.last_seen = time.time()
        if viewer_note:
            note = viewer_note.strip()
            if note and note not in v.personal_notes:
                v.personal_notes.append(note)
                if len(v.personal_notes) > MAX_PERSONAL_NOTES:
                    v.personal_notes = v.personal_notes[-MAX_PERSONAL_NOTES:]
        self._evaluate_promotion(v)
        return v

    async def _on_donation_accepted(self, payload: dict[str, Any]) -> None:
        user = str(payload.get("user", "")).strip()
        amount = float(payload.get("amount", 0.0))
        if not user or amount <= 0:
            return
        key = self._find_key(user)
        voice_style = str(payload.get("voice_style", "male_energetic"))
        v = self.viewers[key] if key else self.upsert_from_message(user, voice_style=voice_style)
        v.total_donated += amount
        v.loyalty += 4
        v.last_seen = time.time()
        self._evaluate_promotion(v)
        self.save()

    def reserve_speakers(self, users: Iterable[str]) -> None:
        for u in users:
            clean = str(u).strip().casefold()
            if clean:
                self._reserved_speakers.add(clean)

    def release_speakers(self, users: Iterable[str]) -> None:
        for u in users:
            self._reserved_speakers.discard(str(u).strip().casefold())

    def record_turn_speakers(self, users: Iterable[str]) -> None:
        names = {str(u).strip().casefold() for u in users if str(u).strip()}
        if names:
            self._recent_speakers.append(names)

    def sample_known_viewers(
        self,
        regular_count: int = 4,
        familiar_count: int = 2,
        mentioned_users: Optional[Iterable[str]] = None,
        recent_speakers: Optional[Iterable[str]] = None,
        exclude_reserved: bool = True,
    ) -> list[dict[str, Any]]:
        mention_set = {str(u).strip().lstrip("@").casefold() for u in (mentioned_users or ()) if str(u).strip()}
        recent_set: set[str] = set()
        if recent_speakers is not None:
            recent_set = {str(u).strip().casefold() for u in recent_speakers if str(u).strip()}
        else:
            for turn_set in self._recent_speakers:
                recent_set.update(turn_set)
        reserved_set = self._reserved_speakers if exclude_reserved else set()

        regulars = [
            v for v in self.viewers.values() if v.tier in (ViewerTier.REGULAR, ViewerTier.MOD)
        ]
        familiars = [v for v in self.viewers.values() if v.tier == ViewerTier.FAMILIAR]

        def _pick_balanced(pool: list[ViewerProfile], k: int) -> list[ViewerProfile]:
            if not pool or k <= 0:
                return []
            mentioned = [v for v in pool if v.username.casefold() in mention_set]
            cooled = [
                v for v in pool
                if v.username.casefold() not in mention_set
                and v.username.casefold() not in recent_set
                and v.username.casefold() not in reserved_set
            ]
            warm = [
                v for v in pool
                if v.username.casefold() not in mention_set
                and v.username.casefold() in recent_set
                and v.username.casefold() not in reserved_set
            ]
            reserved = [
                v for v in pool
                if v.username.casefold() not in mention_set and v.username.casefold() in reserved_set
            ]
            chosen: list[ViewerProfile] = []
            if mentioned:
                random.shuffle(mentioned)
                chosen.extend(mentioned[: min(k, len(mentioned))])
            if len(chosen) < k and cooled:
                chosen.extend(random.sample(cooled, k=min(k - len(chosen), len(cooled))))
            if len(chosen) < k and warm:
                chosen.extend(random.sample(warm, k=min(k - len(chosen), len(warm))))
            if len(chosen) < k and reserved:
                chosen.extend(random.sample(reserved, k=min(k - len(chosen), len(reserved))))
            return chosen

        picked_regs = _pick_balanced(regulars, regular_count)
        picked_fams = _pick_balanced(familiars, familiar_count)

        now = time.time()
        out: list[dict[str, Any]] = []
        for v in picked_regs + picked_fams:
            ago_sec = max(0, int(now - v.last_seen))
            if ago_sec < 120:
                presence = "active"
            elif ago_sec < 1800:
                presence = "returning"
            else:
                presence = "long_time_no_see"
            out.append(
                {
                    "user": v.username,
                    "tier": v.tier.value,
                    "bond": compute_bond_tier(v.messages_seen, v.tier, v.badges),
                    "archetype": v.archetype.value,
                    "badges": v.badges,
                    "color": v.color,
                    "name_paint": v.name_paint,
                    "voice_style": v.voice_style,
                    "messages_seen": v.messages_seen,
                    "streamer_replies": v.streamer_replies,
                    "total_donated": round(v.total_donated, 2),
                    "last_seen_ago_sec": ago_sec,
                    "presence": presence,
                    "can_use_long_term_memories": v.tier in (ViewerTier.REGULAR, ViewerTier.MOD),
                    "personal_notes": v.personal_notes,
                }
            )
        return out

    def tier_counts(self) -> dict[str, int]:
        counts = {"newcomer": 0, "familiar": 0, "regular": 0, "mod": 0}
        for v in self.viewers.values():
            counts[v.tier.value] = counts.get(v.tier.value, 0) + 1
        return counts
