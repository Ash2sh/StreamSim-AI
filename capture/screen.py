from __future__ import annotations

import io
import logging
from typing import Any, Callable, Optional

import mss
import numpy as np
from PIL import Image, ImageDraw

logger = logging.getLogger(__name__)

CAPTURE_RESOLUTION_PRESETS: dict[str, tuple[int, int]] = {
    "960x540": (960, 540),
    "1024x576": (1024, 576),
    "1280x720": (1280, 720),
    "1600x900": (1600, 900),
}


def resolve_capture_size(preset: str) -> tuple[int, int]:
    return CAPTURE_RESOLUTION_PRESETS.get(str(preset).strip(), (1280, 720))


def widget_layout_to_rects(layout: Any, width: int, height: int) -> list[tuple[int, int, int, int]]:
    """Convert WidgetLayout percentage/pixel positions into clamped (x1, y1, x2, y2) monitor rects."""
    if layout is None or width <= 0 or height <= 0:
        return []
    rects: list[tuple[int, int, int, int]] = []
    for name in ("chat", "stats", "donation", "challenge"):
        wrect = getattr(layout, name, None)
        if wrect is None:
            continue
        x1 = max(0, min(width, int(round(float(wrect.left_pct) * 0.01 * width))))
        y1 = max(0, min(height, int(round(float(wrect.top_pct) * 0.01 * height))))
        x2 = max(x1, min(width, x1 + int(wrect.width)))
        y2 = max(y1, min(height, y1 + int(wrect.height)))
        if x2 > x1 and y2 > y1:
            rects.append((x1, y1, x2, y2))
    return rects


class ScreenCapturer:
    """Zero-leak screen capturer reusing one mss.mss() context with zonal color-aware frame-diff."""

    def __init__(
        self,
        mss_factory: Optional[Callable[[], Any]] = None,
        diff_threshold: float = 0.018,
        target_size: tuple[int, int] = (1280, 720),
        jpeg_quality: int = 72,
        zone_threshold_multiplier: float = 2.0,
        overlay_mask_provider: Optional[Callable[[int, int], list[tuple[int, int, int, int]]]] = None,
    ) -> None:
        self._mss_factory = mss_factory or mss.mss
        self._sct: Any = None
        self._prev_thumb: Optional[np.ndarray] = None
        self.diff_threshold = diff_threshold
        self.target_size = target_size
        self.jpeg_quality = jpeg_quality
        self.zone_threshold_multiplier = zone_threshold_multiplier
        self.overlay_mask_provider = overlay_mask_provider

    def reset_diff_cache(self) -> None:
        self._prev_thumb = None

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
        """Capture monitor, check zonal color-aware 64x36 diff, and encode JPEG if changed."""
        sct = self._ensure_sct()
        monitors = sct.monitors
        idx = monitor_index if 0 < monitor_index < len(monitors) else (1 if len(monitors) > 1 else 0)
        shot = sct.grab(monitors[idx])

        w, h = shot.size
        raw_buf = getattr(shot, "raw", None)
        if raw_buf is None:
            raw_buf = shot.bgra
        bgra = np.frombuffer(raw_buf, dtype=np.uint8).reshape((h, w, 4))

        # Fast strided 64x36 BGR color thumbnail (single int16 slice)
        step_y = max(1, h // 36)
        step_x = max(1, w // 64)
        thumb = bgra[::step_y, ::step_x, :3][:36, :64].astype(np.int16)
        th, tw, _ = thumb.shape

        mask_rects = self.overlay_mask_provider(w, h) if self.overlay_mask_provider is not None else []
        if mask_rects:
            keep_mask = np.ones((th, tw), dtype=bool)
            for x1, y1, x2, y2 in mask_rects:
                tx1 = max(0, x1 // step_x)
                ty1 = max(0, y1 // step_y)
                tx2 = min(tw, (x2 + step_x - 1) // step_x)
                ty2 = min(th, (y2 + step_y - 1) // step_y)
                keep_mask[ty1:ty2, tx1:tx2] = False
        else:
            keep_mask = None

        if not force and self._prev_thumb is not None and self._prev_thumb.shape == thumb.shape:
            px_diff = np.abs(thumb - self._prev_thumb).max(axis=2)
            if keep_mask is not None and np.any(keep_mask):
                global_diff = float(px_diff[keep_mask].mean()) / 255.0
                masked_diff = np.where(keep_mask, px_diff, 0)
                if th == 36 and tw == 64:
                    tile_sums = masked_diff.reshape(4, 9, 4, 16).sum(axis=(1, 3))
                    tile_counts = keep_mask.reshape(4, 9, 4, 16).sum(axis=(1, 3))
                    max_zone_diff = float(np.max(np.where(tile_counts > 0, tile_sums / np.maximum(1, tile_counts), 0.0))) / 255.0
                else:
                    max_zone_diff = global_diff
            else:
                global_diff = float(px_diff.mean()) / 255.0
                if th == 36 and tw == 64:
                    max_zone_diff = float(px_diff.reshape(4, 9, 4, 16).mean(axis=(1, 3)).max()) / 255.0
                else:
                    max_zone_diff = global_diff

            if global_diff < self.diff_threshold and max_zone_diff < (self.diff_threshold * self.zone_threshold_multiplier):
                return None, True

        self._prev_thumb = thumb

        # Convert BGRA -> RGB and resize with LANCZOS for crisp UI text/HUD
        rgb = bgra[:, :, [2, 1, 0]]
        img = Image.fromarray(rgb, mode="RGB")
        if img.size != self.target_size:
            img = img.resize(self.target_size, Image.Resampling.LANCZOS)

        if mask_rects:
            tw_out, th_out = self.target_size
            sx = tw_out / float(max(1, w))
            sy = th_out / float(max(1, h))
            draw = ImageDraw.Draw(img)
            for x1, y1, x2, y2 in mask_rects:
                draw.rectangle(
                    (int(x1 * sx), int(y1 * sy), int(x2 * sx), int(y2 * sy)),
                    fill=(14, 14, 16),
                )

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
