from __future__ import annotations

from pathlib import Path
from unittest.mock import MagicMock

from config import AppConfig, OverlayGeometry, load_config
from overlay.window import (
    WS_EX_LAYERED,
    WS_EX_TOOLWINDOW,
    WS_EX_TOPMOST,
    WS_EX_TRANSPARENT,
    OverlayController,
    Win32WindowHelper,
    enable_dpi_awareness,
)


def test_enable_dpi_awareness_calls_per_monitor_v2() -> None:
    fake_user32 = MagicMock()
    fake_user32.SetProcessDpiAwarenessContext.return_value = 1
    assert enable_dpi_awareness(user32=fake_user32) is True
    fake_user32.SetProcessDpiAwarenessContext.assert_called_once_with(-4)


def test_win32_helper_applies_click_through_recursively() -> None:
    styles: dict[int, int] = {100: 0, 101: 0, 102: 0}
    helper = Win32WindowHelper(
        get_ex_style=lambda hwnd: styles[hwnd],
        set_ex_style=lambda hwnd, val: styles.__setitem__(hwnd, val),
        enum_children=lambda hwnd: [101, 102] if hwnd == 100 else [],
        set_topmost=MagicMock(),
    )

    helper.set_click_through(100, enabled=True)
    expected = WS_EX_TOPMOST | WS_EX_LAYERED | WS_EX_TRANSPARENT | WS_EX_TOOLWINDOW
    for hwnd in (100, 101, 102):
        assert (styles[hwnd] & expected) == expected

    helper.set_click_through(100, enabled=False)
    for hwnd in (100, 101, 102):
        assert (styles[hwnd] & WS_EX_TRANSPARENT) == 0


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
