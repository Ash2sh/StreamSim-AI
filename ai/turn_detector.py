from __future__ import annotations

from functools import lru_cache
import logging
import re
from pathlib import Path
from typing import Any, Optional

import numpy as np

logger = logging.getLogger(__name__)

SMART_TURN_REPO_ID = "pipecat-ai/smart-turn-v3"
SMART_TURN_FILENAME = "smart-turn-v3.2-cpu.onnx"
SMART_TURN_SAMPLE_RATE = 16000
SMART_TURN_MAX_SECONDS = 8
SMART_TURN_MAX_SAMPLES = SMART_TURN_SAMPLE_RATE * SMART_TURN_MAX_SECONDS
SMART_TURN_N_FFT = 400
SMART_TURN_HOP_LENGTH = 160
SMART_TURN_N_MELS = 80
SMART_TURN_FRAMES = 800

_INCOMPLETE_TRAILING_RE = re.compile(
    r"(?:"
    r"(?:,|;|:|\.\.\.)\s*$"
    r"|"
    r"\b(?:and|but|or|so|because|if|that|when|while|then|though|unless|until|like|um|uh)\s*$"
    r"|"
    r"(?:^|\s)(?:и|но|а|или|что|чтобы|потому|если|когда|пока|хотя|короче|типа|ну|вот|кстати|вообще)\s*$"
    r")",
    re.IGNORECASE,
)


@lru_cache(maxsize=1)
def _whisper_mel_filters() -> np.ndarray:
    """Slaney 80-bin mel filterbank (80, 201) matching OpenAI Whisper / WhisperFeatureExtractor."""
    fftfreqs = np.fft.rfftfreq(n=SMART_TURN_N_FFT, d=1.0 / float(SMART_TURN_SAMPLE_RATE))
    mels = np.linspace(0.0, 45.245640471924965, SMART_TURN_N_MELS + 2)
    f_sp = 200.0 / 3.0
    freqs = f_sp * mels
    min_log_hz = 1000.0
    min_log_mel = min_log_hz / f_sp
    logstep = np.log(6.4) / 27.0
    log_mask = mels >= min_log_mel
    freqs[log_mask] = min_log_hz * np.exp(logstep * (mels[log_mask] - min_log_mel))

    fdiff = np.diff(freqs)
    ramps = freqs.reshape(-1, 1) - fftfreqs.reshape(1, -1)
    lower = -ramps[:-2] / np.expand_dims(fdiff[:-1], axis=1)
    upper = ramps[2:] / np.expand_dims(fdiff[1:], axis=1)
    weights = np.maximum(0.0, np.minimum(lower, upper))
    enorm = 2.0 / (freqs[2 : SMART_TURN_N_MELS + 2] - freqs[:SMART_TURN_N_MELS])
    weights *= np.expand_dims(enorm, axis=1)
    return weights.astype(np.float32)


@lru_cache(maxsize=1)
def _hann_window() -> np.ndarray:
    return np.hanning(SMART_TURN_N_FFT + 1)[:-1].astype(np.float32)


def extract_whisper_log_mel(audio: np.ndarray, sample_rate: int = SMART_TURN_SAMPLE_RATE) -> np.ndarray:
    """Compute [1, 80, 800] float32 Whisper log-mel features (left-padded, 8s @ 16kHz)."""
    wav = np.asarray(audio, dtype=np.float32).reshape(-1)
    if wav.size == 0:
        wav = np.zeros(SMART_TURN_MAX_SAMPLES, dtype=np.float32)
    elif sample_rate != SMART_TURN_SAMPLE_RATE and sample_rate > 0:
        target_len = max(1, int(round(wav.size * (float(SMART_TURN_SAMPLE_RATE) / float(sample_rate)))))
        src_x = np.linspace(0.0, 1.0, num=wav.size, endpoint=False)
        dst_x = np.linspace(0.0, 1.0, num=target_len, endpoint=False)
        wav = np.interp(dst_x, src_x, wav).astype(np.float32)

    if wav.size > SMART_TURN_MAX_SAMPLES:
        wav = wav[-SMART_TURN_MAX_SAMPLES:]
    elif wav.size < SMART_TURN_MAX_SAMPLES:
        # Left-pad with zeros so the latest spoken audio ends at frame 800
        wav = np.pad(wav, (SMART_TURN_MAX_SAMPLES - wav.size, 0), mode="constant")

    pad_amt = SMART_TURN_N_FFT // 2
    padded = np.pad(wav, (pad_amt, pad_amt), mode="reflect")
    n_frames = 1 + (padded.size - SMART_TURN_N_FFT) // SMART_TURN_HOP_LENGTH
    frames = np.lib.stride_tricks.as_strided(
        padded,
        shape=(n_frames, SMART_TURN_N_FFT),
        strides=(SMART_TURN_HOP_LENGTH * padded.strides[0], padded.strides[0]),
    )
    stft = np.fft.rfft(frames * _hann_window(), n=SMART_TURN_N_FFT, axis=-1).T
    magnitudes = np.abs(stft[:, :SMART_TURN_FRAMES]) ** 2
    mel_spec = _whisper_mel_filters() @ magnitudes

    log_spec = np.log10(np.clip(mel_spec, a_min=1e-10, a_max=None))
    log_spec = np.maximum(log_spec, log_spec.max() - 8.0)
    log_spec = (log_spec + 4.0) / 4.0
    return log_spec[np.newaxis, :, :].astype(np.float32, copy=False)


class TurnDetector:
    """Lightweight turn-completion detector with ONNX Runtime Smart Turn v3 & heuristic fallback."""

    def __init__(
        self,
        onnx_model_path: Optional[str | Path] = None,
        threshold: float = 0.5,
        session: Optional[Any] = None,
        enabled: bool = True,
    ) -> None:
        self.threshold = float(threshold)
        self.enabled = bool(enabled)
        self._model_path: Optional[str] = str(onnx_model_path) if onnx_model_path else None
        self._session = session if self.enabled else None
        self._input_name: Optional[str] = None
        self.last_prob: Optional[float] = None
        self.last_complete: Optional[bool] = None

        if self._session is not None:
            self._init_input_name()
            logger.info("[TURN] mode=onnx model=injected-session threshold=%.2f", self.threshold)
        elif self.enabled and onnx_model_path:
            self._try_load_onnx(Path(onnx_model_path))
        else:
            reason = "disabled" if not self.enabled else "model_not_installed"
            logger.info("[TURN] mode=heuristic reason=%s", reason)

    def _init_input_name(self) -> None:
        try:
            inputs = self._session.get_inputs()
            if inputs:
                self._input_name = getattr(inputs[0], "name", None) or "input_features"
        except Exception:
            self._input_name = "input_features"

    def _try_load_onnx(self, path: Path) -> None:
        if not path.exists():
            logger.info("[TURN] mode=heuristic reason=missing_file path=%s", path)
            self._session = None
            return
        try:
            import onnxruntime as ort  # noqa: PLC0415

            opts = ort.SessionOptions()
            opts.intra_op_num_threads = 1
            opts.execution_mode = ort.ExecutionMode.ORT_SEQUENTIAL
            opts.graph_optimization_level = ort.GraphOptimizationLevel.ORT_ENABLE_ALL
            self._session = ort.InferenceSession(
                str(path),
                sess_options=opts,
                providers=["CPUExecutionProvider"],
            )
            self._model_path = str(path)
            self._init_input_name()
            logger.info("[TURN] mode=onnx model=%s threshold=%.2f", path.name, self.threshold)
        except Exception as exc:
            logger.warning("[TURN] mode=heuristic reason=onnx_load_failed error=%s", exc)
            self._session = None

    def reload(
        self,
        onnx_model_path: Optional[str | Path] = None,
        enabled: bool = True,
        threshold: Optional[float] = None,
    ) -> None:
        self.enabled = bool(enabled)
        if threshold is not None:
            self.threshold = float(threshold)
        if not self.enabled:
            self._session = None
            logger.info("[TURN] mode=heuristic reason=disabled")
            return
        target = onnx_model_path or self._model_path
        if target:
            self._try_load_onnx(Path(target))
        else:
            self._session = None
            logger.info("[TURN] mode=heuristic reason=model_not_installed")

    def status_dict(self) -> dict[str, Any]:
        active_onnx = bool(self.enabled and self._session is not None)
        return {
            "mode": "onnx" if active_onnx else "heuristic",
            "enabled": self.enabled,
            "model": SMART_TURN_FILENAME,
            "model_path": self._model_path,
            "installed": bool(self._model_path and Path(self._model_path).exists()) or (self._session is not None),
            "threshold": round(self.threshold, 2),
            "last_prob": round(self.last_prob, 3) if self.last_prob is not None else None,
            "last_complete": self.last_complete,
        }

    def predict_audio_turn(self, audio: np.ndarray, sample_rate: int = SMART_TURN_SAMPLE_RATE) -> tuple[bool, float]:
        """Return (is_complete, probability) using ONNX [1, 80, 800] log-mel features when active."""
        if not self.enabled or self._session is None:
            return True, 1.0
        try:
            features = extract_whisper_log_mel(audio, sample_rate=sample_rate)
            inp = self._input_name or "input_features"
            outputs = self._session.run(None, {inp: features})
            raw_prob = float(np.asarray(outputs[0]).reshape(-1)[0])
            prob = max(0.0, min(1.0, raw_prob))
            is_complete = prob >= self.threshold
            self.last_prob = prob
            self.last_complete = is_complete
            logger.info("[TURN] decision=%s prob=%.3f mode=onnx", "complete" if is_complete else "hold", prob)
            return is_complete, prob
        except Exception as exc:
            logger.debug("TurnDetector ONNX inference failed, falling back to True: %s", exc)
            return True, 1.0

    def is_audio_turn_complete(self, audio: np.ndarray, sample_rate: int = SMART_TURN_SAMPLE_RATE) -> bool:
        """Return True if audio endpoint looks complete (uses ONNX session if loaded, else True)."""
        is_complete, _ = self.predict_audio_turn(audio, sample_rate=sample_rate)
        return is_complete

    def is_text_turn_complete(self, text: str, silence_sec: float = 0.8) -> bool:
        """Heuristic EN/RU check preventing premature cut-ins on trailing mid-sentence clauses."""
        clean = (text or "").strip()
        if not clean:
            return True
        if silence_sec >= 1.25:
            return True
        if clean.endswith((".", "!", "?")):
            return True
        if _INCOMPLETE_TRAILING_RE.search(clean):
            return False
        return True
