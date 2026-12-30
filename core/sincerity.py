from __future__ import annotations

import re
from typing import Any, Iterable, Optional

_SINCERE_RE = re.compile(
    r"(?:"
    r"\b(?:burnt out|burnout|depressed|depression|anxiety|panic attack|mental health|"
    r"lost my|passed away|died|funeral|hospital|diagnosis|cancer|divorce|breakup|broke up|"
    r"real talk|being honest|seriously though|hard time|struggling lately|exhausted mentally|"
    r"i'?m sorry guys|apologize|grief|lonely|suicidal|therapy)\b"
    r"|"
    r"(?:если\s+честно|честно\s+говоря|мне\s+(?:очень\s+)?тяжело|выгорел|выгорание|депресси|"
    r"паническ|в\s+больнице|умер(?:ла)?\s+(?:мой|моя|кот|собака|дед|бабушк|друг|отец|мать)|"
    r"похороны|развод|расстались|очень\s+грустно|не\s+до\s+шуток|серьезн[оы]й\s+разговор|"
    r"проблемы\s+в\s+семье|тревожн|психолог|психотерапевт|извините\s+ребят)"
    r")",
    re.IGNORECASE,
)


def detect_sincerity_mode(
    speech_text: str = "",
    recent_speeches: Optional[Iterable[str]] = None,
    mood_state: Optional[dict[str, Any]] = None,
) -> bool:
    """Detect serious or personal topics where playful teasing/roasting should be suppressed."""
    if speech_text and _SINCERE_RE.search(speech_text):
        return True
    if recent_speeches:
        for s in list(recent_speeches)[-2:]:
            if s and _SINCERE_RE.search(str(s)):
                return True
    if mood_state:
        warmth = float(mood_state.get("warmth", 0.5))
        chaos = float(mood_state.get("chaos", 0.35))
        energy = float(mood_state.get("energy", 0.45))
        if warmth >= 0.85 and chaos <= 0.15 and energy <= 0.30:
            return True
    return False
