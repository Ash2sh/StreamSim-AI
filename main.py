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

from ai.stt_models import STTModelManager
from ai.turn_models import TurnModelManager
from capture.audio import AudioCapturer
from capture.screen import ScreenCapturer, resolve_capture_size, widget_layout_to_rects
from capture.system_audio import SystemAudioMonitor
from config import (
    DEFAULT_SERVER_HOST,
    DEFAULT_SERVER_PORT,
    AppConfig,
    HotkeyConfig,
    load_config,
    resource_path,
    user_data_path,
)
from core.cast import CastManager
from core.engine import StreamEngine
from core.event_bus import EventBus
from core.features.challenges import ChallengesFeature
from core.features.donations import DonationsFeature
from core.features.echo_burst import EchoBurstFeature
from core.features.polls import PollsFeature
from core.features.registry import FeatureRegistry
from core.memory import StreamMemory
from core.pacing import HypePacer
from core.port_guard import ensure_port_available
from core.progression import ProgressionManager
from core.state import StreamState
from core.ws_server import create_app
from media.sound import MediaQueue
from overlay.window import OverlayController, create_overlay_window, enable_dpi_awareness

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
)
logger = logging.getLogger("StreamSim-AI")

HOST = DEFAULT_SERVER_HOST
PORT = DEFAULT_SERVER_PORT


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
    parser.add_argument("--port", type=int, default=None, help="Override local HTTP/WS server port")
    return parser.parse_args(argv)


_MODIFIER_MAP: dict[Any, str] = {
    keyboard.Key.ctrl: "ctrl",
    keyboard.Key.ctrl_l: "ctrl",
    keyboard.Key.ctrl_r: "ctrl",
    keyboard.Key.alt: "alt",
    keyboard.Key.alt_l: "alt",
    keyboard.Key.alt_r: "alt",
    keyboard.Key.alt_gr: "alt",
    keyboard.Key.shift: "shift",
    keyboard.Key.shift_l: "shift",
    keyboard.Key.shift_r: "shift",
}


def _parse_combo(combo_str: str) -> tuple[frozenset[str], str]:
    parts = [p.strip().lower() for p in combo_str.split("+") if p.strip()]
    mods = frozenset(p for p in parts[:-1] if p in ("ctrl", "alt", "shift"))
    key_name = parts[-1] if parts else ""
    return mods, key_name


def _key_identifier(key: Any) -> str:
    """Layout-independent key identifier using Windows VK code first, then char/Key name."""
    vk = getattr(key, "vk", None)
    if isinstance(vk, int):
        if 0x41 <= vk <= 0x5A or 0x30 <= vk <= 0x39:
            return chr(vk).lower()
        if 0x70 <= vk <= 0x7B:
            return f"f{vk - 0x6F}"
    name = getattr(key, "name", None)
    if isinstance(name, str) and name:
        return name.lower()
    ch = getattr(key, "char", None)
    if isinstance(ch, str) and ch:
        return ch.lower()
    return ""


class HotkeyDispatcher:
    """Routes configurable, layout-independent global hotkeys safely across threads."""

    def __init__(
        self,
        loop: Optional[asyncio.AbstractEventLoop],
        bus: EventBus,
        state: StreamState,
        challenges: ChallengesFeature,
        overlay_ctrl: OverlayController,
        audio: Optional[AudioCapturer] = None,
        hotkeys: Optional[HotkeyConfig] = None,
        debounce_sec: float = 0.35,
    ) -> None:
        self.loop = loop
        self.bus = bus
        self.state = state
        self.challenges = challenges
        self.overlay_ctrl = overlay_ctrl
        self.audio = audio
        self.debounce_sec = debounce_sec
        self._last_press: dict[str, float] = {}
        self._held_mods: set[str] = set()
        self._bindings: dict[tuple[frozenset[str], str], str] = {}
        self.set_hotkeys(hotkeys or HotkeyConfig())

    def set_hotkeys(self, hotkeys: HotkeyConfig) -> None:
        self._bindings = {
            _parse_combo(hotkeys.mic_mute): "mic_mute",
            _parse_combo(hotkeys.edit_mode): "edit_mode",
            _parse_combo(hotkeys.challenge_win): "challenge_win",
            _parse_combo(hotkeys.challenge_fail): "challenge_fail",
            _parse_combo(hotkeys.panic_hide): "panic_hide",
        }

    def _schedule(self, coro: Any) -> None:
        if self.loop is None or self.loop.is_closed():
            return
        asyncio.run_coroutine_threadsafe(coro, self.loop)

    def _is_debounced(self, action: str) -> bool:
        now = time.monotonic()
        last = self._last_press.get(action, 0.0)
        if (now - last) < self.debounce_sec:
            return True
        self._last_press[action] = now
        return False

    def on_key_release(self, key: Any) -> None:
        mod = _MODIFIER_MAP.get(key)
        if mod:
            self._held_mods.discard(mod)

    def on_key_press(self, key: Any) -> None:
        try:
            mod = _MODIFIER_MAP.get(key)
            if mod:
                self._held_mods.add(mod)
                return

            ident = _key_identifier(key)
            if not ident:
                return
            action = self._bindings.get((frozenset(self._held_mods), ident))
            if not action:
                return
            if self._is_debounced(action):
                return

            if action == "mic_mute":
                self.state.mic_muted = not self.state.mic_muted
                if self.audio is not None:
                    self.audio.muted = self.state.mic_muted
                self._schedule(
                    self.bus.publish(
                        "ws.broadcast",
                        {"type": "state_update", "payload": self.state.to_ws_payload()},
                    )
                )
            elif action == "edit_mode":
                self.overlay_ctrl.toggle_edit_mode()
            elif action == "challenge_win":
                self._schedule(self.challenges.complete(self.state, self.bus))
            elif action == "challenge_fail":
                self._schedule(self.challenges.fail(self.state, self.bus))
            elif action == "panic_hide":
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
        resource_path("overlay/web/dashboard.css"),
        resource_path("overlay/web/dashboard.js"),
        resource_path("overlay/web/overlay.css"),
        resource_path("overlay/web/overlay.js"),
        resource_path("overlay/web/assets/emotes/emotes_manifest.json"),
        resource_path("data/usernames.csv"),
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
    if args.port is not None:
        cfg.server_port = args.port
    host = cfg.server_host
    port = cfg.server_port

    bus = EventBus()
    state = StreamState()
    state.demo_mode = cfg.demo_mode
    cast = CastManager(bus=bus)
    memory = StreamMemory()
    progression = ProgressionManager(bus=bus)

    registry = FeatureRegistry()
    echo_feat = EchoBurstFeature()
    dono_feat = DonationsFeature(cooldown_sec=cfg.donation_cooldown_sec, cast=cast)
    chal_feat = ChallengesFeature()
    poll_feat = PollsFeature()
    registry.register(echo_feat)
    registry.register(dono_feat)
    registry.register(chal_feat)
    registry.register(poll_feat)

    screen = ScreenCapturer(
        diff_threshold=cfg.frame_diff_threshold,
        target_size=resolve_capture_size(cfg.capture_resolution),
        jpeg_quality=cfg.capture_jpeg_quality,
    )
    audio = AudioCapturer(
        vad_threshold=cfg.vad_threshold,
        silence_sec=cfg.vad_silence_sec,
        adaptive_vad=cfg.vad_adaptive,
        device=cfg.mic_device,
    )
    sys_audio = SystemAudioMonitor()
    stt_model_mgr = STTModelManager(bus=bus)
    turn_model_mgr = TurnModelManager(bus=bus)
    engine = StreamEngine(
        config=cfg,
        state=state,
        cast=cast,
        memory=memory,
        registry=registry,
        bus=bus,
        screen=screen,
        audio=audio,
        progression=progression,
        system_audio=sys_audio,
        turn_model_mgr=turn_model_mgr,
    )
    pacer = HypePacer(
        bus=bus,
        state=state,
        chat_chaos=cfg.chat_chaos,
        include_streamers=cfg.include_streamers,
        chat_language=cfg.chat_language,
    )
    media_queue = MediaQueue(
        bus=bus,
        sfx_volume=cfg.sfx_volume,
        tts_volume=cfg.tts_volume,
        sfx_enabled=cfg.sfx_enabled,
        tts_enabled=cfg.tts_enabled,
        tts_voice=cfg.tts_voice,
        tts_rate=cfg.tts_rate,
        tts_pitch=cfg.tts_pitch,
    )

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

    def _overlay_mask_provider(w: int, h: int) -> list[tuple[int, int, int, int]]:
        if (
            args.no_overlay
            or not cfg.exclude_overlay_from_capture
            or not overlay_ctrl.visible
            or overlay_ctrl.capture_excluded_active
        ):
            return []
        return widget_layout_to_rects(cfg.widget_layout, w, h)

    screen.overlay_mask_provider = _overlay_mask_provider

    def _backend_thread() -> None:
        loop = asyncio.new_event_loop()
        asyncio.set_event_loop(loop)
        loop_holder["loop"] = loop
        stt_model_mgr.loop = loop
        turn_model_mgr.loop = loop

        async def _serve() -> None:
            await pacer.start()
            await media_queue.start()
            if cfg.demo_mode:
                await engine.start()

            uv_cfg = build_uvicorn_config(app, host=host, port=port)
            server = uvicorn.Server(uv_cfg)
            server.install_signal_handlers = lambda: None
            loop_holder["server"] = server
            backend_ready.set()
            await server.serve()

            await engine.stop()
            await engine.aclose()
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

    # Create dispatcher before app so /api/config can hot-reload hotkeys
    dispatcher = HotkeyDispatcher(
        loop=None,
        bus=bus,
        state=state,
        challenges=chal_feat,
        overlay_ctrl=overlay_ctrl,
        audio=audio,
        hotkeys=cfg.hotkeys,
    )
    app = create_app(
        config=cfg,
        state=state,
        cast=cast,
        memory=memory,
        registry=registry,
        bus=bus,
        engine=engine,
        overlay_ctrl=overlay_ctrl,
        pacer=pacer,
        media_queue=media_queue,
        hotkey_dispatcher=dispatcher,
        progression=progression,
        stt_model_mgr=stt_model_mgr,
        turn_model_mgr=turn_model_mgr,
    )

    port_res = ensure_port_available(host, port)
    if not port_res.ok:
        logger.error("%s", port_res.message)
        return 1

    t_backend = threading.Thread(target=_backend_thread, daemon=True, name="StreamSimBackend")
    t_backend.start()
    backend_ready.wait(timeout=10.0)
    if loop_holder["loop"] is not None:
        dispatcher.loop = loop_holder["loop"]
    if not wait_for_server_ready(host, port, timeout=10.0):
        logger.error("Backend server did not bind %s:%s within 10s.", host, port)

    hk_listener = keyboard.Listener(
        on_press=dispatcher.on_key_press,
        on_release=dispatcher.on_key_release,
        daemon=True,
    )
    hk_listener.start()

    def _shutdown(_icon: Any = None, _item: Any = None) -> None:
        shutdown_event.set()
        overlay_ctrl.stop_watchdog()
        sys_audio.stop()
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
            pystray.MenuItem("Open Dashboard", lambda: webbrowser.open(f"http://{host}:{port}/dashboard")),
            pystray.MenuItem(f"Toggle Edit Mode ({cfg.hotkeys.edit_mode.upper()})", lambda: overlay_ctrl.toggle_edit_mode()),
            pystray.MenuItem(f"Show/Hide Overlay ({cfg.hotkeys.panic_hide.upper()})", lambda: overlay_ctrl.toggle_visible()),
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

        win = create_overlay_window(f"http://{host}:{port}/overlay", overlay_ctrl)
        loop_holder["window"] = win
        webview.start(gui="edgechromium")
        _shutdown()

    return 0


if __name__ == "__main__":
    sys.exit(main())
