from __future__ import annotations

import asyncio
import socket
import sys
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock

import pytest

import config
from core.event_bus import EventBus
from core.features.challenges import ChallengesFeature
from core.state import ActiveChallenge, StreamState
from main import HotkeyDispatcher, build_uvicorn_config, parse_args, wait_for_server_ready


def test_cli_arg_parsing() -> None:
    args = parse_args(["--debug", "--demo", "--no-overlay", "--check"])
    assert args.debug is True
    assert args.demo is True
    assert args.no_overlay is True
    assert args.check is True

    default_args = parse_args([])
    assert default_args.debug is False
    assert default_args.demo is False
    assert default_args.no_overlay is False
    assert default_args.check is False


def test_frozen_resource_and_user_data_paths(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    meipass = tmp_path / "meipass"
    meipass.mkdir()
    exe_dir = tmp_path / "dist_app"
    exe_dir.mkdir()
    fake_exe = exe_dir / "StreamSim-AI.exe"
    fake_exe.write_bytes(b"")

    monkeypatch.delenv("STREAMSIM_DATA_DIR", raising=False)
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "_MEIPASS", str(meipass), raising=False)
    monkeypatch.setattr(sys, "executable", str(fake_exe))

    assert config.resource_path("overlay/web") == meipass / "overlay/web"
    assert config.user_data_path("config.json") == exe_dir / "config.json"


async def test_hotkey_dispatcher_f7_to_f11() -> None:
    loop = asyncio.get_running_loop()
    bus = EventBus()
    state = StreamState()
    state.active_challenge = ActiveChallenge("Win", "Do it", 60, 20.0)
    challenges = ChallengesFeature()
    overlay_ctrl = MagicMock()
    audio = MagicMock()

    dispatcher = HotkeyDispatcher(
        loop=loop,
        bus=bus,
        state=state,
        challenges=challenges,
        overlay_ctrl=overlay_ctrl,
        audio=audio,
    )

    from pynput.keyboard import Key

    dispatcher.on_key_press(Key.f7)
    assert state.mic_muted is True
    assert audio.muted is True

    dispatcher.on_key_press(Key.f8)
    overlay_ctrl.toggle_edit_mode.assert_called_once()

    dispatcher.on_key_press(Key.f11)
    overlay_ctrl.toggle_visible.assert_called_once()

    dispatcher.on_key_press(Key.f9)
    await asyncio.sleep(0.05)
    assert state.active_challenge is None

    state.active_challenge = ActiveChallenge("Fail", "Oops", 60, 20.0)
    dispatcher.on_key_press(Key.f10)
    await asyncio.sleep(0.05)
    assert state.active_challenge is None


async def test_hotkey_dispatcher_debounces_rapid_f8_presses() -> None:
    loop = asyncio.get_running_loop()
    bus = EventBus()
    state = StreamState()
    overlay_ctrl = MagicMock()
    dispatcher = HotkeyDispatcher(
        loop=loop,
        bus=bus,
        state=state,
        challenges=ChallengesFeature(),
        overlay_ctrl=overlay_ctrl,
        debounce_sec=0.35,
    )
    from pynput.keyboard import Key

    dispatcher.on_key_press(Key.f8)
    dispatcher.on_key_press(Key.f8)
    dispatcher.on_key_press(Key.f8)
    assert overlay_ctrl.toggle_edit_mode.call_count == 1


def test_static_repo_hygiene() -> None:
    root = Path(__file__).resolve().parent.parent
    css = (root / "overlay" / "web" / "overlay.css").read_text(encoding="utf-8").lower()
    assert "backdrop-filter" not in css

    req = (root / "requirements.txt").read_text(encoding="utf-8").lower()
    assert "torch" not in req
    assert "sentence-transformers" not in req

    for py_file in root.rglob("*.py"):
        if ".venv" in py_file.parts or "tests" in py_file.parts or py_file.name == "bench_perf.py":
            continue
        text = py_file.read_text(encoding="utf-8", errors="ignore")
        assert "pygame.init(" not in text, f"Banned pygame.init( in {py_file}"


def test_uvicorn_config_works_when_stdio_is_none(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(sys, "stdout", None)
    monkeypatch.setattr(sys, "stderr", None)
    cfg = build_uvicorn_config(MagicMock(), "127.0.0.1", 8765)
    assert cfg.log_config is None
    cfg.configure_logging()


def test_wait_for_server_ready_detects_listening_socket() -> None:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
        probe.bind(("127.0.0.1", 0))
        free_port = probe.getsockname()[1]

    assert wait_for_server_ready("127.0.0.1", free_port, timeout=0.2) is False

    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as srv:
        srv.bind(("127.0.0.1", 0))
        srv.listen(1)
        port = srv.getsockname()[1]
        assert wait_for_server_ready("127.0.0.1", port, timeout=1.0) is True
