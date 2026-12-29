from __future__ import annotations

import logging
from collections import deque
from typing import Any, Callable, Optional

import numpy as np
import sounddevice as sd

logger = logging.getLogger(__name__)


def compute_rms(chunk: np.ndarray) -> float:
    """Vectorized float32 RMS energy."""
    if chunk.size == 0:
        return 0.0
    return float(np.sqrt(np.mean(chunk * chunk, dtype=np.float32)))


def list_microphones() -> list[dict[str, Any]]:
    devices: list[dict[str, Any]] = []
    try:
        for idx, dev in enumerate(sd.query_devices()):
            if dev.get("max_input_channels", 0) > 0:
                devices.append({"index": idx, "name": dev.get("name", f"Mic {idx}")})
    except Exception as exc:
        logger.warning("Could not query audio input devices: %s", exc)
    return devices


class AudioCapturer:
    """Ring-buffered RMS VAD audio capturer (never auto-muted during TTS)."""

    def __init__(
        self,
        sample_rate: int = 16000,
        chunk_samples: int = 1600,
        vad_threshold: float = 0.015,
        silence_sec: float = 0.8,
        max_utterance_sec: float = 15.0,
        pre_speech_chunks: int = 4,
        device: Optional[int] = None,
        on_utterance: Optional[Callable[[np.ndarray], Any]] = None,
    ) -> None:
        self.sample_rate = sample_rate
        self.chunk_samples = chunk_samples
        self.vad_threshold = vad_threshold
        self.silence_sec = silence_sec
        self.max_utterance_sec = max_utterance_sec
        self.device = device
        self.on_utterance = on_utterance
        self.muted: bool = False
        self.last_rms: float = 0.0
        self.is_speaking: bool = False

        self._pre_buffer: deque[np.ndarray] = deque(maxlen=max(1, pre_speech_chunks))
        self._active_chunks: list[np.ndarray] = []
        self._active_samples: int = 0
        self._silence_samples: int = 0
        self._speaking: bool = False
        self._stream: Optional[sd.InputStream] = None

        self._max_samples = int(self.sample_rate * self.max_utterance_sec)
        self._hangover_samples = int(self.sample_rate * self.silence_sec)

    def _emit_utterance(self) -> None:
        if not self._active_chunks:
            return
        audio = np.concatenate(self._active_chunks).astype(np.float32, copy=False)
        self._active_chunks.clear()
        self._active_samples = 0
        self._silence_samples = 0
        self._speaking = False
        if self.on_utterance is not None and audio.size > 0:
            self.on_utterance(audio)

    def process_chunk(self, chunk: np.ndarray) -> None:
        if self.muted:
            self.last_rms = 0.0
            self.is_speaking = False
            return
        mono = np.asarray(chunk, dtype=np.float32).reshape(-1)
        rms = compute_rms(mono)
        self.last_rms = rms
        self.is_speaking = self._speaking or (rms >= self.vad_threshold)

        if not self._speaking:
            if rms >= self.vad_threshold:
                self._speaking = True
                self._active_chunks.extend(self._pre_buffer)
                self._active_samples = sum(c.size for c in self._active_chunks)
                self._pre_buffer.clear()
                self._active_chunks.append(mono.copy())
                self._active_samples += mono.size
                self._silence_samples = 0
            else:
                self._pre_buffer.append(mono.copy())
            return

        self._active_chunks.append(mono.copy())
        self._active_samples += mono.size

        if rms >= self.vad_threshold:
            self._silence_samples = 0
        else:
            self._silence_samples += mono.size

        if self._active_samples >= self._max_samples:
            self._emit_utterance()
        elif self._silence_samples >= self._hangover_samples:
            self._emit_utterance()

    def _sd_callback(self, indata: np.ndarray, _frames: int, _time_info: Any, status: Any) -> None:
        if status:
            logger.debug("sounddevice status: %s", status)
        self.process_chunk(indata[:, 0] if indata.ndim > 1 else indata)

    def start(self) -> None:
        if self._stream is not None:
            return
        self._stream = sd.InputStream(
            samplerate=self.sample_rate,
            channels=1,
            dtype="float32",
            blocksize=self.chunk_samples,
            device=self.device,
            callback=self._sd_callback,
        )
        self._stream.start()

    def restart_if_needed(self, new_device: Optional[int]) -> None:
        if new_device == self.device:
            return
        self.device = new_device
        if self._stream is not None:
            self.stop()
            try:
                self.start()
            except Exception as exc:
                logger.warning("Audio restart on device %s failed: %s", new_device, exc)

    def stop(self) -> None:
        if self._stream is not None:
            try:
                self._stream.stop()
                self._stream.close()
            except Exception:
                pass
            self._stream = None
