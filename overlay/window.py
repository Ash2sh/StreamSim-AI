from __future__ import annotations

import ctypes
import logging
import sys
from ctypes import wintypes
from typing import Any, Callable, Optional

from config import AppConfig, OverlayGeometry, save_config

logger = logging.getLogger(__name__)

GWL_EXSTYLE = -20
WS_EX_LAYERED = 0x00080000
WS_EX_TRANSPARENT = 0x00000020
WS_EX_TOPMOST = 0x00000008
WS_EX_TOOLWINDOW = 0x00000080

HWND_TOPMOST = -1
SWP_NOMOVE = 0x0002
SWP_NOSIZE = 0x0001
SWP_NOACTIVATE = 0x0010
SWP_FRAMECHANGED = 0x0020


def enable_dpi_awareness(user32: Any = None) -> bool:
    """Enable PER_MONITOR_AWARE_V2 (-4) before creating any GUI window."""
    if sys.platform != "win32" and user32 is None:
        return False
    try:
        u32 = user32 if user32 is not None else ctypes.windll.user32
        res = u32.SetProcessDpiAwarenessContext(-4)
        return bool(res)
    except Exception as exc:
        logger.debug("SetProcessDpiAwarenessContext(-4) fallback: %s", exc)
        try:
            u32 = user32 if user32 is not None else ctypes.windll.user32
            u32.SetProcessDPIAware()
            return True
        except Exception:
            return False


class Win32WindowHelper:
    """Applies recursive Win32 extended styles (click-through / topmost) to WebView2 HWNDs."""

    def __init__(
        self,
        get_ex_style: Optional[Callable[[int], int]] = None,
        set_ex_style: Optional[Callable[[int, int], Any]] = None,
        enum_children: Optional[Callable[[int], list[int]]] = None,
        set_topmost: Optional[Callable[[int], Any]] = None,
    ) -> None:
        self._get_ex_style = get_ex_style or self._win32_get_ex_style
        self._set_ex_style = set_ex_style or self._win32_set_ex_style
        self._enum_children = enum_children or self._win32_enum_children
        self._set_topmost = set_topmost or self._win32_set_topmost

    @staticmethod
    def _win32_get_ex_style(hwnd: int) -> int:
        return int(ctypes.windll.user32.GetWindowLongW(hwnd, GWL_EXSTYLE))

    @staticmethod
    def _win32_set_ex_style(hwnd: int, style: int) -> None:
        ctypes.windll.user32.SetWindowLongW(hwnd, GWL_EXSTYLE, style)

    @staticmethod
    def _win32_set_topmost(hwnd: int) -> None:
        ctypes.windll.user32.SetWindowPos(
            hwnd,
            HWND_TOPMOST,
            0,
            0,
            0,
            0,
            SWP_NOMOVE | SWP_NOSIZE | SWP_NOACTIVATE | SWP_FRAMECHANGED,
        )

    @staticmethod
    def _win32_enum_children(hwnd: int) -> list[int]:
        children: list[int] = []
        enum_proc_type = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)

        def _cb(child_hwnd: int, _lparam: int) -> bool:
            children.append(int(child_hwnd))
            return True

        cb = enum_proc_type(_cb)
        ctypes.windll.user32.EnumChildWindows(hwnd, cb, 0)
        return children

    def set_click_through(self, hwnd: int, enabled: bool) -> None:
        if not hwnd:
            return
        targets = [hwnd, *self._enum_children(hwnd)]
        base_flags = WS_EX_TOPMOST | WS_EX_LAYERED | WS_EX_TOOLWINDOW
        for target in targets:
            try:
                cur = self._get_ex_style(target)
                if enabled:
                    new_style = cur | base_flags | WS_EX_TRANSPARENT
                else:
                    new_style = (cur | base_flags) & ~WS_EX_TRANSPARENT
                self._set_ex_style(target, new_style)
            except Exception as exc:
                logger.debug("Failed updating HWND %s style: %s", target, exc)
        try:
            self._set_topmost(hwnd)
        except Exception as exc:
            logger.debug("Failed SetWindowPos on HWND %s: %s", hwnd, exc)


def find_hwnd_by_title(title: str) -> int:
    if sys.platform != "win32":
        return 0
    return int(ctypes.windll.user32.FindWindowW(None, title))


class OverlayController:
    """Manages overlay Edit/Click-Through state, panic visibility, and geometry persistence."""

    def __init__(
        self,
        config: AppConfig,
        win32: Optional[Win32WindowHelper] = None,
        on_mode_change: Optional[Callable[[dict[str, Any]], Any]] = None,
    ) -> None:
        self.config = config
        self.win32 = win32 or Win32WindowHelper()
        self.on_mode_change = on_mode_change
        self.window: Any = None
        self.hwnd: int = 0
        self.edit_mode: bool = False
        self.visible: bool = True

    def attach_window(self, window: Any, hwnd: int = 0) -> None:
        self.window = window
        self.hwnd = hwnd
        if self.hwnd:
            self.win32.set_click_through(self.hwnd, enabled=not self.edit_mode)

    def _persist_geometry(self) -> None:
        if self.window is None:
            return
        try:
            geom = OverlayGeometry(
                x=int(getattr(self.window, "x", self.config.overlay_geometry.x)),
                y=int(getattr(self.window, "y", self.config.overlay_geometry.y)),
                width=int(getattr(self.window, "width", self.config.overlay_geometry.width)),
                height=int(getattr(self.window, "height", self.config.overlay_geometry.height)),
                scale=self.config.overlay_geometry.scale,
                opacity=self.config.overlay_geometry.opacity,
            )
            self.config.overlay_geometry = geom
            save_config(self.config)
        except Exception as exc:
            logger.warning("Could not persist overlay geometry: %s", exc)

    def _notify(self) -> None:
        if self.on_mode_change is not None:
            self.on_mode_change(self.mode_payload())

    def mode_payload(self) -> dict[str, Any]:
        return {
            "edit_mode": self.edit_mode,
            "visible": self.visible,
            "scale": self.config.overlay_geometry.scale,
            "opacity": self.config.overlay_geometry.opacity,
        }

    def toggle_edit_mode(self) -> bool:
        self.edit_mode = not self.edit_mode
        if self.hwnd:
            self.win32.set_click_through(self.hwnd, enabled=not self.edit_mode)
        if not self.edit_mode:
            self._persist_geometry()
        self._notify()
        return self.edit_mode

    def toggle_visible(self) -> bool:
        self.visible = not self.visible
        if self.window is not None:
            try:
                if self.visible:
                    self.window.show()
                else:
                    self.window.hide()
            except Exception as exc:
                logger.debug("Window visibility toggle failed: %s", exc)
        self._notify()
        return self.visible


def create_overlay_window(
    url: str,
    controller: OverlayController,
    title: str = "StreamSim-AI Overlay",
) -> Any:
    """Create the transparent frameless pywebview Edge WebView2 overlay window."""
    import webview

    geom = controller.config.overlay_geometry
    win = webview.create_window(
        title=title,
        url=url,
        x=geom.x,
        y=geom.y,
        width=geom.width,
        height=geom.height,
        frameless=True,
        on_top=True,
        transparent=True,
        easy_drag=True,
        resizable=True,
    )

    def _on_shown() -> None:
        hwnd = find_hwnd_by_title(title)
        controller.attach_window(win, hwnd=hwnd)

    win.events.shown += _on_shown
    return win
