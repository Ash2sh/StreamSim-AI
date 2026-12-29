from __future__ import annotations

import asyncio
import sys
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock

import pytest

import config
from core.event_bus import EventBus
from core.features.challenges import ChallengesFeature
from core.state import ActiveChallenge, StreamState
from main import HotkeyDispatcher, parse_args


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
