from __future__ import annotations

import logging
import re
from pathlib import Path
from typing import Any, Optional

import numpy as np

logger = logging.getLogger(__name__)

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


class TurnDetector:
    """Lightweight turn-completion detector with optional ONNX Runtime Smart Turn v3 support."""

    def __init__(
        self,
        onnx_model_path: Optional[str | Path] = None,
        threshold: float = 0.5,
        session: Optional[Any] = None,
    ) -> None:
        self.threshold = float(threshold)
        self._session = session
        self._input_name: Optional[str] = None
        if self._session is None and onnx_model_path:
            self._try_load_onnx(Path(onnx_model_path))
        elif self._session is not None:
            self._init_input_name()

    def _init_input_name(self) -> None:
        try:
            inputs = self._session.get_inputs()
            if inputs:
                self._input_name = getattr(inputs[0], "name", None) or "input_features"
        except Exception:
            self._input_name = "input_features"

    def _try_load_onnx(self, path: Path) -> None:
        if not path.exists():
            return
        try:
            import onnxruntime as ort  # noqa: PLC0415

            self._session = ort.InferenceSession(str(path), providers=["CPUExecutionProvider"])
            self._init_input_name()
        except Exception as exc:
            logger.debug("Optional TurnDetector ONNX load skipped (%s): %s", path, exc)
            self._session = None

    def is_audio_turn_complete(self, audio: np.ndarray, sample_rate: int = 16000) -> bool:
        """Return True if audio endpoint looks complete (uses ONNX session if loaded, else True)."""
        if self._session is None:
            return True
        try:
            arr = np.asarray(audio, dtype=np.float32).reshape(1, -1)
            inp = self._input_name or "input_features"
            outputs = self._session.run(None, {inp: arr})
            prob = float(np.asarray(outputs[0]).reshape(-1)[0])
            return prob >= self.threshold
        except Exception as exc:
            logger.debug("TurnDetector ONNX inference failed, falling back to True: %s", exc)
            return True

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
