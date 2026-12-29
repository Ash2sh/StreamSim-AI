from __future__ import annotations

import asyncio
import io
import logging
import wave
from typing import Any, Optional

import numpy as np
from openai import AsyncOpenAI

logger = logging.getLogger(__name__)

SUPPORTED_LOCAL_WHISPER_MODELS: tuple[str, ...] = (
    "tiny",
    "base",
    "small",
    "medium",
    "large-v3-turbo",
    "tiny.en",
    "base.en",
    "small.en",
)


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
    """Multi-mode STT: auto | local (faster-whisper) | direct_llm (WAV) | api | disabled."""

    def __init__(
        self,
        base_url: str = "https://api.openai.com/v1",
        api_key: str = "",
        stt_model: str = "whisper-1",
        stt_mode: str = "auto",
        stt_base_url: str = "",
        stt_api_key: str = "",
        stt_language: str = "en",
        local_whisper_model: str = "tiny.en",
        sdk_client: Optional[Any] = None,
        local_model: Optional[Any] = None,
    ) -> None:
        self.stt_model = stt_model
        self.stt_mode = stt_mode
        self.stt_base_url = stt_base_url.strip()
        self.stt_api_key = stt_api_key.strip()
        self.stt_language = stt_language or "en"
        self.local_whisper_model = local_whisper_model or "tiny.en"

        effective_url = self.stt_base_url or base_url
        effective_key = self.stt_api_key or api_key or "local-api"
        self._client = sdk_client or AsyncOpenAI(
            base_url=effective_url,
            api_key=effective_key,
            timeout=8.0,
        )
        self._local_model = local_model
        self.last_status: dict[str, Any] = {
            "mode": self.stt_mode,
            "local_whisper_model": self.local_whisper_model,
            "last_transcript": "",
            "last_error": "",
        }

    def set_local_whisper_model(self, model_name: str) -> None:
        clean = (model_name or "tiny.en").strip()
        if clean != self.local_whisper_model:
            self.local_whisper_model = clean
            self._local_model = None
            self.last_status["local_whisper_model"] = clean

    def _get_local_model(self) -> Optional[Any]:
        if self._local_model is not None:
            return self._local_model
        try:
            from faster_whisper import WhisperModel  # type: ignore

            self._local_model = WhisperModel(
                self.local_whisper_model,
                device="cpu",
                compute_type="int8",
            )
            return self._local_model
        except Exception as exc:
            self.last_status["last_error"] = f"local_init: {exc}"
            logger.debug("faster-whisper unavailable: %s", exc)
            return None

    def _transcribe_local_sync(self, audio: np.ndarray) -> str:
        model = self._get_local_model()
        if model is None:
            return ""
        try:
            segments, _ = model.transcribe(audio, language=self.stt_language)
            text = " ".join(seg.text.strip() for seg in segments if getattr(seg, "text", "").strip())
            return text.strip()
        except Exception as exc:
            self.last_status["last_error"] = f"local_stt: {exc}"
            logger.debug("Local faster-whisper failed: %s", exc)
            return ""

    async def _transcribe_api(self, wav_bytes: bytes) -> str:
        try:
            bio = io.BytesIO(wav_bytes)
            bio.name = "speech.wav"
            res = await asyncio.wait_for(
                self._client.audio.transcriptions.create(
                    model=self.stt_model,
                    file=bio,
                    language=self.stt_language,
                ),
                timeout=8.0,
            )
            text = (getattr(res, "text", "") or "").strip()
            self.last_status["last_error"] = ""
            return text
        except Exception as exc:
            self.last_status["last_error"] = f"api_stt: {exc}"
            logger.debug("Remote STT failed: %s", exc)
            return ""

    async def transcribe_or_wav(
        self,
        audio: np.ndarray,
        sample_rate: int = 16000,
    ) -> tuple[str, Optional[bytes]]:
        """Return (transcript_text, optional_wav_bytes_for_multimodal_llm)."""
        if audio.size == 0 or self.stt_mode == "disabled":
            return "", None

        if self.stt_mode == "direct_llm":
            wav_bytes = await asyncio.to_thread(_float32_to_wav_bytes, audio, sample_rate)
            self.last_status.update({"mode": "direct_llm", "last_error": ""})
            return "", wav_bytes

        if self.stt_mode == "local":
            text = await asyncio.to_thread(self._transcribe_local_sync, audio)
            self.last_status.update({"mode": "local", "last_transcript": text})
            return text, None

        wav_bytes = await asyncio.to_thread(_float32_to_wav_bytes, audio, sample_rate)

        if self.stt_mode == "api":
            text = await self._transcribe_api(wav_bytes)
            self.last_status.update({"mode": "api", "last_transcript": text})
            return text, None

        # stt_mode == "auto":
        # 1. If dedicated STT URL is configured, try API first
        if self.stt_base_url:
            text = await self._transcribe_api(wav_bytes)
            if text:
                self.last_status.update({"mode": "auto:api", "last_transcript": text})
                return text, None

        # 2. Try local faster-whisper (zero API dependency)
        text = await asyncio.to_thread(self._transcribe_local_sync, audio)
        if text:
            self.last_status.update({"mode": "auto:local", "last_transcript": text, "last_error": ""})
            return text, None

        # 3. Fallback: pass raw WAV directly to multimodal chat LLM
        self.last_status.update({"mode": "auto:direct_llm"})
        return "", wav_bytes

    async def transcribe(self, audio: np.ndarray, sample_rate: int = 16000) -> str:
        text, _ = await self.transcribe_or_wav(audio, sample_rate=sample_rate)
        return text
