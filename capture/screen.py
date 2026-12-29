from __future__ import annotations

import io
import logging
from typing import Any, Callable, Optional

import mss
import numpy as np
from PIL import Image

logger = logging.getLogger(__name__)


class ScreenCapturer:
    """Zero-leak screen capturer reusing one mss.mss() context with 64x36 frame-diff."""

    def __init__(
        self,
        mss_factory: Optional[Callable[[], Any]] = None,
        diff_threshold: float = 0.018,
        target_size: tuple[int, int] = (1024, 576),
        jpeg_quality: int = 55,
    ) -> None:
        self._mss_factory = mss_factory or mss.mss
        self._sct: Any = None
        self._prev_thumb: Optional[np.ndarray] = None
        self.diff_threshold = diff_threshold
        self.target_size = target_size
        self.jpeg_quality = jpeg_quality

    def _ensure_sct(self) -> Any:
        if self._sct is None:
            self._sct = self._mss_factory()
        return self._sct

    def list_monitors(self) -> list[dict[str, Any]]:
        sct = self._ensure_sct()
        monitors = []
        for idx, m in enumerate(sct.monitors):
            if idx == 0:
                continue
            monitors.append(
                {
                    "index": idx,
                    "name": f"Monitor {idx} ({m['width']}x{m['height']})",
                    "width": m["width"],
                    "height": m["height"],
                }
            )
        return monitors

    def capture_if_changed(
        self,
        monitor_index: int = 1,
        force: bool = False,
    ) -> tuple[Optional[bytes], bool]:
        """Capture monitor, check 64x36 grayscale diff, and encode 1024x576 JPEG if changed."""
        sct = self._ensure_sct()
        monitors = sct.monitors
        idx = monitor_index if 0 < monitor_index < len(monitors) else (1 if len(monitors) > 1 else 0)
        shot = sct.grab(monitors[idx])

        w, h = shot.size
        bgra = np.frombuffer(shot.bgra, dtype=np.uint8).reshape((h, w, 4))

        # Fast strided 64x36 grayscale thumbnail via integer luminance (0..255)
        step_y = max(1, h // 36)
        step_x = max(1, w // 64)
        sample = bgra[::step_y, ::step_x, :3][:36, :64]
        gray = (
            (
                sample[:, :, 0].astype(np.int16) * 29
                + sample[:, :, 1].astype(np.int16) * 150
                + sample[:, :, 2].astype(np.int16) * 77
            )
            >> 8
        )

        if not force and self._prev_thumb is not None and self._prev_thumb.shape == gray.shape:
            diff = float(np.abs(gray - self._prev_thumb).mean()) / 255.0
            if diff < self.diff_threshold:
                return None, True

        self._prev_thumb = gray

        # Convert BGRA -> RGB and resize to 1024x576 JPEG (quality=55)
        rgb = bgra[:, :, [2, 1, 0]]
        img = Image.fromarray(rgb, mode="RGB")
        if img.size != self.target_size:
            img = img.resize(self.target_size, Image.Resampling.BILINEAR)

        buf = io.BytesIO()
        img.save(buf, format="JPEG", quality=self.jpeg_quality, optimize=False)
        return buf.getvalue(), False

    def close(self) -> None:
        if self._sct is not None:
            try:
                self._sct.close()
            except Exception:
                pass
            self._sct = None
