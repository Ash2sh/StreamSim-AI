from __future__ import annotations

import asyncio
import logging
import socket
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

import numpy as np
import pytest

from ai.schemas import LLMResponse
from capture.privacy_guard import DEFAULT_PRIVACY_DENYLIST, is_window_blocked
from capture.window_info import get_active_window_info
from config import AppConfig
from core.cast import CastManager
from core.engine import StreamEngine
from core.event_bus import EventBus
from core.features.registry import FeatureRegistry
from core.memory import StreamMemory
from core.port_guard import ensure_port_available, is_streamsim_process
from core.state import StreamState


def test_window_info_preserves_raw_title_and_privacy_guard_blocks_sensitive_apps() -> None:
    info = get_active_window_info(
        get_foreground_hwnd=lambda: 100,
        get_window_title=lambda _h: "My Secret — Chrome [Incognito]",
        get_window_pid=lambda _h: 999999,
        get_process_name=lambda _p: "chrome.exe",
        own_pid=12345,
    )
    assert info is not None
    assert info["title"] == "My Secret — Chrome"
    assert info["raw_title"] == "My Secret — Chrome [Incognito]"

    assert len(DEFAULT_PRIVACY_DENYLIST) >= 8
    blocked, reason = is_window_blocked(info, enabled=True)
    assert blocked is True and "incognito" in reason.lower()

    # Password manager / banking / RU private / custom denylist
    assert is_window_blocked({"process": "KeePassXC.exe", "title": "vault.kdbx"}, enabled=True)[0] is True
    assert is_window_blocked({"process": "chrome.exe", "title": "СберБанк Онлайн"}, enabled=True)[0] is True
    assert is_window_blocked({"process": "browser.exe", "raw_title": "Яндекс — Инкогнито"}, enabled=True)[0] is True
    assert is_window_blocked({"process": "my_secret_app.exe", "title": "Work"}, enabled=True, denylist=["my_secret_app"])[0] is True

    # Normal games/apps are allowed, and disabled guard allows everything
    assert is_window_blocked({"process": "eldenring.exe", "title": "ELDEN RING"}, enabled=True)[0] is False
    assert is_window_blocked(info, enabled=False)[0] is False


def test_engine_pauses_screen_capture_on_blocked_window_but_allows_voice(tmp_data_dir: Path) -> None:
    async def _run() -> None:
        cfg = AppConfig(demo_mode=False, api_key="test-key", api_cooldown_sec=4.0, privacy_guard_enabled=True)
        bus = EventBus()
        state = StreamState()
        state.is_live = True
        cast = CastManager(bus=bus)
        mem = StreamMemory()
        reg = FeatureRegistry()

        screen = MagicMock()
        screen.capture_if_changed = MagicMock(return_value=(b"fakejpeg", False))
        client = MagicMock()
        client.can_call.return_value = True
        client.analyze = AsyncMock(return_value=LLMResponse(scene_summary="", hype_delta=2, messages=[]))
        stt = MagicMock()
        stt.transcribe_or_wav = AsyncMock(return_value=("hey chat check this out", None))

        engine = StreamEngine(
            config=cfg,
            state=state,
            cast=cast,
            memory=mem,
            registry=reg,
            bus=bus,
            client=client,
            stt=stt,
            screen=screen,
            audio=None,
            active_window_provider=lambda: {
                "process": "1Password.exe",
                "title": "1Password Vault",
                "raw_title": "1Password Vault",
            },
        )
        engine._speech_queue.put_nowait((np.zeros(16000, dtype=np.float32), "normal"))
        await engine._run_live_tick()

        # Screen capture was NOT called, jpeg_bytes is None, and sensitive title wasn't leaked to LLM
        screen.capture_if_changed.assert_not_called()
        client.analyze.assert_awaited_once()
        _, user_ctx = client.analyze.call_args[0]
        assert client.analyze.call_args.kwargs.get("jpeg_bytes") is None
        assert "active_window" not in user_ctx
        assert user_ctx.get("privacy_paused") is True
        assert user_ctx.get("streamer_just_spoke") == "hey chat check this out"

    asyncio.run(_run())


def test_port_guard_free_port_recovers_orphan_and_refuses_unrelated_process(caplog: pytest.LogCaptureFixture) -> None:
    # 1. Free port fast-path: pick ephemeral free port
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        free_port = s.getsockname()[1]

    with patch("core.port_guard._inspect_and_recover_port") as mock_recover:
        res_free = ensure_port_available("127.0.0.1", free_port)
        assert res_free.ok is True
        assert res_free.action == "free"
        mock_recover.assert_not_called()

    assert is_streamsim_process("StreamSim-AI.exe", ["StreamSim-AI.exe", "--demo"]) is True
    assert is_streamsim_process("python.exe", ["python.exe", "D:\\Programming\\python\\StreamSim\\main.py"]) is True
    assert is_streamsim_process("node.exe", ["node.exe", "server.js"]) is False

    # 2. Simulate occupied port owned by stale StreamSim-AI -> terminates & recovers
    fake_conn = MagicMock()
    fake_conn.status = "LISTEN"
    fake_conn.laddr = MagicMock(port=8765)
    fake_conn.pid = 424242

    fake_proc = MagicMock()
    fake_proc.name.return_value = "StreamSim-AI.exe"
    fake_proc.cmdline.return_value = ["StreamSim-AI.exe"]

    with (
        patch("core.port_guard._is_port_free", side_effect=[False, True]),
        patch("psutil.net_connections", return_value=[fake_conn]),
        patch("psutil.Process", return_value=fake_proc),
    ):
        res_rec = ensure_port_available("127.0.0.1", 8765, wait_sec=0.2)
        assert res_rec.ok is True
        assert res_rec.action == "recovered"
        fake_proc.terminate.assert_called_once()

    # 3. Simulate occupied port owned by unrelated process -> NEVER terminates, logs clear PID/name
    other_proc = MagicMock()
    other_proc.name.return_value = "nginx.exe"
    other_proc.cmdline.return_value = ["nginx.exe"]

    with (
        caplog.at_level(logging.ERROR),
        patch("core.port_guard._is_port_free", return_value=False),
        patch("psutil.net_connections", return_value=[fake_conn]),
        patch("psutil.Process", return_value=other_proc),
    ):
        res_other = ensure_port_available("127.0.0.1", 8765, wait_sec=0.1)
        assert res_other.ok is False
        assert res_other.action == "occupied_by_other"
        assert res_other.pid == 424242
        assert res_other.process_name == "nginx.exe"
        other_proc.terminate.assert_not_called()
        other_proc.kill.assert_not_called()
        assert "424242" in caplog.text and "nginx.exe" in caplog.text

    # 4. Stale StreamSim-AI ignoring terminate() escalates to kill()
    import psutil as _psutil

    stubborn_proc = MagicMock()
    stubborn_proc.name.return_value = "StreamSim-AI.exe"
    stubborn_proc.cmdline.return_value = ["StreamSim-AI.exe"]
    stubborn_proc.wait.side_effect = _psutil.TimeoutExpired(1.0)
    with (
        patch("core.port_guard._is_port_free", side_effect=[False, True]),
        patch("psutil.net_connections", return_value=[fake_conn]),
        patch("psutil.Process", return_value=stubborn_proc),
    ):
        res_kill = ensure_port_available("127.0.0.1", 8765, wait_sec=0.2)
        assert res_kill.ok is True
        stubborn_proc.terminate.assert_called_once()
        stubborn_proc.kill.assert_called_once()
