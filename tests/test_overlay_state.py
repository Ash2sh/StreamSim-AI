from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock

import numpy as np

from capture.screen import ScreenCapturer
from config import AppConfig, load_config
from overlay.window import (
    COLORKEY_RGB,
    LWA_COLORKEY,
    WDA_EXCLUDEFROMCAPTURE,
    WDA_NONE,
    WS_EX_LAYERED,
    WS_EX_NOACTIVATE,
    WS_EX_TOOLWINDOW,
    WS_EX_TOPMOST,
    WS_EX_TRANSPARENT,
    OverlayController,
    Win32WindowHelper,
    disable_dwm_backdrop,
    enable_dpi_awareness,
)


def test_enable_dpi_awareness_calls_per_monitor_v2() -> None:
    fake_user32 = MagicMock()
    fake_user32.SetProcessDpiAwarenessContext.return_value = 1
    assert enable_dpi_awareness(user32=fake_user32) is True
    fake_user32.SetProcessDpiAwarenessContext.assert_called_once_with(-4)


def test_disable_dwm_mica_sets_backdrop_none() -> None:
    fake_dwmapi = MagicMock()
    assert disable_dwm_backdrop(1234, dwmapi=fake_dwmapi) is True
    assert fake_dwmapi.DwmSetWindowAttribute.called
    args = fake_dwmapi.DwmSetWindowAttribute.call_args[0]
    assert args[0] == 1234
    assert args[1] == 38  # DWMWA_SYSTEMBACKDROP_TYPE
    assert args[3] == 4


def test_win32_helper_click_through_preserves_child_d3d_styles() -> None:
    # Child 102 simulates Chromium's Intermediate D3D Window with native 0x00280024 (includes WS_EX_TRANSPARENT)
    styles: dict[int, int] = {100: 0, 101: 0x00200020, 102: 0x00280024}
    helper = Win32WindowHelper(
        get_ex_style=lambda hwnd: styles[hwnd],
        set_ex_style=lambda hwnd, val: styles.__setitem__(hwnd, val),
        enum_children=lambda hwnd: [101, 102] if hwnd == 100 else [],
        set_topmost=MagicMock(),
    )

    helper.set_click_through(100, enabled=True)
    parent_expected = WS_EX_TOPMOST | WS_EX_LAYERED | WS_EX_TRANSPARENT | WS_EX_TOOLWINDOW | WS_EX_NOACTIVATE
    assert (styles[100] & parent_expected) == parent_expected
    # Child HWNDs MUST remain completely untouched so Chromium DirectComposition never blanks
    assert styles[101] == 0x00200020
    assert styles[102] == 0x00280024

    helper.set_click_through(100, enabled=False)
    assert (styles[100] & WS_EX_TRANSPARENT) == 0
    assert (styles[100] & WS_EX_NOACTIVATE) == 0
    assert styles[101] == 0x00200020
    assert styles[102] == 0x00280024


def test_overlay_controller_edit_mode_and_geometry_persistence(tmp_data_dir: Path) -> None:
    cfg = AppConfig()
    win32 = MagicMock()
    window = MagicMock()
    window.x = 120
    window.y = 200
    window.width = 480
    window.height = 700

    ctrl = OverlayController(config=cfg, win32=win32)
    ctrl.attach_window(window, hwnd=999)

    assert ctrl.edit_mode is False
    ctrl.toggle_edit_mode()
    assert ctrl.edit_mode is True
    win32.set_click_through.assert_called_with(999, enabled=False)

    # Exiting edit mode persists updated window geometry
    ctrl.toggle_edit_mode()
    assert ctrl.edit_mode is False
    win32.set_click_through.assert_called_with(999, enabled=True)

    reloaded = load_config()
    assert reloaded.overlay_geometry.x == 120
    assert reloaded.overlay_geometry.y == 200
    assert reloaded.overlay_geometry.width == 480
    assert reloaded.overlay_geometry.height == 700


def test_overlay_controller_panic_visibility_toggle(tmp_data_dir: Path) -> None:
    cfg = AppConfig()
    win32 = MagicMock()
    window = MagicMock()
    ctrl = OverlayController(config=cfg, win32=win32)
    ctrl.attach_window(window, hwnd=555)

    assert ctrl.visible is True
    ctrl.toggle_visible()
    assert ctrl.visible is False
    window.hide.assert_called_once()

    ctrl.toggle_visible()
    assert ctrl.visible is True
    window.show.assert_called_once()


def test_overlay_controller_switches_transparency_key_in_edit_mode(tmp_data_dir: Path) -> None:
    cfg = AppConfig()
    win32 = MagicMock()
    calls: list[tuple[str, bool]] = []
    ctrl = OverlayController(
        config=cfg,
        win32=win32,
        edit_transparency_hook=lambda _win, _hwnd, edit: calls.append(("hook", edit)),
    )
    ctrl.attach_window(MagicMock(), hwnd=777)
    ctrl.set_edit_mode(True)
    ctrl.set_edit_mode(False)
    assert calls == [("hook", True), ("hook", False)]


def test_win32_helper_set_exclude_from_capture_uses_wda_constants() -> None:
    calls: list[tuple[int, int]] = []

    def fake_set_affinity(hwnd: int, affinity: int) -> bool:
        calls.append((hwnd, affinity))
        return True

    helper = Win32WindowHelper(set_display_affinity=fake_set_affinity)
    assert helper.set_exclude_from_capture(0, True) is False
    assert calls == []

    assert helper.set_exclude_from_capture(1234, True) is True
    assert helper.set_exclude_from_capture(1234, False) is True
    assert calls == [(1234, WDA_EXCLUDEFROMCAPTURE), (1234, WDA_NONE)]


def test_overlay_controller_applies_and_reapplies_capture_exclusion(tmp_data_dir: Path) -> None:
    cfg = AppConfig()
    assert cfg.exclude_overlay_from_capture is True

    win32 = MagicMock()
    win32.set_exclude_from_capture.return_value = True
    ctrl = OverlayController(
        config=cfg,
        win32=win32,
        edit_transparency_hook=lambda _w, _h, _e: None,
    )
    win = MagicMock()
    win.native = None
    ctrl.attach_window(win, hwnd=888)

    win32.set_exclude_from_capture.assert_called_with(888, True)
    assert ctrl.capture_excluded_active is True

    ctrl.set_edit_mode(True)
    win32.set_exclude_from_capture.assert_called_with(888, True)
    assert ctrl.capture_excluded_active is True

    ctrl.set_edit_mode(False)
    win32.set_exclude_from_capture.assert_called_with(888, True)
    assert ctrl.capture_excluded_active is True

    ctrl.set_exclude_from_capture(False)
    win32.set_exclude_from_capture.assert_called_with(888, False)
    assert ctrl.capture_excluded_active is False


def test_screen_capturer_buffer_reuse_reset_and_resolution_change() -> None:
    f_hd = np.full((108, 192, 4), 20, dtype=np.uint8)
    f_hd[:, :, 3] = 255
    f_hd_same = f_hd.copy()
    f_hd_red = f_hd.copy()
    f_hd_red[:, :, 2] = 220  # Pure Red channel change
    f_small = np.full((30, 50, 4), 20, dtype=np.uint8)
    f_small[:, :, 3] = 255

    frames = [f_hd, f_hd_same, f_hd_same, f_hd_red, f_small, f_small]
    idx = {"i": 0}
    sct = MagicMock()
    sct.monitors = [
        {"left": 0, "top": 0, "width": 192, "height": 108},
        {"left": 0, "top": 0, "width": 192, "height": 108},
    ]

    def grab(_mon):
        arr = frames[min(idx["i"], len(frames) - 1)]
        idx["i"] += 1
        h, w, _ = arr.shape
        return SimpleNamespace(size=(w, h), bgra=arr.tobytes())

    sct.grab.side_effect = grab

    cap = ScreenCapturer(mss_factory=lambda: sct, diff_threshold=0.02)
    b1, skip1 = cap.capture_if_changed(monitor_index=1)
    assert skip1 is False and b1 is not None

    # Consecutive static frame reuses scratch buffers and skips JPEG encoding
    b2, skip2 = cap.capture_if_changed(monitor_index=1)
    assert skip2 is True and b2 is None
    buf_id = id(cap._diff_buf)

    b3, skip3 = cap.capture_if_changed(monitor_index=1)
    assert skip3 is True and b3 is None
    assert id(cap._diff_buf) == buf_id

    # Red-channel delta triggers capture cleanly
    b4, skip4 = cap.capture_if_changed(monitor_index=1)
    assert skip4 is False and b4 is not None

    # Resolution/monitor shape change adapts scratch buffers cleanly
    b5, skip5 = cap.capture_if_changed(monitor_index=1)
    assert skip5 is False and b5 is not None
    b6, skip6 = cap.capture_if_changed(monitor_index=1)
    assert skip6 is True and b6 is None

    # reset_diff_cache forces next capture without error
    cap.reset_diff_cache()
    b7, skip7 = cap.capture_if_changed(monitor_index=1)
    assert skip7 is False and b7 is not None
    cap.close()


def test_screen_capturer_fast_diff_fallback_reset_and_safe_close() -> None:
    f1 = np.full((108, 192, 4), 15, dtype=np.uint8)
    f1[:, :, 3] = 255
    sct = MagicMock()
    sct.monitors = [
        {"left": 0, "top": 0, "width": 192, "height": 108},
        {"left": 0, "top": 0, "width": 192, "height": 108},
    ]
    sct.grab.return_value = SimpleNamespace(size=(192, 108), bgra=f1.tobytes())

    cap = ScreenCapturer(mss_factory=lambda: sct, diff_threshold=0.02)
    b1, skip1 = cap.capture_if_changed(monitor_index=1)
    assert skip1 is False and b1 is not None
    assert cap._fast_diff is None
    assert cap._fast_diff_disabled is True
    assert sct.grab.call_count == 1

    cap._prev_fast_thumb = np.zeros((36, 64, 3), dtype=np.uint8)
    cap._prev_fast_mon = 1
    cap.reset_diff_cache()
    assert cap._prev_fast_thumb is None
    assert cap._prev_fast_mon is None

    broken_fast = MagicMock()
    broken_fast.close.side_effect = RuntimeError("gdi error")
    cap._fast_diff = broken_fast
    cap.close()
    broken_fast.close.assert_called_once()
    assert cap._fast_diff is None


def test_screen_capturer_fast_diff_skips_grab_and_preserves_color_zonal_mask() -> None:
    full_bg = np.full((108, 192, 4), 20, dtype=np.uint8)
    full_bg[:, :, 3] = 255
    sct = MagicMock()
    sct.monitors = [
        {"left": 0, "top": 0, "width": 192, "height": 108},
        {"left": 0, "top": 0, "width": 192, "height": 108},
        {"left": 192, "top": 0, "width": 192, "height": 108},
    ]
    sct.grab.return_value = SimpleNamespace(size=(192, 108), bgra=full_bg.tobytes())

    fast_base = np.full((36, 64, 3), 20, dtype=np.uint8)
    fast_masked = fast_base.copy()
    fast_masked[:, 40:, :] = 240  # x >= 120 in 192px wide monitor -> masked out
    fast_corner_red = fast_masked.copy()
    fast_corner_red[:9, :16, 2] = 180  # pure Red channel change in top-left tile

    fast_seq = [fast_base, fast_base, fast_masked, fast_corner_red, fast_base]
    fast_idx = {"i": 0}

    class FakeFastDiff:
        def grab_thumb(self, _mon):
            arr = fast_seq[min(fast_idx["i"], len(fast_seq) - 1)]
            fast_idx["i"] += 1
            return arr

        def close(self) -> None:
            pass

    cap = ScreenCapturer(
        mss_factory=lambda: sct,
        diff_threshold=0.02,
        overlay_mask_provider=lambda w, h: [(120, 0, w, h)],
    )
    cap._fast_diff = FakeFastDiff()

    # 1. Initial capture runs sct.grab and primes fast-diff cache
    b1, skip1 = cap.capture_if_changed(monitor_index=1)
    assert skip1 is False and b1 is not None
    assert sct.grab.call_count == 1
    assert cap._prev_fast_mon == 1
    assert cap._prev_fast_thumb is not None

    # 2. Static frame skips via fast-diff WITHOUT calling sct.grab()
    b2, skip2 = cap.capture_if_changed(monitor_index=1, force=False)
    assert skip2 is True and b2 is None
    assert sct.grab.call_count == 1

    # 3. Masked-only change also skips WITHOUT calling sct.grab()
    b3, skip3 = cap.capture_if_changed(monitor_index=1, force=False)
    assert skip3 is True and b3 is None
    assert sct.grab.call_count == 1

    # 4. Corner red-channel change falls through to sct.grab()
    b4, skip4 = cap.capture_if_changed(monitor_index=1, force=False)
    assert skip4 is False and b4 is not None
    assert sct.grab.call_count == 2

    # 5. Monitor change invalidates monitor match and captures new monitor
    b5, skip5 = cap.capture_if_changed(monitor_index=2, force=False)
    assert skip5 is False and b5 is not None
    assert sct.grab.call_count == 3
    assert cap._prev_fast_mon == 2
    cap.close()


def test_overlay_reapplies_transparency_on_toggle_visible_move_and_watchdog(tmp_data_dir: Path) -> None:
    cfg = AppConfig()
    colorkey_calls: list[int] = []
    win32 = Win32WindowHelper(
        get_ex_style=lambda _h: 0,
        set_ex_style=lambda _h, _s: None,
        enum_children=lambda _h: [],
        set_topmost=MagicMock(),
        set_display_affinity=lambda _h, _a: True,
        set_layered_attrs=lambda hwnd, key, alpha, flags: colorkey_calls.append((hwnd, key, alpha, flags)) or True,
    )
    hook_calls: list[tuple[int, bool]] = []
    ctrl = OverlayController(
        config=cfg,
        win32=win32,
        edit_transparency_hook=lambda _win, hwnd, edit: hook_calls.append((hwnd, edit)),
        watchdog_interval_sec=0.05,
    )
    win = MagicMock()
    win.native = SimpleNamespace(
        Handle=SimpleNamespace(ToInt64=lambda: 4321),
        InvokeRequired=False,
        TopMost=False,
        Visible=True,
    )
    ctrl.attach_window(win, hwnd=1111)
    hook_calls.clear()
    colorkey_calls.clear()

    # toggle_visible(): hide -> show should refresh native handle and reapply transparency + colorkey
    assert ctrl.toggle_visible() is False
    assert len(hook_calls) == 0
    assert ctrl.toggle_visible() is True
    assert ctrl.hwnd == 4321
    assert (4321, False) in hook_calls
    assert (4321, COLORKEY_RGB, 255, LWA_COLORKEY) in colorkey_calls
    win32._set_topmost.assert_called_with(4321)

    # move_to_monitor() while visible should also reapply transparency + click-through
    hook_calls.clear()
    colorkey_calls.clear()
    ctrl.move_to_monitor(1)
    assert (4321, False) in hook_calls
    assert (4321, COLORKEY_RGB, 255, LWA_COLORKEY) in colorkey_calls

    # Watchdog tick refreshes when visible & not in edit_mode
    hook_calls.clear()
    assert ctrl._watchdog_tick() is True
    assert (4321, False) in hook_calls

    # Watchdog skips in edit_mode or when hidden
    ctrl.set_edit_mode(True)
    hook_calls.clear()
    assert ctrl._watchdog_tick() is False
    assert hook_calls == []

    ctrl.set_edit_mode(False)
    ctrl.toggle_visible()  # hidden
    hook_calls.clear()
    assert ctrl._watchdog_tick() is False
    assert hook_calls == []

    # Start/stop watchdog thread cleanly without leaking
    ctrl.toggle_visible()  # visible again
    ctrl.start_watchdog()
    try:
        assert ctrl._watchdog_thread is not None
        assert ctrl._watchdog_thread.is_alive()
    finally:
        ctrl.stop_watchdog()
    assert ctrl._watchdog_thread is None


def test_set_edit_mode_runs_in_single_ui_dispatch_without_stealing_focus(tmp_data_dir: Path) -> None:
    cfg = AppConfig()
    win32 = MagicMock()
    win32.set_exclude_from_capture.return_value = True
    invoke_calls: list[int] = []
    hook_calls: list[bool] = []

    class FakeNative:
        InvokeRequired = True
        Visible = True
        TopMost = True
        activated = 0

        def Invoke(self, action) -> None:
            invoke_calls.append(1)
            action()

        def Activate(self) -> None:
            self.activated += 1

    win = MagicMock()
    win.native = FakeNative()
    win.x, win.y, win.width, win.height = 0, 0, 1920, 1080

    ctrl = OverlayController(
        config=cfg,
        win32=win32,
        edit_transparency_hook=lambda _w, _h, edit: hook_calls.append(edit),
    )
    ctrl.attach_window(win, hwnd=777)

    invoke_calls.clear()
    hook_calls.clear()
    ctrl.set_edit_mode(False)

    assert len(invoke_calls) == 1
    assert hook_calls == [False]
    assert win.native.activated == 0
    win32.set_click_through.assert_called_with(777, enabled=True)
    win32.reapply_colorkey.assert_called_with(777)

    invoke_calls.clear()
    ctrl.set_edit_mode(True)
    assert len(invoke_calls) == 1
    assert win.native.activated == 1
