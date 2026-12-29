from __future__ import annotations

import asyncio
import logging
import tempfile
import uuid
from pathlib import Path
from typing import Awaitable, Callable, Optional

import edge_tts

logger = logging.getLogger(__name__)

VOICE_POOL: dict[str, str] = {
    "male_energetic": "en-US-GuyNeural",
    "male_deep": "en-US-AndrewNeural",
    "male_calm": "en-GB-RyanNeural",
    "female_warm": "en-US-AriaNeural",
    "female_hype": "en-US-JennyNeural",
    "female_sassy": "en-GB-SoniaNeural",
}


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
        clean = (text or "").strip()
        if not clean:
            return None
        if voice_override and voice_override != "auto":
            voice = VOICE_POOL.get(voice_override, voice_override)
        else:
            voice = VOICE_POOL.get(voice_style, VOICE_POOL["male_energetic"])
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
