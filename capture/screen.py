from __future__ import annotations

import ctypes
import io
import logging
import math
import sys
from typing import Any, Callable, Optional

import mss
import numpy as np
from PIL import Image, ImageDraw

from config import (
    DEFAULT_CAPTURE_JPEG_QUALITY,
    DEFAULT_CAPTURE_RESOLUTION,
    DEFAULT_FRAME_DIFF_THRESHOLD,
)

logger = logging.getLogger(__name__)

_FAST_DIFF_W = 64
_FAST_DIFF_H = 36
_GDI_SRCCOPY = 0x00CC0020
_GDI_COLORONCOLOR = 3
_GDI_DIB_RGB_COLORS = 0


class _Win32FastDiff:
    """Dedicated Win32 GDI 64x36 StretchBlt sampler reusing mss's source HDC without mutating mss."""

    def __init__(self, srcdc: int) -> None:
        from ctypes import wintypes

        class _BITMAPINFOHEADER(ctypes.Structure):
            _fields_ = [
                ("biSize", wintypes.DWORD),
                ("biWidth", wintypes.LONG),
                ("biHeight", wintypes.LONG),
                ("biPlanes", wintypes.WORD),
                ("biBitCount", wintypes.WORD),
                ("biCompression", wintypes.DWORD),
                ("biSizeImage", wintypes.DWORD),
                ("biXPelsPerMeter", wintypes.LONG),
                ("biYPelsPerMeter", wintypes.LONG),
                ("biClrUsed", wintypes.DWORD),
                ("biClrImportant", wintypes.DWORD),
            ]

        class _BITMAPINFO(ctypes.Structure):
            _fields_ = [("bmiHeader", _BITMAPINFOHEADER), ("bmiColors", wintypes.DWORD * 3)]

        gdi = ctypes.WinDLL("gdi32")
        gdi.CreateCompatibleDC.argtypes = [wintypes.HDC]
        gdi.CreateCompatibleDC.restype = wintypes.HDC
        gdi.CreateDIBSection.argtypes = [
            wintypes.HDC,
            ctypes.c_void_p,
            wintypes.UINT,
            ctypes.POINTER(ctypes.c_void_p),
            wintypes.HANDLE,
            wintypes.DWORD,
        ]
        gdi.CreateDIBSection.restype = wintypes.HBITMAP
        gdi.SelectObject.argtypes = [wintypes.HDC, wintypes.HGDIOBJ]
        gdi.SelectObject.restype = wintypes.HGDIOBJ
        gdi.SetStretchBltMode.argtypes = [wintypes.HDC, ctypes.c_int]
        gdi.SetStretchBltMode.restype = ctypes.c_int
        gdi.StretchBlt.argtypes = [
            wintypes.HDC,
            ctypes.c_int,
            ctypes.c_int,
            ctypes.c_int,
            ctypes.c_int,
            wintypes.HDC,
            ctypes.c_int,
            ctypes.c_int,
            ctypes.c_int,
            ctypes.c_int,
            wintypes.DWORD,
        ]
        gdi.StretchBlt.restype = wintypes.BOOL
        gdi.GdiFlush.argtypes = []
        gdi.GdiFlush.restype = wintypes.BOOL
        gdi.DeleteObject.argtypes = [wintypes.HGDIOBJ]
        gdi.DeleteObject.restype = wintypes.BOOL
        gdi.DeleteDC.argtypes = [wintypes.HDC]
        gdi.DeleteDC.restype = wintypes.BOOL

        self._gdi = gdi
        self._srcdc = srcdc
        self._memdc = gdi.CreateCompatibleDC(srcdc)
        if not self._memdc:
            raise OSError("CreateCompatibleDC failed")

        bmi = _BITMAPINFO()
        bmi.bmiHeader.biSize = ctypes.sizeof(_BITMAPINFOHEADER)
        bmi.bmiHeader.biWidth = _FAST_DIFF_W
        bmi.bmiHeader.biHeight = -_FAST_DIFF_H  # Negative for top-down DIB
        bmi.bmiHeader.biPlanes = 1
        bmi.bmiHeader.biBitCount = 32

        self._dib_bits = ctypes.c_void_p()
        self._dib = gdi.CreateDIBSection(
            self._memdc,
            ctypes.byref(bmi),
            _GDI_DIB_RGB_COLORS,
            ctypes.byref(self._dib_bits),
            None,
            0,
        )
        if not self._dib or not self._dib_bits.value:
            self.close()
            raise OSError("CreateDIBSection failed")

        self._old_obj = gdi.SelectObject(self._memdc, self._dib)
        gdi.SetStretchBltMode(self._memdc, _GDI_COLORONCOLOR)
        self._c_buf = (ctypes.c_uint8 * (_FAST_DIFF_W * _FAST_DIFF_H * 4)).from_address(self._dib_bits.value)
        self._thumb_view: Optional[np.ndarray] = np.ctypeslib.as_array(self._c_buf).reshape(
            (_FAST_DIFF_H, _FAST_DIFF_W, 4)
        )[:, :, :3]

    def grab_thumb(self, monitor: dict[str, Any]) -> Optional[np.ndarray]:
        if not self._memdc or self._thumb_view is None:
            return None
        ok = self._gdi.StretchBlt(
            self._memdc,
            0,
            0,
            _FAST_DIFF_W,
            _FAST_DIFF_H,
            self._srcdc,
            int(monitor["left"]),
            int(monitor["top"]),
            int(monitor["width"]),
            int(monitor["height"]),
            _GDI_SRCCOPY,
        )
        if not ok:
            return None
        self._gdi.GdiFlush()
        return self._thumb_view

    def close(self) -> None:
        if getattr(self, "_memdc", None) and getattr(self, "_old_obj", None):
            try:
                self._gdi.SelectObject(self._memdc, self._old_obj)
            except Exception:
                pass
            self._old_obj = None
        if getattr(self, "_dib", None):
            try:
                self._gdi.DeleteObject(self._dib)
            except Exception:
                pass
            self._dib = None
        if getattr(self, "_memdc", None):
            try:
                self._gdi.DeleteDC(self._memdc)
            except Exception:
                pass
            self._memdc = None
        self._c_buf = None
        self._thumb_view = None

CAPTURE_RESOLUTION_PRESETS: dict[str, tuple[int, int]] = {
    "960x540": (960, 540),
    "1024x576": (1024, 576),
    "1280x720": (1280, 720),
    "1600x900": (1600, 900),
}


def resolve_capture_size(preset: str) -> tuple[int, int]:
    default_size = CAPTURE_RESOLUTION_PRESETS[DEFAULT_CAPTURE_RESOLUTION]
    return CAPTURE_RESOLUTION_PRESETS.get(str(preset).strip(), default_size)


def classify_screen_activity(
    px_diff: np.ndarray,
    diff_thr: float,
    tile_thr: float,
) -> str:
    """Classify 36x64 px_diff into static | typing | scrolling | scene_change | active."""
    if px_diff.size == 0:
        return "static"
    global_diff = float(px_diff.sum()) / (px_diff.size * 255.0)
    if global_diff >= max(0.18, diff_thr * 8.0):
        return "scene_change"

    if px_diff.shape == (_FAST_DIFF_H, _FAST_DIFF_W):
        tile_means = px_diff.reshape(4, 9, 4, 16).sum(axis=(1, 3)) / (144.0 * 255.0)
        active_tiles = int(np.sum(tile_means >= tile_thr))
        if global_diff < diff_thr and active_tiles == 0:
            return "static"
        if active_tiles <= 2 and global_diff < max(diff_thr * 2.5, 0.04):
            return "typing"
        top_row_mean = float(np.mean(tile_means[0, :]))
        body_active = int(np.sum(tile_means[1:, :] >= tile_thr))
        if top_row_mean < tile_thr and body_active >= 4:
            return "scrolling"
        return "active"

    return "static" if global_diff < diff_thr else "active"


def widget_layout_to_rects(layout: Any, width: int, height: int) -> list[tuple[int, int, int, int]]:
    """Convert WidgetLayout percentage/pixel positions into clamped (x1, y1, x2, y2) monitor rects."""
    if layout is None or width <= 0 or height <= 0:
        return []
    rects: list[tuple[int, int, int, int]] = []
    for name in ("chat", "stats", "donation", "challenge", "poll"):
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
        diff_threshold: float = DEFAULT_FRAME_DIFF_THRESHOLD,
        target_size: tuple[int, int] = CAPTURE_RESOLUTION_PRESETS[DEFAULT_CAPTURE_RESOLUTION],
        jpeg_quality: int = DEFAULT_CAPTURE_JPEG_QUALITY,
        zone_threshold_multiplier: float = 2.0,
        overlay_mask_provider: Optional[Callable[[int, int], list[tuple[int, int, int, int]]]] = None,
    ) -> None:
        self._mss_factory = mss_factory or mss.MSS
        self._sct: Any = None
        self._prev_thumb: Optional[np.ndarray] = None
        self._prev_mon: Optional[int] = None
        self._fast_diff: Optional[Any] = None
        self._fast_diff_disabled: bool = False
        self._prev_fast_thumb: Optional[np.ndarray] = None
        self._prev_fast_mon: Optional[int] = None
        self._diff_buf: Optional[np.ndarray] = None
        self._max_buf: Optional[np.ndarray] = None
        self.diff_threshold = diff_threshold
        self.target_size = target_size
        self.jpeg_quality = jpeg_quality
        self.zone_threshold_multiplier = zone_threshold_multiplier
        self.overlay_mask_provider = overlay_mask_provider
        self.last_activity: str = "static"

    def reset_diff_cache(self) -> None:
        self._prev_thumb = None
        self._prev_mon = None
        self._prev_fast_thumb = None
        self._prev_fast_mon = None

    def _ensure_sct(self) -> Any:
        if self._sct is None:
            self._sct = self._mss_factory()
        return self._sct

    def _ensure_fast_diff(self, sct: Any) -> Optional[Any]:
        if self._fast_diff is not None:
            return self._fast_diff
        if self._fast_diff_disabled or sys.platform != "win32" or self._mss_factory is not mss.MSS:
            self._fast_diff_disabled = True
            return None
        impl = getattr(sct, "_impl", None)
        if impl is None or getattr(impl, "with_cursor", False):
            self._fast_diff_disabled = True
            return None
        raw_srcdc = getattr(impl, "_srcdc", None)
        if isinstance(raw_srcdc, ctypes.c_void_p):
            srcdc = int(raw_srcdc.value or 0)
        elif isinstance(raw_srcdc, int) and not isinstance(raw_srcdc, bool):
            srcdc = raw_srcdc
        else:
            srcdc = 0
        if not srcdc:
            self._fast_diff_disabled = True
            return None
        try:
            self._fast_diff = _Win32FastDiff(srcdc)
        except Exception as exc:
            logger.debug("Win32 fast-diff disabled, using sct.grab fallback: %s", exc)
            self._fast_diff_disabled = True
            return None
        return self._fast_diff

    def _compute_diff_skipped(
        self,
        thumb_view: np.ndarray,
        prev_thumb: np.ndarray,
        w: int,
        h: int,
        mask_rects: Optional[list[tuple[int, int, int, int]]],
    ) -> bool:
        th, tw, _ = thumb_view.shape
        if self._diff_buf is None or self._diff_buf.shape != thumb_view.shape:
            self._diff_buf = np.empty(thumb_view.shape, dtype=np.int16)
            self._max_buf = np.empty((th, tw), dtype=np.int16)
        diff_buf = self._diff_buf
        max_buf = self._max_buf
        np.subtract(thumb_view, prev_thumb, out=diff_buf, dtype=np.int16)
        np.abs(diff_buf, out=diff_buf)
        px_diff = np.max(diff_buf, axis=2, out=max_buf)

        diff_thr = self.diff_threshold
        keep_mask = None
        if mask_rects and w > 0 and h > 0:
            km = np.ones((th, tw), dtype=bool)
            for x1, y1, x2, y2 in mask_rects:
                tx1 = max(0, int(x1 * tw // w))
                ty1 = max(0, int(y1 * th // h))
                tx2 = min(tw, math.ceil(x2 * tw / w))
                ty2 = min(th, math.ceil(y2 * th / h))
                km[ty1:ty2, tx1:tx2] = False
            if np.any(km):
                keep_mask = km

        if keep_mask is not None:
            masked_vals = px_diff[keep_mask]
            global_diff = float(masked_vals.sum()) / (masked_vals.size * 255.0)
            if global_diff < diff_thr:
                if th == _FAST_DIFF_H and tw == _FAST_DIFF_W:
                    masked_diff = np.where(keep_mask, px_diff, 0)
                    tile_sums = masked_diff.reshape(4, 9, 4, 16).sum(axis=(1, 3))
                    tile_counts = keep_mask.reshape(4, 9, 4, 16).sum(axis=(1, 3))
                    max_zone_diff = float(np.max(np.where(tile_counts > 0, tile_sums / np.maximum(1, tile_counts), 0.0))) / 255.0
                else:
                    max_zone_diff = global_diff
                if max_zone_diff < (diff_thr * self.zone_threshold_multiplier):
                    self.last_activity = "static"
                    return True
        else:
            global_diff = float(px_diff.sum()) / (px_diff.size * 255.0)
            if global_diff < diff_thr:
                if th == _FAST_DIFF_H and tw == _FAST_DIFF_W:
                    max_zone_diff = float(px_diff.reshape(4, 9, 4, 16).sum(axis=(1, 3)).max()) / (144 * 255.0)
                else:
                    max_zone_diff = global_diff
                if max_zone_diff < (diff_thr * self.zone_threshold_multiplier):
                    self.last_activity = "static"
                    return True
        self.last_activity = classify_screen_activity(px_diff, diff_thr, diff_thr * self.zone_threshold_multiplier)
        return False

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
        mon = monitors[idx]

        mask_provider = self.overlay_mask_provider
        mask_rects: Optional[list[tuple[int, int, int, int]]] = None
        fast = self._ensure_fast_diff(sct)
        cur_fast: Optional[np.ndarray] = None
        if fast is not None and not force and self._prev_fast_thumb is not None and self._prev_fast_mon == idx:
            cur_fast = fast.grab_thumb(mon)
            if cur_fast is not None and cur_fast.shape == self._prev_fast_thumb.shape:
                mon_w = int(mon.get("width", 0))
                mon_h = int(mon.get("height", 0))
                mask_rects = mask_provider(mon_w, mon_h) if mask_provider is not None else None
                if self._compute_diff_skipped(cur_fast, self._prev_fast_thumb, mon_w, mon_h, mask_rects):
                    return None, True

        shot = sct.grab(mon)
        w, h = shot.size
        raw_buf = getattr(shot, "raw", None)
        if raw_buf is None:
            raw_buf = shot.bgra
        bgra = np.frombuffer(raw_buf, dtype=np.uint8).reshape((h, w, 4))

        # Fast strided 64x36 BGR color thumbnail view (zero-copy until frame is accepted)
        step_y = max(1, h // _FAST_DIFF_H)
        step_x = max(1, w // _FAST_DIFF_W)
        thumb_view = bgra[::step_y, ::step_x, :3][:_FAST_DIFF_H, :_FAST_DIFF_W]

        if mask_rects is None and mask_provider is not None:
            mask_rects = mask_provider(w, h)

        prev_thumb = self._prev_thumb
        if fast is None and not force and prev_thumb is not None and prev_thumb.shape == thumb_view.shape and self._prev_mon == idx:
            if self._compute_diff_skipped(thumb_view, prev_thumb, w, h, mask_rects):
                return None, True

        self._prev_thumb = np.array(thumb_view, copy=True)
        self._prev_mon = idx
        if fast is not None:
            if cur_fast is None:
                cur_fast = fast.grab_thumb(mon)
            if cur_fast is not None:
                self._prev_fast_thumb = np.array(cur_fast, copy=True)
                self._prev_fast_mon = idx
            else:
                self._prev_fast_thumb = None
                self._prev_fast_mon = None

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
        if self._fast_diff is not None:
            try:
                self._fast_diff.close()
            except Exception:
                pass
            self._fast_diff = None
        self._fast_diff_disabled = False
        if self._sct is not None:
            try:
                self._sct.close()
            except Exception:
                pass
            self._sct = None
