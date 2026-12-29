from __future__ import annotations

import argparse
import asyncio
import logging
import os
import socket
import sys
import threading
import time
import webbrowser
from typing import Any, Optional

import uvicorn
from PIL import Image, ImageDraw
from pynput import keyboard
import pystray

from capture.audio import AudioCapturer
from capture.screen import ScreenCapturer
from config import AppConfig, load_config, resource_path, user_data_path
from core.cast import CastManager
from core.engine import StreamEngine
from core.event_bus import EventBus
from core.features.challenges import ChallengesFeature
from core.features.donations import DonationsFeature
from core.features.echo_burst import EchoBurstFeature
from core.features.registry import FeatureRegistry
from core.memory import StreamMemory
from core.pacing import HypePacer
from core.state import StreamState
from core.ws_server import create_app
from media.sound import MediaQueue
from overlay.window import OverlayController, create_overlay_window, enable_dpi_awareness

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
)
logger = logging.getLogger("StreamSim-AI")

HOST = "127.0.0.1"
PORT = 8765


def _ensure_stdio() -> None:
    """Guard against sys.stdout/sys.stderr being None in PyInstaller --windowed mode."""
    if sys.stdout is None:
        sys.stdout = open(os.devnull, "w", encoding="utf-8")
    if sys.stderr is None:
        sys.stderr = open(os.devnull, "w", encoding="utf-8")
    if getattr(sys, "frozen", False):
        log_path = user_data_path("streamsim.log")
        root_logger = logging.getLogger()
        if not any(isinstance(h, logging.FileHandler) for h in root_logger.handlers):
            fh = logging.FileHandler(log_path, encoding="utf-8")
            fh.setFormatter(logging.Formatter("%(asctime)s [%(levelname)s] %(name)s: %(message)s"))
            root_logger.addHandler(fh)


def build_uvicorn_config(app: Any, host: str = HOST, port: int = PORT) -> uvicorn.Config:
    """Create uvicorn Config safe for --windowed executables (no stdout.isatty())."""
    return uvicorn.Config(
        app,
        host=host,
        port=port,
        log_level="warning",
        log_config=None,
        access_log=False,
    )


def wait_for_server_ready(host: str, port: int, timeout: float = 10.0) -> bool:
    """Poll until the local FastAPI/uvicorn TCP socket is accepting connections."""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            with socket.create_connection((host, port), timeout=0.2):
                return True
        except OSError:
            time.sleep(0.05)
    return False


def parse_args(argv: Optional[list[str]] = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="StreamSim-AI — Live Twitch Stream Simulator")
    parser.add_argument("--debug", action="store_true", help="Enable developer debug mode & telemetry")
    parser.add_argument("--demo", action="store_true", help="Start in offline Demo Mode (no API key)")
    parser.add_argument("--no-overlay", action="store_true", help="Run backend & dashboard without overlay window")
    parser.add_argument("--check", action="store_true", help="Verify bundled resources and exit 0")
    return parser.parse_args(argv)


class HotkeyDispatcher:
    """Routes global F7-F11 hotkeys safely across threads with key-repeat debounce."""

    def __init__(
        self,
        loop: asyncio.AbstractEventLoop,
        bus: EventBus,
        state: StreamState,
        challenges: ChallengesFeature,
        overlay_ctrl: OverlayController,
        audio: Optional[AudioCapturer] = None,
        debounce_sec: float = 0.35,
    ) -> None:
        self.loop = loop
        self.bus = bus
        self.state = state
        self.challenges = challenges
        self.overlay_ctrl = overlay_ctrl
        self.audio = audio
        self.debounce_sec = debounce_sec
        self._last_press: dict[Any, float] = {}

    def _schedule(self, coro: Any) -> None:
        if self.loop.is_closed():
            return
        asyncio.run_coroutine_threadsafe(coro, self.loop)

    def _is_debounced(self, key: Any) -> bool:
        now = time.monotonic()
        last = self._last_press.get(key, 0.0)
        if (now - last) < self.debounce_sec:
            return True
        self._last_press[key] = now
        return False

    def on_key_press(self, key: Any) -> None:
        try:
            if key in (keyboard.Key.f7, keyboard.Key.f8, keyboard.Key.f9, keyboard.Key.f10, keyboard.Key.f11):
                if self._is_debounced(key):
                    return
            if key == keyboard.Key.f7:
                self.state.mic_muted = not self.state.mic_muted
                if self.audio is not None:
                    self.audio.muted = self.state.mic_muted
                self._schedule(
                    self.bus.publish(
                        "ws.broadcast",
                        {"type": "state_update", "payload": self.state.to_ws_payload()},
                    )
                )
            elif key == keyboard.Key.f8:
                self.overlay_ctrl.toggle_edit_mode()
            elif key == keyboard.Key.f9:
                self._schedule(self.challenges.complete(self.state, self.bus))
            elif key == keyboard.Key.f10:
                self._schedule(self.challenges.fail(self.state, self.bus))
            elif key == keyboard.Key.f11:
                self.overlay_ctrl.toggle_visible()
        except Exception:
            logger.exception("Hotkey handler error")


def _make_tray_icon_image() -> Image.Image:
    img = Image.new("RGBA", (64, 64), (14, 14, 16, 255))
    draw = ImageDraw.Draw(img)
    draw.rounded_rectangle((6, 6, 58, 58), radius=12, fill=(145, 71, 255, 255))
    draw.rectangle((22, 20, 28, 38), fill=(255, 255, 255, 255))
    draw.rectangle((36, 20, 42, 38), fill=(255, 255, 255, 255))
    return img


def _run_check() -> int:
    required = [
        resource_path("overlay/web/overlay.html"),
        resource_path("overlay/web/dashboard.html"),
        resource_path("overlay/web/overlay.css"),
        resource_path("overlay/web/overlay.js"),
        resource_path("overlay/web/assets/emotes/emotes_manifest.json"),
    ]
    missing = [str(p) for p in required if not p.exists()]
    if missing:
        logger.error("Missing bundled resources: %s", missing)
        return 1
    logger.info("StreamSim-AI self-check OK.")
    return 0


def main(argv: Optional[list[str]] = None) -> int:
    _ensure_stdio()
    args = parse_args(argv)
    if args.check:
        return _run_check()

    enable_dpi_awareness()
    cfg: AppConfig = load_config()
    if args.debug:
        cfg.debug_mode = True
    if args.demo:
        cfg.demo_mode = True

    bus = EventBus()
    state = StreamState()
    state.demo_mode = cfg.demo_mode
    cast = CastManager(bus=bus)
    memory = StreamMemory()

    registry = FeatureRegistry()
    echo_feat = EchoBurstFeature()
    dono_feat = DonationsFeature()
    chal_feat = ChallengesFeature()
    registry.register(echo_feat)
    registry.register(dono_feat)
    registry.register(chal_feat)

    screen = ScreenCapturer(diff_threshold=cfg.frame_diff_threshold)
    audio = AudioCapturer(
        vad_threshold=cfg.vad_threshold,
        silence_sec=cfg.vad_silence_sec,
        device=cfg.mic_device,
    )
    engine = StreamEngine(
        config=cfg,
        state=state,
        cast=cast,
        memory=memory,
        registry=registry,
        bus=bus,
        screen=screen,
        audio=audio,
    )
    pacer = HypePacer(bus=bus, state=state)
    media_queue = MediaQueue(bus=bus, sfx_volume=cfg.sfx_volume, tts_volume=cfg.tts_volume)

    backend_ready = threading.Event()
    shutdown_event = threading.Event()
    loop_holder: dict[str, Any] = {"loop": None, "server": None, "window": None}

    def _on_overlay_mode_change(payload: dict[str, Any]) -> None:
        lp = loop_holder.get("loop")
        if lp is not None and not lp.is_closed():
            asyncio.run_coroutine_threadsafe(
                bus.publish("ws.broadcast", {"type": "overlay_mode", "payload": payload}),
                lp,
            )

    overlay_ctrl = OverlayController(config=cfg, on_mode_change=_on_overlay_mode_change)
    app = create_app(
        config=cfg,
        state=state,
        cast=cast,
        memory=memory,
        registry=registry,
        bus=bus,
        engine=engine,
        overlay_ctrl=overlay_ctrl,
    )

    def _backend_thread() -> None:
        loop = asyncio.new_event_loop()
        asyncio.set_event_loop(loop)
        loop_holder["loop"] = loop

        async def _serve() -> None:
            await pacer.start()
            await media_queue.start()
            if cfg.demo_mode:
                await engine.start()

            uv_cfg = build_uvicorn_config(app, host=HOST, port=PORT)
            server = uvicorn.Server(uv_cfg)
            server.install_signal_handlers = lambda: None
            loop_holder["server"] = server
            backend_ready.set()
            await server.serve()

            await engine.stop()
            await pacer.stop()
            await media_queue.stop()
            screen.close()

        try:
            loop.run_until_complete(_serve())
        except Exception:
            logger.exception("Backend server crashed")
        finally:
            backend_ready.set()
            loop.close()

    t_backend = threading.Thread(target=_backend_thread, daemon=True, name="StreamSimBackend")
    t_backend.start()
    backend_ready.wait(timeout=10.0)
    if not wait_for_server_ready(HOST, PORT, timeout=10.0):
        logger.error("Backend server did not bind %s:%s within 10s.", HOST, PORT)

    dispatcher = HotkeyDispatcher(
        loop=loop_holder["loop"],
        bus=bus,
        state=state,
        challenges=chal_feat,
        overlay_ctrl=overlay_ctrl,
        audio=audio,
    )
    hk_listener = keyboard.Listener(on_press=dispatcher.on_key_press, daemon=True)
    hk_listener.start()

    def _shutdown(_icon: Any = None, _item: Any = None) -> None:
        shutdown_event.set()
        srv = loop_holder.get("server")
        if srv is not None:
            srv.should_exit = True
        try:
            hk_listener.stop()
        except Exception:
            pass
        win = loop_holder.get("window")
        if win is not None:
            try:
                win.destroy()
            except Exception:
                pass
        if _icon is not None:
            try:
                _icon.stop()
            except Exception:
                pass

    tray = pystray.Icon(
        "StreamSim-AI",
        _make_tray_icon_image(),
        "StreamSim-AI",
        menu=pystray.Menu(
            pystray.MenuItem("Open Dashboard", lambda: webbrowser.open(f"http://{HOST}:{PORT}/dashboard")),
            pystray.MenuItem("Toggle Edit Mode (F8)", lambda: overlay_ctrl.toggle_edit_mode()),
            pystray.MenuItem("Show/Hide Overlay (F11)", lambda: overlay_ctrl.toggle_visible()),
            pystray.MenuItem("Quit", _shutdown),
        ),
    )
    tray.run_detached()

    if args.no_overlay:
        try:
            while not shutdown_event.is_set():
                time.sleep(0.25)
        except KeyboardInterrupt:
            _shutdown()
    else:
        import webview

        win = create_overlay_window(f"http://{HOST}:{PORT}/overlay", overlay_ctrl)
        loop_holder["window"] = win
        webview.start(gui="edgechromium")
        _shutdown()

    return 0


if __name__ == "__main__":
    sys.exit(main())
