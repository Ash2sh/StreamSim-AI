from __future__ import annotations

import asyncio
import io
import logging
import wave
from typing import Any, Optional

import numpy as np
from openai import AsyncOpenAI

logger = logging.getLogger(__name__)


def _float32_to_wav_bytes(audio: np.ndarray, sample_rate: int) -> bytes:
    clipped = np.clip(audio, -1.0, 1.0)
    pcm16 = (clipped * 32767.0).astype(np.int16)
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sample_rate)
        wf.writeframes(pcm16.tobytes())
    return buf.getvalue()


class SpeechToText:
    """STT via OmniRoute /audio/transcriptions with optional faster-whisper CPU int8 fallback."""

    def __init__(
        self,
        base_url: str = "http://127.0.0.1:20128/v1",
        api_key: str = "",
        stt_model: str = "whisper-1",
        sdk_client: Optional[Any] = None,
        local_model: Optional[Any] = None,
    ) -> None:
        self.stt_model = stt_model
        self._client = sdk_client or AsyncOpenAI(
            base_url=base_url,
            api_key=api_key or "omniroute",
            timeout=8.0,
        )
        self._local_model = local_model

    def _get_local_model(self) -> Optional[Any]:
        if self._local_model is not None:
            return self._local_model
        try:
            from faster_whisper import WhisperModel  # type: ignore

            self._local_model = WhisperModel("tiny.en", device="cpu", compute_type="int8")
            return self._local_model
        except Exception as exc:
            logger.debug("faster-whisper unavailable: %s", exc)
            return None

    def _transcribe_local_sync(self, audio: np.ndarray) -> str:
        model = self._get_local_model()
        if model is None:
            return ""
        segments, _ = model.transcribe(audio, language="en")
        return " ".join(seg.text.strip() for seg in segments if getattr(seg, "text", "").strip())

    async def transcribe(self, audio: np.ndarray, sample_rate: int = 16000) -> str:
        if audio.size == 0:
            return ""
        wav_bytes = await asyncio.to_thread(_float32_to_wav_bytes, audio, sample_rate)
        try:
            bio = io.BytesIO(wav_bytes)
            bio.name = "speech.wav"
            res = await asyncio.wait_for(
                self._client.audio.transcriptions.create(model=self.stt_model, file=bio),
                timeout=8.0,
            )
            text = getattr(res, "text", "") or ""
            return text.strip()
        except Exception as exc:
            logger.debug("Remote STT failed (%s); trying local faster-whisper fallback.", exc)
            return await asyncio.to_thread(self._transcribe_local_sync, audio)
