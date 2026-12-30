from __future__ import annotations

import ctypes
import logging
import sys
import threading
from ctypes import wintypes
from typing import Any, Callable, Optional

from config import AppConfig, OverlayGeometry, save_config

logger = logging.getLogger(__name__)

GWL_EXSTYLE = -20
WS_EX_LAYERED = 0x00080000
WS_EX_TRANSPARENT = 0x00000020
WS_EX_TOPMOST = 0x00000008
WS_EX_TOOLWINDOW = 0x00000080
WS_EX_APPWINDOW = 0x00040000
WS_EX_NOACTIVATE = 0x08000000

LWA_COLORKEY = 0x00000001
COLORKEY_RGB = 0x00010001  # RGB(1, 0, 1) -> #010001 colorkey in COLORREF (0x00BBGGRR)

HWND_TOPMOST = -1
SWP_NOMOVE = 0x0002
SWP_NOSIZE = 0x0001
SWP_NOACTIVATE = 0x0010

DWMWA_SYSTEMBACKDROP_TYPE = 38
DWMSBT_NONE = 1

WDA_NONE = 0x00000000
WDA_EXCLUDEFROMCAPTURE = 0x00000011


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


def disable_dwm_backdrop(hwnd: int, dwmapi: Any = None) -> bool:
    """Disable Windows 11 Mica/Acrylic system backdrop so transparent WebView2 stays clear."""
    if not hwnd or (sys.platform != "win32" and dwmapi is None):
        return False
    try:
        api = dwmapi if dwmapi is not None else ctypes.windll.dwmapi
        val = ctypes.c_int(DWMSBT_NONE)
        api.DwmSetWindowAttribute(hwnd, DWMWA_SYSTEMBACKDROP_TYPE, ctypes.byref(val), 4)
        return True
    except Exception as exc:
        logger.debug("DwmSetWindowAttribute(DWMSBT_NONE) failed: %s", exc)
        return False


def apply_winforms_transparency(window: Any, hwnd: int, edit_mode: bool = False) -> None:
    """Switch between LWA_COLORKEY (click-through) and LWA_ALPHA (clickable Edit Mode)."""
    if sys.platform != "win32":
        return
    try:
        disable_dwm_backdrop(hwnd)
        form = getattr(window, "native", None)
        if form is None:
            return
        from System import Action  # type: ignore
        from System.Drawing import Color  # type: ignore
        import System.Windows.Forms as WinForms  # type: ignore

        def _apply() -> None:
            suspended = False
            try:
                form.SuspendLayout()
                suspended = True
            except Exception:
                pass
            try:
                form.SetStyle(WinForms.ControlStyles.SupportsTransparentBackColor, True)
                form.AllowTransparency = True
                if edit_mode:
                    # Clearing TransparencyKey switches Win32 layered mode from LWA_COLORKEY to LWA_ALPHA
                    # so mouse clicks & drags hit WebView2 across the entire monitor instead of passing through.
                    form.TransparencyKey = Color.Empty
                    form.BackColor = Color.FromArgb(255, 16, 14, 24)
                    form.Opacity = 0.85
                else:
                    chroma = Color.FromArgb(255, 1, 0, 1)
                    form.Opacity = 1.0
                    form.BackColor = chroma
                    form.TransparencyKey = chroma
                    if hwnd:
                        Win32WindowHelper._win32_set_layered_attrs(hwnd, COLORKEY_RGB, 255, LWA_COLORKEY)
                if getattr(form, "browser", None) is not None and getattr(form.browser, "webview", None) is not None:
                    form.browser.webview.DefaultBackgroundColor = Color.Transparent
            finally:
                if suspended:
                    try:
                        form.ResumeLayout(False)
                    except Exception:
                        pass

        if getattr(form, "InvokeRequired", False):
            form.Invoke(Action(_apply))
        else:
            _apply()
    except Exception as exc:
        logger.debug("apply_winforms_transparency skipped: %s", exc)


class Win32WindowHelper:
    """Applies Win32 click-through safely: layered/topmost on parent, WS_EX_TRANSPARENT on children."""

    def __init__(
        self,
        get_ex_style: Optional[Callable[[int], int]] = None,
        set_ex_style: Optional[Callable[[int, int], Any]] = None,
        enum_children: Optional[Callable[[int], list[int]]] = None,
        set_topmost: Optional[Callable[[int], Any]] = None,
        set_display_affinity: Optional[Callable[[int, int], bool]] = None,
        set_layered_attrs: Optional[Callable[[int, int, int, int], bool]] = None,
    ) -> None:
        self._get_ex_style = get_ex_style or self._win32_get_ex_style
        self._set_ex_style = set_ex_style or self._win32_set_ex_style
        self._enum_children = enum_children or self._win32_enum_children
        self._set_topmost = set_topmost or self._win32_set_topmost
        self._set_display_affinity = set_display_affinity or self._win32_set_display_affinity
        self._set_layered_attrs = set_layered_attrs or self._win32_set_layered_attrs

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
            SWP_NOMOVE | SWP_NOSIZE | SWP_NOACTIVATE,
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
        # Toggle WS_EX_TRANSPARENT / WS_EX_NOACTIVATE ONLY on top-level HWND; never touch Chromium child D3D HWNDs.
        parent_base = WS_EX_TOPMOST | WS_EX_LAYERED | WS_EX_TOOLWINDOW
        try:
            cur = self._get_ex_style(hwnd) & ~WS_EX_APPWINDOW
            if enabled:
                new_style = cur | parent_base | WS_EX_TRANSPARENT | WS_EX_NOACTIVATE
            else:
                new_style = (cur | parent_base) & ~(WS_EX_TRANSPARENT | WS_EX_NOACTIVATE)
            self._set_ex_style(hwnd, new_style)
        except Exception as exc:
            logger.debug("Failed updating parent HWND %s style: %s", hwnd, exc)

        try:
            self._set_topmost(hwnd)
        except Exception as exc:
            logger.debug("Failed SetWindowPos on HWND %s: %s", hwnd, exc)

    @staticmethod
    def _win32_set_layered_attrs(hwnd: int, colorkey: int, alpha: int, flags: int) -> bool:
        if sys.platform != "win32" or not hwnd:
            return False
        try:
            fn = ctypes.windll.user32.SetLayeredWindowAttributes
            fn.argtypes = [wintypes.HWND, wintypes.COLORREF, wintypes.BYTE, wintypes.DWORD]
            fn.restype = wintypes.BOOL
            return bool(fn(hwnd, colorkey, alpha, flags))
        except Exception as exc:
            logger.debug("SetLayeredWindowAttributes(%s) failed: %s", hwnd, exc)
            return False

    def reapply_colorkey(self, hwnd: int) -> bool:
        """Re-apply LWA_COLORKEY (#010001) on layered HWND so DWM/display resets never turn opaque."""
        if not hwnd:
            return False
        try:
            return bool(self._set_layered_attrs(hwnd, COLORKEY_RGB, 255, LWA_COLORKEY))
        except Exception as exc:
            logger.debug("reapply_colorkey(%s) failed: %s", hwnd, exc)
            return False

    @staticmethod
    def _win32_set_display_affinity(hwnd: int, affinity: int) -> bool:
        if sys.platform != "win32":
            return False
        user32 = ctypes.windll.user32
        fn = user32.SetWindowDisplayAffinity
        fn.argtypes = [wintypes.HWND, wintypes.DWORD]
        fn.restype = wintypes.BOOL
        return bool(fn(hwnd, affinity))

    def set_exclude_from_capture(self, hwnd: int, exclude: bool) -> bool:
        """Exclude or include window HWND from Windows screen capture (WDA_EXCLUDEFROMCAPTURE)."""
        if not hwnd:
            return False
        affinity = WDA_EXCLUDEFROMCAPTURE if exclude else WDA_NONE
        try:
            return bool(self._set_display_affinity(hwnd, affinity))
        except Exception as exc:
            logger.debug("SetWindowDisplayAffinity(%s, %#x) failed: %s", hwnd, affinity, exc)
            return False


def find_hwnd_by_title(title: str) -> int:
    if sys.platform != "win32":
        return 0
    return int(ctypes.windll.user32.FindWindowW(None, title))


def _get_monitor_rect(monitor_index: int) -> tuple[int, int, int, int]:
    try:
        import mss

        with mss.mss() as sct:
            mons = sct.monitors
            idx = monitor_index if 0 < monitor_index < len(mons) else (1 if len(mons) > 1 else 0)
            m = mons[idx]
            return int(m["left"]), int(m["top"]), int(m["width"]), int(m["height"])
    except Exception:
        return 0, 0, 1920, 1080


class OverlayController:
    """Manages overlay Edit/Click-Through state, panic visibility, and geometry persistence."""

    def __init__(
        self,
        config: AppConfig,
        win32: Optional[Win32WindowHelper] = None,
        on_mode_change: Optional[Callable[[dict[str, Any]], Any]] = None,
        edit_transparency_hook: Optional[Callable[[Any, int, bool], Any]] = None,
        watchdog_interval_sec: float = 1.75,
    ) -> None:
        self.config = config
        self.win32 = win32 or Win32WindowHelper()
        self.on_mode_change = on_mode_change
        self._edit_transparency_hook = edit_transparency_hook or apply_winforms_transparency
        self.watchdog_interval_sec = max(0.02, float(watchdog_interval_sec))
        self.window: Any = None
        self.hwnd: int = 0
        self.edit_mode: bool = False
        self.visible: bool = True
        self.exclude_from_capture: bool = bool(config.exclude_overlay_from_capture)
        self.capture_excluded_active: bool = False
        self._watchdog_stop = threading.Event()
        self._watchdog_thread: Optional[threading.Thread] = None

    def _run_on_ui_thread(self, fn: Callable[[], None]) -> None:
        native = getattr(self.window, "native", None) if self.window is not None else None
        if native is not None and getattr(native, "InvokeRequired", False) is True:
            try:
                from System import Action  # type: ignore

                native.Invoke(Action(fn))
                return
            except ImportError:
                try:
                    native.Invoke(fn)
                    return
                except Exception:
                    pass
            except Exception:
                pass
        fn()

    def set_exclude_from_capture(self, enabled: bool) -> bool:
        self.exclude_from_capture = bool(enabled)
        if not self.hwnd:
            self.capture_excluded_active = False
            return False
        result = {"ok": False}

        def _apply() -> None:
            result["ok"] = bool(self.win32.set_exclude_from_capture(self.hwnd, self.exclude_from_capture))

        self._run_on_ui_thread(_apply)
        self.capture_excluded_active = bool(self.exclude_from_capture and result["ok"])
        return self.capture_excluded_active

    def attach_window(self, window: Any, hwnd: int = 0) -> None:
        self.window = window
        self.hwnd = hwnd
        if self.hwnd:
            self.win32.set_click_through(self.hwnd, enabled=not self.edit_mode)
            self.set_exclude_from_capture(self.exclude_from_capture)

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
            "exclude_from_capture": self.exclude_from_capture,
            "hotkeys": self.config.hotkeys.model_dump(),
        }

    def _resolve_hwnd(self) -> int:
        native = getattr(self.window, "native", None) if self.window is not None else None
        if native is not None and getattr(native, "Handle", None) is not None:
            try:
                resolved = int(native.Handle.ToInt64())
                if resolved:
                    return resolved
            except Exception:
                pass
        if self.hwnd:
            return self.hwnd
        title = getattr(self.window, "title", "") if self.window is not None else ""
        if isinstance(title, str) and title:
            return find_hwnd_by_title(title)
        return 0

    def refresh_overlay_state(self) -> bool:
        """Re-apply transparency, extended styles, HWND_TOPMOST, and capture exclusion."""
        if self.window is None or not self.visible:
            return False
        resolved = self._resolve_hwnd()
        if resolved:
            self.hwnd = resolved
        self._edit_transparency_hook(self.window, self.hwnd, self.edit_mode)

        def _apply_native() -> None:
            if self.hwnd:
                self.win32.set_click_through(self.hwnd, enabled=not self.edit_mode)
                if not self.edit_mode:
                    self.win32.reapply_colorkey(self.hwnd)
                ok = bool(self.win32.set_exclude_from_capture(self.hwnd, self.exclude_from_capture))
                self.capture_excluded_active = bool(self.exclude_from_capture and ok)
            native = getattr(self.window, "native", None) if self.window is not None else None
            if native is not None:
                try:
                    native.TopMost = True
                except Exception:
                    pass

        self._run_on_ui_thread(_apply_native)
        return True

    def _watchdog_tick(self) -> bool:
        if not self.visible or self.edit_mode or self.window is None:
            return False
        return self.refresh_overlay_state()

    def _watchdog_loop(self) -> None:
        while not self._watchdog_stop.wait(self.watchdog_interval_sec):
            try:
                self._watchdog_tick()
            except Exception as exc:
                logger.debug("Overlay watchdog tick error: %s", exc)

    def start_watchdog(self) -> None:
        if self._watchdog_thread is not None and self._watchdog_thread.is_alive():
            return
        self._watchdog_stop.clear()
        self._watchdog_thread = threading.Thread(
            target=self._watchdog_loop,
            daemon=True,
            name="OverlayWatchdog",
        )
        self._watchdog_thread.start()

    def stop_watchdog(self) -> None:
        self._watchdog_stop.set()
        if self._watchdog_thread is not None and self._watchdog_thread.is_alive():
            self._watchdog_thread.join(timeout=1.0)
        self._watchdog_thread = None

    def move_to_monitor(self, monitor_index: int) -> None:
        if self.window is None:
            return
        mx, my, mw, mh = _get_monitor_rect(monitor_index)
        try:
            self.window.move(mx, my)
            self.window.resize(mw, mh)
        except Exception as exc:
            logger.debug("move_to_monitor skipped: %s", exc)
        if self.visible:
            self.refresh_overlay_state()

    def set_edit_mode(self, enabled: bool) -> bool:
        self.edit_mode = bool(enabled)

        def _apply_native() -> None:
            if self.window is not None:
                self._edit_transparency_hook(self.window, self.hwnd, self.edit_mode)
            if self.hwnd:
                self.win32.set_click_through(self.hwnd, enabled=not self.edit_mode)
                if not self.edit_mode:
                    self.win32.reapply_colorkey(self.hwnd)
                ok = bool(self.win32.set_exclude_from_capture(self.hwnd, self.exclude_from_capture))
                self.capture_excluded_active = bool(self.exclude_from_capture and ok)
            native = getattr(self.window, "native", None) if self.window is not None else None
            if native is not None:
                try:
                    native.Visible = self.visible
                    native.TopMost = True
                    if self.edit_mode:
                        native.Activate()
                except Exception:
                    pass

        self._run_on_ui_thread(_apply_native)

        if not self.edit_mode:
            self._persist_geometry()
        self._notify()
        return self.edit_mode

    def toggle_edit_mode(self) -> bool:
        return self.set_edit_mode(not self.edit_mode)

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
            if self.visible:
                self.refresh_overlay_state()
        self._notify()
        return self.visible


def create_overlay_window(
    url: str,
    controller: OverlayController,
    title: str = "StreamSim-AI Overlay",
) -> Any:
    """Create a full-monitor transparent frameless pywebview Edge WebView2 overlay."""
    import webview

    mx, my, mw, mh = _get_monitor_rect(controller.config.monitor_index)
    win = webview.create_window(
        title=title,
        url=url,
        x=mx,
        y=my,
        width=mw,
        height=mh,
        frameless=True,
        on_top=True,
        transparent=True,
        easy_drag=False,
        resizable=False,
        shadow=False,
    )

    def _sync_native() -> None:
        hwnd = 0
        native = getattr(win, "native", None)
        if native is not None and getattr(native, "Handle", None) is not None:
            try:
                hwnd = int(native.Handle.ToInt64())
            except Exception:
                hwnd = 0
        if not hwnd:
            hwnd = find_hwnd_by_title(title)
        apply_winforms_transparency(win, hwnd, edit_mode=controller.edit_mode)
        controller.attach_window(win, hwnd=hwnd)
        controller.start_watchdog()

    win.events.shown += _sync_native
    win.events.loaded += _sync_native
    return win
