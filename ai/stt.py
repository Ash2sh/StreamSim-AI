from __future__ import annotations

import asyncio
import io
import logging
import re
import time
import wave
from collections import deque
from typing import Any, Callable, Optional

import numpy as np
from openai import AsyncOpenAI

from config import DEFAULT_API_BASE_URL

logger = logging.getLogger(__name__)

MAX_STT_LOG = 25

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


_HALLUCINATION_EXACT = frozenset(
    {
        "thank you",
        "thank you.",
        "thank you!",
        "thanks for watching",
        "thanks for watching!",
        "thank you for watching",
        "please subscribe",
        "subscribe to my channel",
        "you",
        "bye",
        "спасибо за просмотр",
        "спасибо за просмотр!",
        "подписывайтесь на канал",
        "ставьте лайки",
        "продолжение следует",
    }
)
_HALLUCINATION_PREFIXES = (
    "субтитры сделал",
    "субтитры создал",
    "редактор субтитров",
    "subtitles by",
    "transcribed by",
)
_WORD_RE = re.compile(r"\w+", re.UNICODE)


def is_whisper_hallucination(text: str) -> bool:
    """Detect common Whisper silence hallucinations and degenerate word-repetition loops."""
    clean = (text or "").strip()
    if not clean:
        return True
    low = clean.casefold().strip(" .,!?:;\"'")
    if not low:
        return True
    if low in _HALLUCINATION_EXACT or clean.casefold() in _HALLUCINATION_EXACT:
        return True
    if any(low.startswith(p) for p in _HALLUCINATION_PREFIXES):
        return True
    words = _WORD_RE.findall(low)
    if len(words) >= 5:
        unique = len(set(words))
        if unique == 1 or (unique / float(len(words))) <= 0.25:
            return True
    return False


def resolve_stt_language(lang: str) -> Optional[str]:
    clean = (lang or "").strip()
    if not clean or clean.lower() == "auto":
        return None
    return clean


def build_stt_initial_prompt(
    category: str = "",
    topic: str = "",
    streamer_name: str = "",
) -> str:
    parts = [p.strip() for p in (category, topic, streamer_name) if p and p.strip()]
    if not parts:
        return ""
    return ("Stream context: " + ", ".join(parts))[:220]


def normalize_audio_gain(
    audio: np.ndarray,
    target_rms: float = 0.08,
    max_peak: float = 0.92,
    max_gain: float = 12.0,
    min_rms: float = 1e-4,
) -> np.ndarray:
    """Pure-NumPy peak/RMS gain normalization with max-gain clamp for quiet speech."""
    arr = np.asarray(audio, dtype=np.float32).reshape(-1)
    if arr.size == 0:
        return arr
    mean_val = float(np.mean(arr))
    centered = arr - mean_val
    rms = float(np.sqrt(np.mean(centered * centered, dtype=np.float32)))
    if rms < min_rms:
        return arr
    peak = float(np.max(np.abs(centered)))
    gain = target_rms / rms
    gain = min(gain, max_gain)
    if peak > 0.0:
        gain = min(gain, max_peak / peak)
    if gain <= 1.0:
        return np.clip(arr, -1.0, 1.0).astype(np.float32, copy=False)
    return np.clip(centered * gain, -1.0, 1.0).astype(np.float32, copy=False)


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
        base_url: str = DEFAULT_API_BASE_URL,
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
        self._owns_client = sdk_client is None
        self._client = sdk_client or AsyncOpenAI(
            base_url=effective_url,
            api_key=effective_key,
            timeout=8.0,
        )
        self._local_model = local_model
        self.load_state: str = "ready" if local_model is not None else "unloaded"
        self.activity_log: deque[dict[str, Any]] = deque(maxlen=MAX_STT_LOG)
        self.last_status: dict[str, Any] = {
            "mode": self.stt_mode,
            "local_whisper_model": self.local_whisper_model,
            "last_transcript": "",
            "last_error": "",
            "last_duration_sec": 0.0,
            "last_latency_ms": 0.0,
        }

    def get_activity_log(self) -> list[dict[str, Any]]:
        return list(reversed(self.activity_log))

    def _record_log(
        self,
        mode: str,
        duration_sec: float,
        t0: float,
        text: str,
        error: str = "",
    ) -> None:
        latency_ms = round((time.perf_counter() - t0) * 1000.0, 1)
        dur = round(duration_sec, 2)
        entry = {
            "timestamp": time.strftime("%H:%M:%S"),
            "mode": mode,
            "duration_sec": dur,
            "latency_ms": latency_ms,
            "text": text,
            "error": error,
        }
        self.activity_log.append(entry)
        self.last_status.update(
            {
                "mode": mode,
                "last_transcript": text,
                "last_error": error,
                "last_duration_sec": dur,
                "last_latency_ms": latency_ms,
            }
        )

    def set_local_whisper_model(self, model_name: str) -> None:
        clean = (model_name or "tiny.en").strip()
        if clean != self.local_whisper_model:
            self.local_whisper_model = clean
            self._local_model = None
            self.load_state = "unloaded"
            self.last_status["local_whisper_model"] = clean

    def _load_model_sync(self) -> Optional[Any]:
        from faster_whisper import WhisperModel  # type: ignore

        return WhisperModel(
            self.local_whisper_model,
            device="cpu",
            compute_type="int8",
            local_files_only=True,
        )

    def _get_local_model(self) -> Optional[Any]:
        if self._local_model is not None:
            self.load_state = "ready"
            return self._local_model
        try:
            self.load_state = "loading"
            self._local_model = self._load_model_sync()
            self.load_state = "ready" if self._local_model is not None else "missing"
            return self._local_model
        except Exception as exc:
            self.load_state = "missing"
            self.last_status["last_error"] = f"local_init: {exc}"
            logger.debug("faster-whisper local model not ready: %s", exc)
            return None

    async def preload_local_model(
        self,
        on_status: Optional[Callable[[dict[str, Any]], Any]] = None,
    ) -> bool:
        if self._local_model is not None:
            self.load_state = "ready"
            return True
        self.load_state = "loading"
        if on_status is not None:
            res = on_status({"state": "loading", "model": self.local_whisper_model})
            if asyncio.iscoroutine(res):
                await res
        try:
            model = await asyncio.to_thread(self._load_model_sync)
            self._local_model = model
            self.load_state = "ready" if model is not None else "missing"
        except Exception as exc:
            self.load_state = "missing"
            self.last_status["last_error"] = f"local_init: {exc}"
        if on_status is not None:
            res = on_status({"state": self.load_state, "model": self.local_whisper_model})
            if asyncio.iscoroutine(res):
                await res
        return self.load_state == "ready"

    def _transcribe_local_sync(self, audio: np.ndarray, initial_prompt: str = "") -> str:
        model = self._get_local_model()
        if model is None:
            return ""
        try:
            kwargs: dict[str, Any] = {
                "language": resolve_stt_language(self.stt_language),
                "vad_filter": True,
                "condition_on_previous_text": False,
                "no_speech_threshold": 0.6,
                "compression_ratio_threshold": 2.2,
                "log_prob_threshold": -1.0,
                "repetition_penalty": 1.15,
            }
            if initial_prompt.strip():
                kwargs["initial_prompt"] = initial_prompt.strip()
            try:
                segments, _ = model.transcribe(audio, **kwargs)
            except TypeError:
                # Fallback for simplified test mocks or older signatures
                min_kwargs = {"language": kwargs["language"], "vad_filter": True}
                if "initial_prompt" in kwargs:
                    min_kwargs["initial_prompt"] = kwargs["initial_prompt"]
                segments, _ = model.transcribe(audio, **min_kwargs)
            text = " ".join(seg.text.strip() for seg in segments if getattr(seg, "text", "").strip()).strip()
            if is_whisper_hallucination(text):
                return ""
            return text
        except Exception as exc:
            self.last_status["last_error"] = f"local_stt: {exc}"
            logger.debug("Local faster-whisper failed: %s", exc)
            return ""

    async def _transcribe_api(self, wav_bytes: bytes, initial_prompt: str = "") -> str:
        try:
            bio = io.BytesIO(wav_bytes)
            bio.name = "speech.wav"
            kwargs: dict[str, Any] = {
                "model": self.stt_model,
                "file": bio,
            }
            lang = resolve_stt_language(self.stt_language)
            if lang is not None:
                kwargs["language"] = lang
            if initial_prompt.strip():
                kwargs["prompt"] = initial_prompt.strip()
            res = await asyncio.wait_for(
                self._client.audio.transcriptions.create(**kwargs),
                timeout=8.0,
            )
            text = (getattr(res, "text", "") or "").strip()
            self.last_status["last_error"] = ""
            return "" if is_whisper_hallucination(text) else text
        except Exception as exc:
            self.last_status["last_error"] = f"api_stt: {exc}"
            logger.debug("Remote STT failed: %s", exc)
            return ""

    async def transcribe_or_wav(
        self,
        audio: np.ndarray,
        sample_rate: int = 16000,
        initial_prompt: str = "",
    ) -> tuple[str, Optional[bytes]]:
        """Return (transcript_text, optional_wav_bytes_for_multimodal_llm)."""
        if audio.size == 0 or self.stt_mode == "disabled":
            return "", None

        duration_sec = float(audio.size) / float(max(1, sample_rate))
        t0 = time.perf_counter()
        norm_audio = await asyncio.to_thread(normalize_audio_gain, audio)

        if self.stt_mode == "direct_llm":
            wav_bytes = await asyncio.to_thread(_float32_to_wav_bytes, norm_audio, sample_rate)
            self._record_log("direct_llm", duration_sec, t0, "direct_llm WAV")
            return "", wav_bytes

        if self.stt_mode == "local":
            self.last_status["last_error"] = ""
            text = await asyncio.to_thread(self._transcribe_local_sync, norm_audio, initial_prompt)
            err = self.last_status.get("last_error", "")
            self._record_log("local", duration_sec, t0, text, error=err)
            return text, None

        wav_bytes = await asyncio.to_thread(_float32_to_wav_bytes, norm_audio, sample_rate)

        if self.stt_mode == "api":
            self.last_status["last_error"] = ""
            text = await self._transcribe_api(wav_bytes, initial_prompt=initial_prompt)
            err = self.last_status.get("last_error", "")
            self._record_log("api", duration_sec, t0, text, error=err)
            return text, None

        # stt_mode == "auto":
        # 1. If dedicated STT URL is configured, try API first
        if self.stt_base_url:
            text = await self._transcribe_api(wav_bytes, initial_prompt=initial_prompt)
            if text:
                self._record_log("auto:api", duration_sec, t0, text)
                return text, None

        # 2. Try local faster-whisper (zero API dependency)
        text = await asyncio.to_thread(self._transcribe_local_sync, norm_audio, initial_prompt)
        if text:
            self._record_log("auto:local", duration_sec, t0, text)
            return text, None

        # 3. Fallback: pass raw WAV directly to multimodal chat LLM
        err = self.last_status.get("last_error", "")
        self._record_log("auto:direct_llm", duration_sec, t0, "direct_llm WAV", error=err)
        return "", wav_bytes

    async def aclose(self) -> None:
        if self._owns_client and hasattr(self._client, "close"):
            try:
                await self._client.close()
            except Exception:
                pass

    async def transcribe(self, audio: np.ndarray, sample_rate: int = 16000, initial_prompt: str = "") -> str:
        text, _ = await self.transcribe_or_wav(audio, sample_rate=sample_rate, initial_prompt=initial_prompt)
        return text
