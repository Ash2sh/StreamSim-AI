from __future__ import annotations

from pathlib import Path
from unittest.mock import AsyncMock, MagicMock

from capture.system_audio import SystemAudioMonitor
from config import AppConfig
from core.cast import CastManager
from core.engine import StreamEngine
from core.event_bus import EventBus
from core.features.registry import FeatureRegistry
from core.memory import StreamMemory
from core.state import StreamState


def test_system_audio_monitor_classification_spike_latch_and_graceful_fallback() -> None:
    peaks = [0.05]
    mon = SystemAudioMonitor(peak_reader=lambda: peaks[0])

    # Baseline samples -> normal
    for _ in range(5):
        mon.sample_once()
    assert mon.consume_cue() == "normal"

    # Sudden jump -> latched spike consumed once
    peaks[0] = 0.85
    mon.sample_once()
    assert mon.consume_cue() == "spike"
    # Second consume without new spike returns sustained state
    assert mon.consume_cue() in ("loud_action", "normal", "music")

    # Sustained near-silence -> quiet
    peaks[0] = 0.002
    for _ in range(30):
        mon.sample_once()
    assert mon.consume_cue() == "quiet"

    # Unavailable reader degrades gracefully without raising
    bad_mon = SystemAudioMonitor(peak_reader=lambda: (_ for _ in ()).throw(RuntimeError("no COM")))
    bad_mon.sample_once()
    assert bad_mon.consume_cue() == "normal"

    # Start / stop background thread cleanly
    mon.start()
    try:
        assert mon._thread is not None and mon._thread.is_alive()
    finally:
        mon.stop()
    assert mon._thread is None


async def test_engine_integrates_desktop_audio_cue_into_context_and_hype(tmp_data_dir: Path) -> None:
    bus = EventBus()
    state = StreamState()
    state.hype = 20

    mock_sys_audio = MagicMock()
    mock_sys_audio.consume_cue.return_value = "spike"
    mock_screen = MagicMock()
    mock_screen.last_activity = "active"
    mock_screen.capture_if_changed.return_value = (b"\xff\xd8fake", False)
    mock_client = MagicMock()
    mock_client.can_call.return_value = True
    mock_client.analyze = AsyncMock(return_value=MagicMock(skip=False, scene_summary="Explosion", hype_delta=0, stream_context_update=MagicMock(should_update=False), interaction_updates=[], memorable_moment=MagicMock(should_save=False), messages=[], events=[]))

    engine = StreamEngine(
        config=AppConfig(system_audio_enabled=True),
        state=state,
        cast=CastManager(bus=bus),
        memory=StreamMemory(),
        registry=FeatureRegistry(),
        bus=bus,
        client=mock_client,
        screen=mock_screen,
        system_audio=mock_sys_audio,
        active_window_provider=lambda: None,
    )
    await engine._run_live_tick()
    sent_ctx = mock_client.analyze.call_args[0][1]
    assert sent_ctx["desktop_audio"] == "spike"
    assert state.hype > 20


def test_win32_core_audio_meter_cleans_up_on_init_failure(monkeypatch) -> None:
    import pytest
    from capture.system_audio import _Win32CoreAudioMeter

    closed = {"called": False}

    def _boom(self) -> None:
        raise OSError("COM init failure")

    def _fake_close(self) -> None:
        closed["called"] = True

    monkeypatch.setattr(_Win32CoreAudioMeter, "_init_com", _boom)
    monkeypatch.setattr(_Win32CoreAudioMeter, "close", _fake_close)
    with pytest.raises(OSError, match="COM init failure"):
        _Win32CoreAudioMeter()
    assert closed["called"] is True
