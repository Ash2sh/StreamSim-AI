from __future__ import annotations

from pathlib import Path
from unittest.mock import MagicMock

from config import AppConfig, OverlayGeometry, load_config
from overlay.window import (
    WDA_EXCLUDEFROMCAPTURE,
    WDA_NONE,
    WS_EX_LAYERED,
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
    parent_expected = WS_EX_TOPMOST | WS_EX_LAYERED | WS_EX_TRANSPARENT | WS_EX_TOOLWINDOW
    assert (styles[100] & parent_expected) == parent_expected
    # Child HWNDs MUST remain completely untouched so Chromium DirectComposition never blanks
    assert styles[101] == 0x00200020
    assert styles[102] == 0x00280024

    helper.set_click_through(100, enabled=False)
    assert (styles[100] & WS_EX_TRANSPARENT) == 0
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
