from __future__ import annotations

import asyncio
import socket
import sys
from pathlib import Path
from unittest.mock import MagicMock

import pytest

import config
from core.event_bus import EventBus
from core.features.challenges import ChallengesFeature
from core.state import ActiveChallenge, StreamState
from main import HotkeyDispatcher, build_uvicorn_config, parse_args, wait_for_server_ready


def test_cli_arg_parsing() -> None:
    args = parse_args(["--debug", "--demo", "--no-overlay", "--check", "--port", "9001"])
    assert args.debug is True
    assert args.demo is True
    assert args.no_overlay is True
    assert args.check is True
    assert args.port == 9001

    default_args = parse_args([])
    assert default_args.debug is False
    assert default_args.demo is False
    assert default_args.no_overlay is False
    assert default_args.check is False
    assert default_args.port is None


def test_frozen_resource_and_user_data_paths(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    meipass = tmp_path / "meipass"
    meipass.mkdir()
    exe_dir = tmp_path / "dist_app"
    exe_dir.mkdir()
    fake_exe = exe_dir / "StreamSim-AI.exe"
    fake_exe.write_bytes(b"")
    appdata = tmp_path / "AppData" / "Roaming"

    # 1. Frozen on Windows with APPDATA set -> %APPDATA%\StreamSim-AI (outside dist)
    monkeypatch.delenv("STREAMSIM_DATA_DIR", raising=False)
    monkeypatch.setenv("APPDATA", str(appdata))
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "platform", "win32")
    monkeypatch.setattr(sys, "_MEIPASS", str(meipass), raising=False)
    monkeypatch.setattr(sys, "executable", str(fake_exe))

    assert config.resource_path("overlay/web") == meipass / "overlay/web"
    cfg_path = config.user_data_path("config.json")
    assert cfg_path == appdata / "StreamSim-AI" / "config.json"
    assert cfg_path.parent != exe_dir

    # 2. Frozen on Windows without APPDATA -> ~/AppData/Roaming/StreamSim-AI
    monkeypatch.delenv("APPDATA", raising=False)
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: tmp_path / "home"))
    assert config.user_data_path("viewers.json") == tmp_path / "home" / "AppData" / "Roaming" / "StreamSim-AI" / "viewers.json"

    # 3. STREAMSIM_DATA_DIR override takes precedence even when frozen
    override = tmp_path / "custom_override"
    monkeypatch.setenv("STREAMSIM_DATA_DIR", str(override))
    assert config.user_data_path("stream_memory.json") == override / "stream_memory.json"

    # 4. Dev / non-frozen run without override -> repository root
    monkeypatch.delenv("STREAMSIM_DATA_DIR", raising=False)
    monkeypatch.setattr(sys, "frozen", False, raising=False)
    assert config.user_data_path("progression.json") == Path(config.__file__).resolve().parent / "progression.json"


async def test_hotkey_dispatcher_combo_and_cyrillic_vk_layout() -> None:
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
        debounce_sec=0.35,
    )

    from pynput.keyboard import Key, KeyCode

    # Hold Ctrl + Alt
    dispatcher.on_key_press(Key.ctrl_l)
    dispatcher.on_key_press(Key.alt_l)

    # Russian layout: physical 'E' key has vk=ord('E')=69, char='у'
    dispatcher.on_key_press(KeyCode(vk=ord("E"), char="у"))
    # Rapid repeat should be debounced
    dispatcher.on_key_press(KeyCode(vk=ord("E"), char="у"))
    assert overlay_ctrl.toggle_edit_mode.call_count == 1

    # Ctrl+Alt+M -> mic mute
    dispatcher.on_key_press(KeyCode(vk=ord("M"), char="ь"))
    assert state.mic_muted is True
    assert audio.muted is True

    # Ctrl+Alt+H -> panic hide/show
    dispatcher.on_key_press(KeyCode(vk=ord("H"), char="р"))
    overlay_ctrl.toggle_visible.assert_called_once()

    # Ctrl+Alt+9 -> complete challenge
    dispatcher.on_key_press(KeyCode(vk=ord("9"), char="9"))
    await asyncio.sleep(0.05)
    assert state.active_challenge is None

    # Ctrl+Alt+0 -> fail challenge
    state.active_challenge = ActiveChallenge("Fail", "Oops", 60, 20.0)
    dispatcher.on_key_press(KeyCode(vk=ord("0"), char="0"))
    await asyncio.sleep(0.05)
    assert state.active_challenge is None

    dispatcher.on_key_release(Key.ctrl_l)
    dispatcher.on_key_release(Key.alt_l)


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


def test_zero_vendor_mentions_in_repo() -> None:
    root = Path(__file__).resolve().parent.parent
    skip_dirs = {".venv", ".git", "dist", "build", "__pycache__", ".pytest_cache"}
    exts = {".py", ".html", ".js", ".css", ".md"}
    forbidden = "omni" + "route"
    offenders: list[str] = []
    for p in root.rglob("*"):
        if any(part in skip_dirs for part in p.parts):
            continue
        if p.is_file() and p.suffix in exts:
            txt = p.read_text(encoding="utf-8", errors="ignore")
            if forbidden in txt.lower():
                offenders.append(str(p.relative_to(root)))
    assert offenders == [], f"Vendor-specific mentions found in: {offenders}"


def test_build_script_bundles_usernames_csv() -> None:
    root = Path(__file__).resolve().parent.parent
    ps1 = (root / "scripts" / "build_exe.ps1").read_text(encoding="utf-8")
    assert "usernames.csv" in ps1


def test_run_check_verifies_dashboard_modular_assets() -> None:
    import main

    src = Path(main.__file__).read_text(encoding="utf-8")
    assert "overlay/web/dashboard.css" in src
    assert "overlay/web/dashboard.js" in src
    assert main._run_check() == 0


def test_build_script_preserves_dist_user_json_files() -> None:
    root = Path(__file__).resolve().parent.parent
    ps1 = (root / "scripts" / "build_exe.ps1").read_text(encoding="utf-8")
    assert "*.json" in ps1
    assert "BackupDir" in ps1
    assert "finally" in ps1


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


def test_build_script_excludes_unused_stdlib_bloat() -> None:
    root = Path(__file__).resolve().parent.parent
    ps1 = (root / "scripts" / "build_exe.ps1").read_text(encoding="utf-8")
    for mod in ("tkinter", "unittest", "pydoc", "doctest", "lib2to3"):
        assert f"--exclude-module {mod}" in ps1
