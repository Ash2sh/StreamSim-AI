from __future__ import annotations

import logging
import math
import time
from collections import deque
from typing import Any, Callable, Optional

import numpy as np
import sounddevice as sd

logger = logging.getLogger(__name__)


_VAD_WEIGHT_CACHE: dict[tuple[int, int, float], tuple[np.ndarray, np.ndarray]] = {}


def compute_rms(chunk: np.ndarray) -> float:
    """Vectorized float32 RMS energy."""
    if chunk.size == 0:
        return 0.0
    return float(np.sqrt(np.mean(chunk * chunk, dtype=np.float32)))


def compute_vad_rms(chunk: np.ndarray, sample_rate: int = 16000, highpass_hz: float = 70.0) -> float:
    """Pure-NumPy gentle sub-rumble high-pass RMS energy preserving voice fundamentals."""
    n = chunk.size
    if n == 0:
        return 0.0
    if highpass_hz <= 0.0 or n < 16:
        return compute_rms(chunk)

    key = (n, sample_rate, highpass_hz)
    cached = _VAD_WEIGHT_CACHE.get(key)
    if cached is None:
        win = np.hanning(n).astype(np.float32)
        win_norm = float(np.sqrt(np.mean(win * win))) or 1.0
        win = win / win_norm
        freqs = np.fft.rfftfreq(n, d=1.0 / float(sample_rate))
        h2 = np.zeros_like(freqs, dtype=np.float64)
        nonzero = freqs > 0.0
        h2[nonzero] = 1.0 / (1.0 + (highpass_hz / freqs[nonzero]) ** 6)
        # Parseval scaling for one-sided rfft power
        scale = np.full(freqs.shape, 2.0, dtype=np.float64)
        scale[0] = 1.0
        if n % 2 == 0:
            scale[-1] = 1.0
        weights = (h2 * scale) / float(n * n)
        cached = (win, weights.astype(np.float32))
        if len(_VAD_WEIGHT_CACHE) > 8:
            _VAD_WEIGHT_CACHE.clear()
        _VAD_WEIGHT_CACHE[key] = cached

    win, weights = cached
    spec = np.fft.rfft(chunk * win)
    power = float(np.sum((spec.real * spec.real + spec.imag * spec.imag) * weights))
    return float(np.sqrt(max(0.0, power)))


def classify_voice_volume(
    utterance_rms: float,
    baseline_rms: float = 0.0,
    noise_floor: float = 0.0,
) -> str:
    """Classify speaking delivery intensity into whisper/normal/loud/shouting."""
    rms = max(1e-6, float(utterance_rms))
    if baseline_rms > 0.0:
        db_diff = 20.0 * math.log10(rms / max(1e-6, float(baseline_rms)))
        if db_diff <= -7.5:
            return "whisper"
        if db_diff >= 9.5:
            return "shouting"
        if db_diff >= 4.5:
            return "loud"
        return "normal"

    # Initial utterances before a speaking baseline is established: use noise-floor / absolute thresholds
    ref = max(0.002, float(noise_floor) * 4.5)
    if rms < max(0.012, ref * 1.4):
        return "whisper"
    if rms >= 0.11:
        return "shouting"
    if rms >= 0.065:
        return "loud"
    return "normal"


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
    """Ring-buffered, high-pass hardened RMS VAD audio capturer (never auto-muted during TTS)."""

    def __init__(
        self,
        sample_rate: int = 16000,
        chunk_samples: int = 1600,
        vad_threshold: float = 0.005,
        silence_sec: float = 0.8,
        max_utterance_sec: float = 15.0,
        pre_speech_chunks: int = 10,
        min_trigger_chunks: int = 2,
        min_speech_sec: float = 0.3,
        highpass_hz: float = 70.0,
        adaptive_vad: bool = True,
        noise_floor_multiplier: float = 2.2,
        noise_floor_margin: float = 0.0015,
        device: Optional[int] = None,
        on_utterance: Optional[Callable[[np.ndarray], Any]] = None,
        on_speech_start: Optional[Callable[[], Any]] = None,
        turn_endpoint_checker: Optional[Callable[[np.ndarray], bool]] = None,
    ) -> None:
        self.sample_rate = sample_rate
        self.chunk_samples = chunk_samples
        self.vad_threshold = vad_threshold
        self.min_trigger_chunks = max(1, int(min_trigger_chunks))
        self.highpass_hz = float(highpass_hz)
        self.adaptive_vad = bool(adaptive_vad)
        self.noise_floor_multiplier = float(noise_floor_multiplier)
        self.noise_floor_margin = float(noise_floor_margin)
        self.device = device
        self.on_utterance = on_utterance
        self.on_speech_start = on_speech_start
        self.turn_endpoint_checker = turn_endpoint_checker
        self._turn_extensions: int = 0
        self.muted: bool = False
        self.preview_mode: bool = False
        self._preview_deadline: float = 0.0
        self.last_rms: float = 0.0
        self.is_speaking: bool = False
        self._noise_floor: float = 0.0
        self._speech_rms_baseline: float = 0.0
        self._speech_utterance_count: int = 0
        self.last_utterance_rms: float = 0.0
        self.last_utterance_volume: str = "normal"

        self._silence_sec: float = float(silence_sec)
        self._max_utterance_sec: float = float(max_utterance_sec)
        self._min_speech_sec: float = float(min_speech_sec)
        self._max_samples: int = int(self.sample_rate * self._max_utterance_sec)
        self._hangover_samples: int = int(self.sample_rate * self._silence_sec)
        self._min_speech_samples: int = int(self.sample_rate * self._min_speech_sec)

        self._pre_buffer: deque[np.ndarray] = deque(maxlen=max(1, pre_speech_chunks))
        self._onset_chunks: list[np.ndarray] = []
        self._active_chunks: list[np.ndarray] = []
        self._active_samples: int = 0
        self._voiced_samples: int = 0
        self._voiced_rms_sum: float = 0.0
        self._voiced_chunk_count: int = 0
        self._silence_samples: int = 0
        self._speaking: bool = False
        self._stream: Optional[sd.InputStream] = None

    @property
    def noise_floor(self) -> float:
        return self._noise_floor

    @property
    def effective_threshold(self) -> float:
        if self.adaptive_vad and self._noise_floor > 0.0:
            return max(
                float(self.vad_threshold),
                (self._noise_floor * self.noise_floor_multiplier) + self.noise_floor_margin,
            )
        return float(self.vad_threshold)

    @property
    def silence_sec(self) -> float:
        return self._silence_sec

    @silence_sec.setter
    def silence_sec(self, value: float) -> None:
        self._silence_sec = max(0.05, float(value))
        self._hangover_samples = int(self.sample_rate * self._silence_sec)

    @property
    def max_utterance_sec(self) -> float:
        return self._max_utterance_sec

    @max_utterance_sec.setter
    def max_utterance_sec(self, value: float) -> None:
        self._max_utterance_sec = max(0.5, float(value))
        self._max_samples = int(self.sample_rate * self._max_utterance_sec)

    @property
    def min_speech_sec(self) -> float:
        return self._min_speech_sec

    @min_speech_sec.setter
    def min_speech_sec(self, value: float) -> None:
        self._min_speech_sec = max(0.0, float(value))
        self._min_speech_samples = int(self.sample_rate * self._min_speech_sec)

    def reset_voice_baseline(self) -> None:
        self._speech_rms_baseline = 0.0
        self._speech_utterance_count = 0
        self.last_utterance_rms = 0.0
        self.last_utterance_volume = "normal"

    def _emit_utterance(self) -> None:
        if not self._active_chunks:
            return
        voiced_ok = self._voiced_samples >= self._min_speech_samples
        audio = np.concatenate(self._active_chunks).astype(np.float32, copy=False) if voiced_ok else None
        avg_voiced_rms = (
            self._voiced_rms_sum / float(self._voiced_chunk_count)
            if self._voiced_chunk_count > 0
            else 0.0
        )
        self._active_chunks.clear()
        self._active_samples = 0
        self._voiced_samples = 0
        self._voiced_rms_sum = 0.0
        self._voiced_chunk_count = 0
        self._silence_samples = 0
        self._turn_extensions = 0
        self._speaking = False
        self.is_speaking = False
        if voiced_ok and audio is not None and audio.size > 0:
            vol = classify_voice_volume(
                avg_voiced_rms,
                baseline_rms=self._speech_rms_baseline,
                noise_floor=self._noise_floor,
            )
            self.last_utterance_rms = avg_voiced_rms
            self.last_utterance_volume = vol
            if avg_voiced_rms > 0.0:
                if self._speech_utterance_count == 0 or self._speech_rms_baseline <= 0.0:
                    self._speech_rms_baseline = avg_voiced_rms
                elif vol in ("normal", "loud", "whisper"):
                    self._speech_rms_baseline = (0.85 * self._speech_rms_baseline) + (0.15 * avg_voiced_rms)
                self._speech_utterance_count += 1
            if self.on_utterance is not None:
                self.on_utterance(audio)

    def _update_noise_floor(self, rms: float) -> None:
        if rms <= 0.0:
            return
        if self._noise_floor <= 0.0:
            self._noise_floor = rms
        elif rms < self._noise_floor:
            self._noise_floor = (0.80 * self._noise_floor) + (0.20 * rms)
        else:
            self._noise_floor = (0.92 * self._noise_floor) + (0.08 * rms)

    def process_chunk(self, chunk: np.ndarray) -> None:
        if self.preview_mode and self._preview_deadline > 0.0 and time.monotonic() >= self._preview_deadline:
            self.stop_preview()
            return
        if self.muted:
            self.last_rms = 0.0
            self.is_speaking = False
            return
        mono = np.asarray(chunk, dtype=np.float32).reshape(-1)
        rms = compute_vad_rms(mono, sample_rate=self.sample_rate, highpass_hz=self.highpass_hz)
        self.last_rms = rms
        thr = self.effective_threshold

        if self.preview_mode:
            self.is_speaking = rms >= thr
            if not self.is_speaking:
                self._update_noise_floor(rms)
            return

        if not self._speaking:
            if rms >= thr:
                self._onset_chunks.append(mono.copy())
                if len(self._onset_chunks) >= self.min_trigger_chunks:
                    self._speaking = True
                    self.is_speaking = True
                    if self.on_speech_start is not None:
                        try:
                            self.on_speech_start()
                        except Exception:
                            pass
                    self._active_chunks.extend(self._pre_buffer)
                    self._pre_buffer.clear()
                    self._active_chunks.extend(self._onset_chunks)
                    self._voiced_samples = sum(c.size for c in self._onset_chunks)
                    self._voiced_rms_sum = rms * float(len(self._onset_chunks))
                    self._voiced_chunk_count = len(self._onset_chunks)
                    self._onset_chunks.clear()
                    self._active_samples = sum(c.size for c in self._active_chunks)
                    self._silence_samples = 0
                else:
                    self.is_speaking = False
            else:
                if self._onset_chunks:
                    self._pre_buffer.extend(self._onset_chunks)
                    self._onset_chunks.clear()
                self._pre_buffer.append(mono.copy())
                self.is_speaking = False
                self._update_noise_floor(rms)
            return

        self.is_speaking = True
        self._active_chunks.append(mono.copy())
        self._active_samples += mono.size

        if rms >= thr:
            self._silence_samples = 0
            self._voiced_samples += mono.size
            self._voiced_rms_sum += rms
            self._voiced_chunk_count += 1
        else:
            self._silence_samples += mono.size

        if self._active_samples >= self._max_samples:
            self._emit_utterance()
        elif self._silence_samples >= self._hangover_samples:
            if (
                self.turn_endpoint_checker is not None
                and self._turn_extensions < 2
                and self._active_chunks
            ):
                try:
                    preview_audio = np.concatenate(self._active_chunks).astype(np.float32, copy=False)
                    if not self.turn_endpoint_checker(preview_audio):
                        self._turn_extensions += 1
                        self._silence_samples = max(0, self._hangover_samples - int(self.sample_rate * 0.4))
                        return
                except Exception:
                    pass
            self._emit_utterance()

    def _sd_callback(self, indata: np.ndarray, _frames: int, _time_info: Any, status: Any) -> None:
        if status:
            logger.debug("sounddevice status: %s", status)
        self.process_chunk(indata[:, 0] if indata.ndim > 1 else indata)

    def _start_stream(self) -> None:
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

    def _stop_stream(self) -> None:
        if self._stream is not None:
            try:
                self._stream.stop()
                self._stream.close()
            except Exception:
                pass
            self._stream = None

    def touch_preview(self, ttl_sec: float = 10.0) -> None:
        """Keep mic stream alive briefly for Settings/Dashboard level testing without emitting utterances."""
        self.preview_mode = True
        self._preview_deadline = time.monotonic() + max(1.0, float(ttl_sec))
        if self._stream is None:
            try:
                self._start_stream()
            except Exception as exc:
                logger.debug("Mic preview start failed: %s", exc)

    def stop_preview(self) -> None:
        if not self.preview_mode:
            return
        self.preview_mode = False
        self._preview_deadline = 0.0
        self.last_rms = 0.0
        self.is_speaking = False
        self._stop_stream()

    def enter_live_mode(self) -> None:
        """Transition seamlessly from preview mode to live utterance capture without closing the stream."""
        self.preview_mode = False
        self._preview_deadline = 0.0
        if self._stream is None:
            self._start_stream()

    def start(self) -> None:
        self.preview_mode = False
        self._preview_deadline = 0.0
        self._start_stream()

    def restart_if_needed(self, new_device: Optional[int]) -> None:
        if new_device == self.device:
            return
        self.device = new_device
        self._noise_floor = 0.0
        self.reset_voice_baseline()
        if self._stream is not None:
            self._stop_stream()
            try:
                self._start_stream()
            except Exception as exc:
                logger.warning("Audio restart on device %s failed: %s", new_device, exc)

    def stop(self) -> None:
        self.preview_mode = False
        self._preview_deadline = 0.0
        self.last_rms = 0.0
        self.is_speaking = False
        self._stop_stream()
