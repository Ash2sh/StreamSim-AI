"""Manual Windows spike for verifying DPI awareness, transparent WebView2, and F8 click-through."""

from __future__ import annotations

import threading
import time

import webview
from pynput import keyboard

from config import load_config
from overlay.window import OverlayController, create_overlay_window, enable_dpi_awareness


def main() -> None:
    enable_dpi_awareness()
    cfg = load_config()
    ctrl = OverlayController(config=cfg)

    html = """
    <html>
    <body style="margin:0;background:transparent;font-family:Segoe UI,sans-serif;color:#fff;">
      <div style="background:rgba(24,24,27,0.78);border:2px solid #9147FF;border-radius:10px;padding:12px;">
        <strong>StreamSim-AI Click-Through Spike</strong><br/>
        Press <b>F8</b> to toggle Edit Mode / Click-Through.<br/>
        Press <b>F11</b> to hide/show. Close from taskbar or Ctrl+C.
      </div>
    </body>
    </html>
    """
    win = create_overlay_window("about:blank", ctrl, title="StreamSim-AI Spike")

    def _load() -> None:
        time.sleep(0.5)
        win.load_html(html)

    threading.Thread(target=_load, daemon=True).start()

    def _on_press(key: keyboard.Key | keyboard.KeyCode) -> None:
        if key == keyboard.Key.f8:
            print("Edit Mode:", ctrl.toggle_edit_mode())
        elif key == keyboard.Key.f11:
            print("Visible:", ctrl.toggle_visible())

    listener = keyboard.Listener(on_press=_on_press, daemon=True)
    listener.start()
    webview.start(gui="edgechromium")


if __name__ == "__main__":
    main()
