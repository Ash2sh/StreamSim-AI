from __future__ import annotations

import random
import re
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

from core.usernames import get_username_pool

if TYPE_CHECKING:
    from core.cast import CastManager

_MIC_CHECK_RE = re.compile(
    r"(?:\b(?:can you hear me|hear me\??|mic check|is my mic|sound check)\b|"
    r"(?:^|\s)(?:меня\s+)?слышно\??|проверка\s+микро|звук\s+есть\??)",
    re.IGNORECASE,
)

_POLL_RE = re.compile(
    r"(?:\b(?:left or right|yes or no|1 or 2|a or b|this or that)\b|"
    r"(?:лево\s+или\s+право|да\s+или\s+нет|1\s+или\s+2|первое\s+или\s+второе))",
    re.IGNORECASE,
)

_PAUSE_RE = re.compile(
    r"(?:\b(?:pause chat|wait chat|let me read|hold on chat)\b|"
    r"(?:пауза\s+чат|дайте\s+почитать|стоп\s+чат|погодите\s+чат))",
    re.IGNORECASE,
)

_RESUME_RE = re.compile(
    r"(?:\b(?:resume chat|unpause chat|okay chat)\b|"
    r"(?:продолжаем\s+чат|поехали\s+дальше|можно\s+писать))",
    re.IGNORECASE,
)

_MIC_REPLIES_EN = (
    "loud and clear!",
    "yep sound is good",
    "crystal clear PogChamp",
    "all good on audio",
)

_MIC_REPLIES_RU = (
    "да, отлично слышно!",
    "звук топ, всё чётко",
    "слышно норм",
    "дада, микро пушка",
)

_POLL_REPLIES_EN = ("1", "2", "definitely 1", "2 for sure", "left!", "right PogChamp")
_POLL_REPLIES_RU = ("1", "2", "точно 1", "за 2 голосую", "лево!", "право KEKW")


@dataclass
class VoiceTriggerResult:
    kind: str
    messages: list[dict[str, Any]] = field(default_factory=list)
    skip_llm: bool = True
    pause_chat: bool | None = None


def _pick_chatters(cast: "CastManager", count: int, include_streamers: bool = True) -> list[dict[str, Any]]:
    known = cast.sample_known_viewers(regular_count=2, familiar_count=1)
    picked: list[dict[str, Any]] = []
    used: set[str] = set()
    for kv in known[: min(2, count)]:
        u = str(kv["user"])
        used.add(u.casefold())
        picked.append(
            {
                "user": u,
                "tier": kv["tier"],
                "badges": list(kv.get("badges", [])),
                "color": kv.get("color", "#9147FF"),
            }
        )
    need = count - len(picked)
    if need > 0:
        for u in get_username_pool().sample_many(need, include_streamers=include_streamers, exclude=used):
            picked.append({"user": u, "tier": "newcomer", "badges": [], "color": "#9147FF"})
    return picked


def match_voice_trigger(
    transcript: str,
    cast: "CastManager",
    language: str = "en",
    include_streamers: bool = True,
) -> VoiceTriggerResult | None:
    """Detect high-confidence local voice triggers for instant crowd response."""
    clean = (transcript or "").strip()
    if not clean:
        return None
    is_ru = (language or "en").strip().lower().startswith("ru") or any("а" <= c <= "я" for c in clean.lower())

    if _PAUSE_RE.search(clean):
        ack = "окей, читаю вместе с тобой" if is_ru else "gotcha, take your time"
        chatters = _pick_chatters(cast, 1, include_streamers=include_streamers)
        msgs = [{**chatters[0], "text": ack, "is_echo": False}] if chatters else []
        return VoiceTriggerResult(kind="pause", messages=msgs, skip_llm=True, pause_chat=True)

    if _RESUME_RE.search(clean):
        ack = "погнали дальше!" if is_ru else "we're back!"
        chatters = _pick_chatters(cast, 1, include_streamers=include_streamers)
        msgs = [{**chatters[0], "text": ack, "is_echo": False}] if chatters else []
        return VoiceTriggerResult(kind="resume", messages=msgs, skip_llm=True, pause_chat=False)

    if _MIC_CHECK_RE.search(clean):
        pool = list(_MIC_REPLIES_RU if is_ru else _MIC_REPLIES_EN)
        random.shuffle(pool)
        count = random.randint(3, 4)
        chatters = _pick_chatters(cast, count, include_streamers=include_streamers)
        msgs = [{**c, "text": pool[i % len(pool)], "is_echo": False} for i, c in enumerate(chatters)]
        return VoiceTriggerResult(kind="mic_check", messages=msgs, skip_llm=True)

    if _POLL_RE.search(clean):
        pool = list(_POLL_REPLIES_RU if is_ru else _POLL_REPLIES_EN)
        count = random.randint(4, 6)
        chatters = _pick_chatters(cast, count, include_streamers=include_streamers)
        msgs = [{**c, "text": random.choice(pool), "is_echo": False} for c in chatters]
        return VoiceTriggerResult(kind="poll", messages=msgs, skip_llm=True)

    return None
