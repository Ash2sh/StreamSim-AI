from __future__ import annotations

import asyncio
from pathlib import Path
from unittest.mock import MagicMock

import numpy as np
from fastapi.testclient import TestClient

from ai.stt import SpeechToText
from ai.stt_models import STTModelManager
from capture.audio import AudioCapturer
from config import AppConfig
from core.cast import CastManager
from core.engine import StreamEngine
from core.event_bus import EventBus
from core.features.registry import FeatureRegistry
from core.memory import StreamMemory
from core.state import StreamState
from core.ws_server import create_app


def test_stt_model_manager_lists_and_downloads_with_progress() -> None:
    installed_set = {"tiny.en"}
    events: list[dict] = []
    bus = EventBus()
    bus.subscribe("ws.broadcast", lambda p: events.append(p) if p.get("type") == "stt_download_progress" else None)

    def fake_download(model_id: str, progress_cb) -> None:
        progress_cb(25, "Downloading...")
        progress_cb(100, "Installed")
        installed_set.add(model_id)

    mgr = STTModelManager(
        bus=bus,
        is_installed_fn=lambda m: m in installed_set,
        download_fn=fake_download,
    )
    models = mgr.list_models()
    by_id = {m["id"]: m for m in models}
    assert by_id["tiny.en"]["installed"] is True
    assert by_id["base"]["installed"] is False

    # Start install in background and wait briefly
    res = mgr.start_install("base")
    assert res["started"] is True
    if mgr._thread is not None:
        mgr._thread.join(timeout=2.0)

    assert mgr.is_installed("base") is True
    assert mgr.status()["state"] == "installed"
    assert mgr.status()["progress"] == 100


async def test_stt_local_model_never_auto_downloads_and_preload_updates_state() -> None:
    # _get_local_model passes local_files_only=True
    stt = SpeechToText(stt_mode="local", local_whisper_model="small")
    fake_cls = MagicMock(side_effect=RuntimeError("missing local files"))
    import builtins
    orig_import = builtins.__import__

    class FakeFW:
        WhisperModel = fake_cls

    def fake_import(name, *args, **kwargs):
        if name == "faster_whisper":
            return FakeFW
        return orig_import(name, *args, **kwargs)

    builtins.__import__ = fake_import
    try:
        assert stt._get_local_model() is None
    finally:
        builtins.__import__ = orig_import

    assert fake_cls.call_args.kwargs.get("local_files_only") is True

    # preload_local_model transitions load_state -> ready
    states: list[str] = []
    stt2 = SpeechToText(stt_mode="local", local_whisper_model="tiny.en")
    stt2._load_model_sync = lambda: MagicMock()  # type: ignore[method-assign]
    ok = await stt2.preload_local_model(on_status=lambda p: states.append(p["state"]))
    assert ok is True
    assert stt2.load_state == "ready"
    assert states == ["loading", "ready"]


def test_audio_capturer_preview_mode_and_live_handoff() -> None:
    emitted: list[np.ndarray] = []
    cap = AudioCapturer(
        sample_rate=16000,
        chunk_samples=1600,
        vad_threshold=0.005,
        silence_sec=0.1,
        min_speech_sec=0.1,
        adaptive_vad=False,
        on_utterance=emitted.append,
    )
    cap._start_stream = MagicMock()  # type: ignore[method-assign]
    cap._stop_stream = MagicMock()  # type: ignore[method-assign]

    cap.touch_preview(ttl_sec=5.0)
    assert cap.preview_mode is True
    cap._start_stream.assert_called_once()

    t = np.arange(1600, dtype=np.float32) / 16000.0
    voiced = 0.05 * np.sin(2.0 * np.pi * 440.0 * t).astype(np.float32)
    cap.process_chunk(voiced)
    assert cap.last_rms > 0.0
    cap.process_chunk(voiced)
    cap.process_chunk(np.zeros(1600, dtype=np.float32))
    # Preview mode updates RMS without emitting utterances
    assert emitted == []

    # Entering live mode hands off without reopening stream
    cap._stream = MagicMock()
    cap.enter_live_mode()
    assert cap.preview_mode is False
    cap._stop_stream.assert_not_called()

    cap.process_chunk(voiced)
    cap.process_chunk(voiced)
    cap.process_chunk(np.zeros(1600, dtype=np.float32))
    assert len(emitted) == 1


def test_stream_start_returns_409_when_stt_model_missing_and_allows_when_installed(tmp_data_dir: Path) -> None:
    bus = EventBus()
    cfg = AppConfig(demo_mode=False, stt_mode="local", local_whisper_model="small")
    state = StreamState()
    cast = CastManager(bus=bus)
    mem = StreamMemory()
    reg = FeatureRegistry()
    audio = AudioCapturer()
    audio.touch_preview = MagicMock()  # type: ignore[method-assign]
    engine = StreamEngine(config=cfg, state=state, cast=cast, memory=mem, registry=reg, bus=bus, audio=audio)

    installed = {"tiny.en"}
    mgr = STTModelManager(bus=bus, is_installed_fn=lambda m: m in installed, download_fn=lambda _m, _cb: None)
    app = create_app(
        config=cfg,
        state=state,
        cast=cast,
        memory=mem,
        registry=reg,
        bus=bus,
        engine=engine,
        stt_model_mgr=mgr,
    )
    client = TestClient(app)

    # Preview mic level triggers audio.touch_preview()
    r_mic = client.get("/api/audio/level?preview=1")
    assert r_mic.status_code == 200
    audio.touch_preview.assert_called_once()

    # Missing model -> 409 stt_model_not_installed
    r_409 = client.post("/api/stream/start")
    assert r_409.status_code == 409
    assert r_409.json()["code"] == "stt_model_not_installed"
    assert r_409.json()["model"] == "small"

    # Installed model -> 200 OK
    installed.add("small")
    r_200 = client.post("/api/stream/start")
    assert r_200.status_code == 200
    client.post("/api/stream/stop")


def test_hf_progress_tqdm_satisfies_real_huggingface_hub_contract(capsys) -> None:
    import importlib
    import logging
    from unittest.mock import patch

    from huggingface_hub.utils import tqdm as hf_tqdm

    from ai.hf_progress import build_hf_progress_tqdm
    from ai.stt_models import _default_download
    from ai.turn_models import _default_download_smart_turn

    hf_tqdm_mod = importlib.import_module("huggingface_hub.utils.tqdm")

    updates: list[tuple[int, str]] = []
    tqdm_cls = build_hf_progress_tqdm("tiny.en", lambda pct, msg: updates.append((pct, msg)))
    assert issubclass(tqdm_cls, hf_tqdm)

    # Instantiate via REAL huggingface_hub._create_progress_bar (including disable=True/None)
    bar = hf_tqdm_mod._create_progress_bar(
        cls=tqdm_cls,
        log_level=logging.WARNING,
        name="huggingface_hub.snapshot_download.transfer",
        desc="Downloading bytes",
        total=1000,
        initial=0,
        unit="B",
        unit_scale=True,
    )
    assert bar.disable is False
    with bar:
        bar.update(250)
        bar.refresh()
        bar.update(500)
        bar.set_postfix_str("12MB/s")
        bar.set_description_str("Download complete")
        bar.set_description("Reconstruction complete")
        bar.reset(total=2000)
        bar.update(1000)

    captured = capsys.readouterr()
    assert captured.out == ""
    assert captured.err == ""
    pcts = [p for p, _ in updates]
    assert pcts and pcts == sorted(pcts)
    assert all(5 <= p <= 98 for p in pcts)
    assert pcts[-1] >= 70

    # Verify _default_download and _default_download_smart_turn pass a real hf_tqdm subclass
    seen_classes: list[type] = []

    def _fake_snapshot(*args, **kwargs):
        seen_classes.append(kwargs["tqdm_class"])
        return "C:/fake"

    def _fake_hub_dl(*args, **kwargs):
        seen_classes.append(kwargs["tqdm_class"])
        return "C:/fake/model.onnx"

    with (
        patch("huggingface_hub.snapshot_download", side_effect=_fake_snapshot),
        patch("huggingface_hub.hf_hub_download", side_effect=_fake_hub_dl),
    ):
        _default_download("tiny.en", lambda _p, _m: None)
        _default_download_smart_turn(lambda _p, _m: None)

    assert len(seen_classes) == 2
    assert all(isinstance(c, type) and issubclass(c, hf_tqdm) for c in seen_classes)
