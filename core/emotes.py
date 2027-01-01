from __future__ import annotations

import json
import logging
import random
import re
from functools import lru_cache
from pathlib import Path
from typing import Any, Iterable, Optional

from config import resource_path, user_data_path

logger = logging.getLogger(__name__)

# Curated 60+ popular 7TV / Twitch emotes organized by mood/reaction category.
CURATED_7TV_PACK: dict[str, tuple[str, str]] = {
    # Funny / Laugh
    "KEKW": ("01F6M7G2R8000F43B803X1288Q", "funny"),
    "OMEGALUL": ("01F00Z3A9G0007E77R006K05W7", "funny"),
    "LULW": ("01F6MZQ4H8000A352M8X0R9X3B", "funny"),
    "ICANT": ("01G0379B7800043B51979C2B3A", "funny"),
    "xdd": ("01G42A40E000083K2R5W0A1D2F", "funny"),
    "Pepega": ("01F6MZN800000A352M8X0R9X35", "funny"),
    "KKonaW": ("01F6MZ9N00000A352M8X0R9X0W", "funny"),
    "Jebaited": ("01F6MZC220000A352M8X0R9X18", "funny"),
    "5Head": ("01F6MYV1A0000A352M8X0R9WXY", "funny"),
    "Clueless": ("01F6MYA4Y0000A352M8X0R9WVR", "funny"),
    "peepoGiggles": ("01F6N01Z90000A352M8X0R9X81", "funny"),
    "forsenCD": ("01F6MZA0W0000A352M8X0R9X0Z", "funny"),
    # Hype / Clutch / Celebration
    "PogChamp": ("01F6N01318000A352M8X0R9X7Z", "hype"),
    "POGGERS": ("01F6MZYA60000A352M8X0R9X4Q", "hype"),
    "GIGACHAD": ("01F6N19D20000A352M8X0R9X8P", "hype"),
    "EZ": ("01F6MZ95Y0000A352M8X0R9X0J", "hype"),
    "Clap": ("01F6MZ4W98000A352M8X0R9WZZ", "hype"),
    "Pog": ("01F6MZXY20000A352M8X0R9X4M", "hype"),
    "PagMan": ("01F6MZT9E0000A352M8X0R9X42", "hype"),
    "LETSGO": ("01F6MZP880000A352M8X0R9X38", "hype"),
    "W": ("01F6N0A8B0000A352M8X0R9X91", "hype"),
    "HOLY": ("01G1234560000A352M8X0R9X92", "hype"),
    "BASED": ("01F6MY4W98000A352M8X0R9WZZ", "hype"),
    "NODDERS": ("01F6MZK8E0000A352M8X0R9X2M", "hype"),
    # Chaotic / Shock / Tension
    "monkaS": ("01F6MZG6M0000A352M8X0R9X20", "chaotic"),
    "monkaW": ("01F6MZGT00000A352M8X0R9X24", "chaotic"),
    "Aware": ("01G234625G0003K8N2W0G1W7E0", "chaotic"),
    "HUH": ("01G3008C0R0009V2N88Q6H4A0X", "chaotic"),
    "SCHIZO": ("01F6N02C80000A352M8X0R9X86", "chaotic"),
    "NOPERS": ("01F6MZL2R0000A352M8X0R9X2Q", "chaotic"),
    "WAYTOODANK": ("01F6N09A10000A352M8X0R9X90", "chaotic"),
    "pepeMeltdown": ("01F6MZYW10000A352M8X0R9X4V", "chaotic"),
    "WaitWhat": ("01F6N08Z20000A352M8X0R9X8Z", "chaotic"),
    "Susge": ("01F6N04Z00000A352M8X0R9X8D", "chaotic"),
    "AINTNOWAY": ("01G4B2C3D4000A352M8X0R9X99", "chaotic"),
    "CAUGHT": ("01G5E6F7A8000A352M8X0R9X9A", "chaotic"),
    # Chill / Cozy / Music / Warm
    "catJAM": ("01F204G8G80004386N005X5F0K", "chill"),
    "pepeJAM": ("01F6N001A0000A352M8X0R9X5W", "chill"),
    "peepoComfy": ("01F6MZXY90000A352M8X0R9X4N", "chill"),
    "peepoHappy": ("01F6MZYY00000A352M8X0R9X4W", "chill"),
    "peepoLove": ("01F6MZZ200000A352M8X0R9X4X", "chill"),
    "FeelsGoodMan": ("01F6MZ8220000A352M8X0R9X08", "chill"),
    "FeelsStrongMan": ("01F6MZ8990000A352M8X0R9X0A", "chill"),
    "peepoHey": ("01F6MZYZ00000A352M8X0R9X4Y", "chill"),
    "AYAYA": ("01F6MY3W00000A352M8X0R9WZM", "chill"),
    "WeirdChamp": ("01F6N09C00000A352M8X0R9X93", "chill"),
    "Okayge": ("01F6MZL880000A352M8X0R9X2S", "chill"),
    "widepeepoHappy": ("01F6N09M00000A352M8X0R9X95", "chill"),
    # Sad / Fail / Copium / Questioning
    "Sadge": ("01EZPG1D8R000C400000000000", "focused"),
    "PepeHands": ("01F6MZN0P0000A352M8X0R9X32", "focused"),
    "COPIUM": ("01F6MYB5K8000A352M8X0R9WVV", "focused"),
    "modCheck": ("01F6MYV5B0000A352M8X0R9WY0", "focused"),
    "PauseChamp": ("01F6MZM400000A352M8X0R9X2W", "focused"),
    "TrollDespair": ("01F6N06A00000A352M8X0R9X8K", "focused"),
    "NotLikeThis": ("01F6MZKZ00000A352M8X0R9X2P", "focused"),
    "FeelsBadMan": ("01F6MZ7Z00000A352M8X0R9X07", "focused"),
    "Prayge": ("01F6N01Q00000A352M8X0R9X7W", "focused"),
    "peepoThink": ("01F6MZZ900000A352M8X0R9X50", "focused"),
    "DonoWall": ("01F6MZ5C00000A352M8X0R9X01", "focused"),
    "L": ("01F6MZP100000A352M8X0R9X36", "focused"),
}

_FALLBACK_EMOTES = ["KEKW", "OMEGALUL", "PogChamp", "catJAM", "monkaS", "Sadge", "LULW", "EZ", "Clap"]
_WHITESPACE_SPLIT_RE = re.compile(r"(\s+)")
_EDGE_PUNCT_RE = re.compile(r"^([^\w]*)(.+?)([^\w]*)$")
ZERO_WIDTH_EMOTES: frozenset[str] = frozenset(
    {"cvHazmat", "SoSnowy", "IceCold", "SantaHat", "RainTime", "CandyCane", "Mask"}
)
CURATED_ZERO_WIDTH_PACK: dict[str, str] = {
    "cvHazmat": "01F6N02C80000A352M8X0R9X86",
    "SoSnowy": "01FM3R7E1R0007C1J9H689Z1S6",
    "IceCold": "01FM3R9X0G0007C1J9H689Z1S9",
    "SantaHat": "01FM3R4A180007C1J9H689Z1S4",
    "RainTime": "01F6N01Z90000A352M8X0R9X81",
    "CandyCane": "01FM3R6B200007C1J9H689Z1S5",
    "Mask": "01F6N04Z00000A352M8X0R9X8D",
}


def select_prompt_emotes(
    available: Iterable[str],
    mood_label: str = "focused",
    recent_messages: Optional[Iterable[dict[str, Any]]] = None,
    count: int = 14,
    rng: Optional[random.Random] = None,
) -> list[str]:
    """Select a rotated subset of emotes prioritizing mood fit and avoiding recent fixation."""
    r = rng or random
    all_emotes = list(dict.fromkeys(str(e) for e in available if str(e).strip() and str(e) not in ZERO_WIDTH_EMOTES))
    if not all_emotes:
        return list(_FALLBACK_EMOTES[:count])

    recent_text = " ".join(str(m.get("text", "")) for m in (recent_messages or []))
    recent_tokens = set(recent_text.split())

    fresh = [e for e in all_emotes if e not in recent_tokens]
    used = [e for e in all_emotes if e in recent_tokens]

    mood_key = (mood_label or "focused").strip().lower()
    mood_preferred = [e for e in fresh if CURATED_7TV_PACK.get(e, ("", ""))[1] == mood_key]
    other_fresh = [e for e in fresh if e not in set(mood_preferred)]

    r.shuffle(mood_preferred)
    r.shuffle(other_fresh)
    r.shuffle(used)

    target = max(1, min(count, len(all_emotes)))
    picked: list[str] = []
    # Mix ~half mood-matched + ~half general fresh emotes, only backfilling used if pool is tiny
    mood_take = min(len(mood_preferred), max(1, target // 2))
    picked.extend(mood_preferred[:mood_take])
    for e in other_fresh + mood_preferred[mood_take:] + used:
        if len(picked) >= target:
            break
        if e not in picked:
            picked.append(e)
    return picked[:target]


class EmoteManager:
    """Manages bundled 7TV emotes plus optional disk-cached expansions."""

    def __init__(
        self,
        manifest_path: Optional[Path] = None,
        cache_dir: Optional[Path] = None,
    ) -> None:
        self.manifest_path = manifest_path or resource_path("overlay/web/assets/emotes/emotes_manifest.json")
        self.cache_dir = cache_dir or user_data_path("emotes_cache")
        self._bundled: dict[str, str] = {}
        self._cached: dict[str, str] = {}
        self._merged: dict[str, str] = {}
        self._names_sorted: list[str] = []
        self._names_set: frozenset[str] = frozenset()
        self._names_lower: frozenset[str] = frozenset()
        self._lower_map: dict[str, str] = {}
        self.reload()

    def reload(self) -> None:
        self._bundled = {}
        if self.manifest_path.exists():
            try:
                data = json.loads(self.manifest_path.read_text(encoding="utf-8"))
                if isinstance(data, dict):
                    self._bundled = {str(k): str(v) for k, v in data.items()}
            except Exception as exc:
                logger.debug("Failed loading bundled emotes_manifest.json: %s", exc)

        self._cached = {}
        cache_manifest = self.cache_dir / "cache_manifest.json"
        if cache_manifest.exists():
            try:
                data = json.loads(cache_manifest.read_text(encoding="utf-8"))
                if isinstance(data, dict):
                    self._cached = {str(k): str(v) for k, v in data.items()}
            except Exception as exc:
                logger.debug("Failed loading emotes cache_manifest.json: %s", exc)

        merged = dict(self._bundled)
        merged.update(self._cached)
        if not merged:
            merged = {k: f"/assets/emotes/{k}.webp" for k in _FALLBACK_EMOTES}
        self._merged = merged
        self._names_sorted = sorted(merged.keys())
        self._names_set = frozenset(self._names_sorted)
        self._names_lower = frozenset(k.casefold() for k in self._names_sorted)
        self._lower_map = {k.casefold(): k for k in self._names_sorted if len(k) >= 4}

    def get_all_emotes(self) -> dict[str, str]:
        return dict(self._merged)

    def get_emote_names(self) -> list[str]:
        return list(self._names_sorted)

    def get_emote_name_set(self) -> frozenset[str]:
        return self._names_set

    def get_emote_names_lower(self) -> frozenset[str]:
        return self._names_lower

    def get_zero_width_emotes(self) -> list[str]:
        return sorted(ZERO_WIDTH_EMOTES)

    def normalize_emote_casing(self, text: str) -> str:
        """Normalize mixed-case emote typos (len >= 4, >= 1 uppercase) to canonical manifest casing."""
        raw = str(text or "")
        if not raw or not self._lower_map:
            return raw

        all_emotes = self._merged
        lower_map = self._lower_map
        parts = _WHITESPACE_SPLIT_RE.split(raw)
        for i, part in enumerate(parts):
            if not part or part.isspace() or part in all_emotes:
                continue
            m = _EDGE_PUNCT_RE.match(part)
            if not m:
                continue
            prefix, core, suffix = m.groups()
            if core in all_emotes:
                continue
            # Require at least 1 uppercase letter so plain lowercase English words (e.g. 'holy', 'clueless') stay untouched
            if len(core) >= 4 and core != core.lower():
                canonical = lower_map.get(core.casefold())
                if canonical:
                    parts[i] = f"{prefix}{canonical}{suffix}"
        return "".join(parts)

    def select_for_prompt(
        self,
        mood_label: str = "focused",
        recent_messages: Optional[Iterable[dict[str, Any]]] = None,
        count: int = 14,
    ) -> list[str]:
        return select_prompt_emotes(
            available=self.get_emote_names(),
            mood_label=mood_label,
            recent_messages=recent_messages,
            count=count,
        )


@lru_cache(maxsize=1)
def get_emote_manager() -> EmoteManager:
    return EmoteManager()
