from __future__ import annotations

import random
import time
from typing import TYPE_CHECKING, Any, Optional

from core.usernames import get_username_pool

if TYPE_CHECKING:
    from core.cast import CastManager

_MOOD_EMOTES: dict[str, tuple[str, ...]] = {
    "funny": ("KEKW", "OMEGALUL", "LULW", "ICANT"),
    "chaotic": ("monkaS", "OMEGALUL", "POGGERS", "KEKW"),
    "tryhard": ("PogChamp", "POGGERS", "GIGACHAD", "Clap", "EZ"),
    "chill": ("catJAM", "pepeJAM", "Clap", "PogChamp"),
}

_MOOD_WORDS_EN: dict[str, tuple[str, ...]] = {
    "funny": ("lmao", "no way", "bro"),
    "chaotic": ("wait what", "monka", "chaos"),
    "tryhard": ("clean", "clutch", "gg"),
    "chill": ("cozy", "nice", "comfy"),
}

_MOOD_WORDS_RU: dict[str, tuple[str, ...]] = {
    "funny": ("ахаха", "ну ты выдал", "жесть)"),
    "chaotic": ("что творится", "ойойой", "афигеть"),
    "tryhard": ("чисто", "мощно", "гг"),
    "chill": ("уютно", "найс", "кайф)"),
}

_GREETINGS_EN = (
    "yooo evening everyone!",
    "just made it in time",
    "hey chat, what's the plan today?",
    "grabbed snacks, ready to watch",
)

_GREETINGS_RU = (
    "всем привет в чате!",
    "успел к началу стрима",
    "здарова, во что сегодня играем?",
    "заварил чай, погнали",
)

_CHATPOPS_EN = ("👀", "wait", "PauseChamp", "?")
_CHATPOPS_RU = ("👀", "стоп", "PauseChamp", "опа", "?")


class ChatpopGate:
    """Cooldown-gated latency-masking micro-reaction emitter (~25-40s cooldown)."""

    def __init__(self, cooldown_sec: float = 30.0) -> None:
        self.cooldown_sec = max(5.0, float(cooldown_sec))
        self._last_fired_at: float = 0.0

    def can_fire(self, now: Optional[float] = None) -> bool:
        ts = time.monotonic() if now is None else float(now)
        return self._last_fired_at <= 0.0 or (ts - self._last_fired_at) >= self.cooldown_sec

    def try_acquire(self, now: Optional[float] = None) -> bool:
        ts = time.monotonic() if now is None else float(now)
        if not self.can_fire(ts):
            return False
        self._last_fired_at = ts
        return True

    def build_message(
        self,
        language: str = "en",
        include_streamers: bool = True,
    ) -> dict[str, Any]:
        pool = _CHATPOPS_RU if (language or "en").strip().lower().startswith("ru") else _CHATPOPS_EN
        user = get_username_pool().sample_one(include_streamers=include_streamers)
        return {
            "user": user,
            "tier": "newcomer",
            "badges": [],
            "color": random.choice(["#9147FF", "#1E90FF", "#00FF7F", "#FF69B4", "#DAA520"]),
            "text": random.choice(pool),
            "is_echo": True,
        }


def sample_organic_delay(
    hype: int,
    queue_len: int,
    chat_chaos: float,
    delay_scale: float = 1.0,
    rng: Optional[random.Random] = None,
) -> float:
    """Non-metronome delay with bursty clusters and natural micro-pauses."""
    r = rng or random
    if hype <= 25:
        low, high = (1.2, 2.7)
    elif hype <= 55:
        low, high = (0.45, 1.35)
    elif hype <= 80:
        low, high = (0.18, 0.55)
    else:
        low, high = (0.06, 0.22)

    accel = 0.5 if queue_len > 5 else 1.0
    chaos_factor = 1.35 - (0.65 * max(0.1, min(1.0, float(chat_chaos))))
    roll = r.random()
    if roll < 0.28:
        jitter = 0.55  # mini burst
    elif roll > 0.88:
        jitter = 1.45  # natural breath pause
    else:
        jitter = 1.0
    delay = r.uniform(low, high) * accel * chaos_factor * jitter * delay_scale
    return max(0.002, delay)


def build_mood_echo_tokens(
    vibe: str,
    language: str = "en",
    rng: Optional[random.Random] = None,
) -> list[str]:
    """Return mood-matched emotes (exact case) plus subtle casing-varied plain words."""
    r = rng or random
    key = (vibe or "chill").strip().lower()
    emotes = list(_MOOD_EMOTES.get(key, _MOOD_EMOTES["chill"]))
    word_bank = _MOOD_WORDS_RU if (language or "en").strip().lower().startswith("ru") else _MOOD_WORDS_EN
    words = list(word_bank.get(key, word_bank["chill"]))
    out = list(emotes)
    for w in words:
        roll = r.random()
        if roll < 0.3:
            out.append(w.upper())
        elif roll < 0.5:
            out.append(w.capitalize())
        else:
            out.append(w)
    return out


def maybe_inject_typo(
    text: str,
    emotes: Optional[set[str] | frozenset[str]] = None,
    rng: Optional[random.Random] = None,
) -> Optional[tuple[str, str]]:
    """Transpose two adjacent interior chars of a 5+ char plain word; return (typo_text, '*word')."""
    r = rng or random
    emote_set = emotes or frozenset()
    tokens = text.split(" ")
    candidates: list[int] = []
    for idx, tok in enumerate(tokens):
        if len(tok) < 5 or tok in emote_set:
            continue
        if tok.startswith(("@", "http://", "https://", "*")):
            continue
        if tok.isalpha():
            candidates.append(idx)
    if not candidates:
        return None
    target_idx = r.choice(candidates)
    word = tokens[target_idx]
    swap_pos = r.randint(1, len(word) - 3)
    chars = list(word)
    if chars[swap_pos] == chars[swap_pos + 1]:
        return None
    chars[swap_pos], chars[swap_pos + 1] = chars[swap_pos + 1], chars[swap_pos]
    tokens[target_idx] = "".join(chars)
    return " ".join(tokens), f"*{word}"


def build_greeting_wave(
    cast: "CastManager",
    language: str = "en",
    include_streamers: bool = True,
) -> list[dict[str, Any]]:
    """Build an ordered 3-4 message stream-start greeting wave from the live cast."""
    lines = _GREETINGS_RU if (language or "en").strip().lower().startswith("ru") else _GREETINGS_EN
    known = cast.sample_known_viewers(regular_count=2, familiar_count=1)
    used: set[str] = set()
    wave: list[dict[str, Any]] = []

    for i, kv in enumerate(known[:3]):
        uname = str(kv["user"])
        used.add(uname.casefold())
        wave.append(
            {
                "user": uname,
                "tier": kv["tier"],
                "badges": list(kv.get("badges", [])),
                "color": kv.get("color", "#9147FF"),
                "text": lines[i % len(lines)],
                "is_echo": False,
            }
        )

    if len(wave) < 3:
        newcomers = get_username_pool().sample_many(
            3 - len(wave),
            include_streamers=include_streamers,
            exclude=used,
        )
        for j, uname in enumerate(newcomers):
            wave.append(
                {
                    "user": uname,
                    "tier": "newcomer",
                    "badges": [],
                    "color": "#9147FF",
                    "text": lines[(len(wave) + j) % len(lines)],
                    "is_echo": False,
                }
            )
    return wave
