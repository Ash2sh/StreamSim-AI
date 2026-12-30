from __future__ import annotations

import asyncio
import json
import logging
import re
import tempfile
import unicodedata
import uuid
from pathlib import Path
from typing import Awaitable, Callable, Optional

import edge_tts

from config import resource_path

logger = logging.getLogger(__name__)

_URL_RE = re.compile(r"(?:https?://|www\.)\S+", re.IGNORECASE)
_MD_LINK_RE = re.compile(r"\[([^\]]+)\]\([^)]+\)")
_MD_STYLE_RE = re.compile(r"(\*\*|\*|__|_|~~|`+)")
_SPAM_REPEAT_RE = re.compile(r"(.)\1{3,}", re.UNICODE)
_FALLBACK_EMOTES = frozenset({"KEKW", "OMEGALUL", "PogChamp", "POGGERS", "catJAM", "pepeJAM", "monkaS", "Sadge", "LULW", "EZ", "Clap", "GIGACHAD"})
_EMOTES_CACHE: Optional[frozenset[str]] = None


def _get_emote_tokens() -> frozenset[str]:
    global _EMOTES_CACHE
    if _EMOTES_CACHE is None:
        names = set(_FALLBACK_EMOTES)
        manifest = resource_path("overlay/web/assets/emotes/emotes_manifest.json")
        if manifest.exists():
            try:
                data = json.loads(manifest.read_text(encoding="utf-8"))
                if isinstance(data, dict):
                    names.update(str(k) for k in data.keys())
            except Exception:
                pass
        _EMOTES_CACHE = frozenset(names)
    return _EMOTES_CACHE


def _strip_nested_brackets(text: str) -> str:
    out: list[str] = []
    square_depth = 0
    paren_depth = 0
    curly_depth = 0
    for ch in text:
        if ch == "[":
            square_depth += 1
        elif ch == "]":
            if square_depth > 0:
                square_depth -= 1
        elif ch == "(":
            paren_depth += 1
        elif ch == ")":
            if paren_depth > 0:
                paren_depth -= 1
        elif ch == "{":
            curly_depth += 1
        elif ch == "}":
            if curly_depth > 0:
                curly_depth -= 1
        elif square_depth == 0 and paren_depth == 0 and curly_depth == 0:
            out.append(ch)
    return "".join(out)


def sanitize_tts_text(text: str) -> str:
    """Clean donation text for TTS without modifying displayed chat text."""
    raw = unicodedata.normalize("NFKC", str(text or ""))
    # Remove combining marks (Zalgo) and zero-width/format chars
    raw = "".join(ch for ch in raw if unicodedata.category(ch) not in ("Mn", "Cf"))
    raw = _MD_LINK_RE.sub(r"\1", raw)
    raw = _URL_RE.sub("", raw)
    raw = _strip_nested_brackets(raw)
    raw = _MD_STYLE_RE.sub("", raw)
    emotes = _get_emote_tokens()
    tokens = [tok for tok in raw.split() if tok not in emotes]
    cleaned = " ".join(tokens)
    cleaned = _SPAM_REPEAT_RE.sub(r"\1\1\1", cleaned)
    return re.sub(r"\s{2,}", " ", cleaned).strip()

VOICE_POOL: dict[str, str] = {
    "male_energetic": "en-US-GuyNeural",
    "male_deep": "en-US-AndrewNeural",
    "male_calm": "en-GB-RyanNeural",
    "female_warm": "en-US-AriaNeural",
    "female_hype": "en-US-JennyNeural",
    "female_sassy": "en-GB-SoniaNeural",
}

VOICE_POOL_RU: dict[str, str] = {
    "male_energetic": "en-US-BrianMultilingualNeural",
    "male_deep": "en-US-BrianMultilingualNeural",
    "male_calm": "en-US-BrianMultilingualNeural",
    "female_warm": "en-US-AvaMultilingualNeural",
    "female_hype": "en-US-AvaMultilingualNeural",
    "female_sassy": "en-US-EmmaMultilingualNeural",
}

_CYRILLIC_RE = re.compile(r"[\u0400-\u04FF]")


def has_cyrillic(text: str) -> bool:
    return bool(_CYRILLIC_RE.search(text or ""))


def select_tts_voice(
    text: str,
    voice_style: str = "male_energetic",
    voice_override: str = "",
) -> str:
    """Select an edge-tts neural voice matching text script (Cyrillic -> ru-RU, else en-US/GB)."""
    pool = VOICE_POOL_RU if has_cyrillic(text) else VOICE_POOL
    if voice_override and voice_override != "auto":
        return pool.get(voice_override, voice_override)
    return pool.get(voice_style, pool["male_energetic"])


async def _default_edge_tts_save(
    text: str,
    voice: str,
    out_path: Path,
    rate: str = "+0%",
    pitch: str = "+0Hz",
) -> None:
    communicate = edge_tts.Communicate(text=text, voice=voice, rate=rate, pitch=pitch)
    await communicate.save(str(out_path))


class TTSGenerator:
    """Async edge-tts generator with 6 distinct EN voices, rate/pitch, and 6s timeout fallback."""

    def __init__(
        self,
        timeout_sec: float = 6.0,
        saver: Optional[Callable[..., Awaitable[None]]] = None,
        temp_dir: Optional[Path] = None,
    ) -> None:
        self.timeout_sec = timeout_sec
        self._saver = saver or _default_edge_tts_save
        self._temp_dir = temp_dir or Path(tempfile.gettempdir())

    async def synthesize(
        self,
        text: str,
        voice_style: str = "male_energetic",
        rate: str = "+0%",
        pitch: str = "+0Hz",
        voice_override: str = "",
    ) -> Optional[Path]:
        clean = sanitize_tts_text(text)
        if not clean:
            return None
        voice = select_tts_voice(clean, voice_style=voice_style, voice_override=voice_override)
        out_path = self._temp_dir / f"streamsim_tts_{uuid.uuid4().hex}.mp3"
        try:
            await asyncio.wait_for(
                self._saver(clean, voice, out_path, rate=rate, pitch=pitch),
                timeout=self.timeout_sec,
            )
            if out_path.exists() and out_path.stat().st_size > 0:
                return out_path
            return None
        except Exception as exc:
            logger.warning("edge-tts synthesis failed/timed out (%s); skipping TTS.", exc)
            if out_path.exists():
                try:
                    out_path.unlink()
                except OSError:
                    pass
            return None
