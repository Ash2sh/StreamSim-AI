from __future__ import annotations

import asyncio
import logging
import threading
from typing import Any, Callable, Optional

from ai.stt import SUPPORTED_LOCAL_WHISPER_MODELS
from core.event_bus import EventBus

logger = logging.getLogger(__name__)

MODEL_CATALOG: list[dict[str, str]] = [
    {"id": "tiny.en", "label": "tiny.en (English · ~75 MB · Fastest)"},
    {"id": "base.en", "label": "base.en (English · ~145 MB · Balanced)"},
    {"id": "small.en", "label": "small.en (English · ~480 MB · Accurate)"},
    {"id": "tiny", "label": "tiny (Multilingual · ~75 MB · Fastest)"},
    {"id": "base", "label": "base (Multilingual · ~145 MB · Fast)"},
    {"id": "small", "label": "small (Multilingual · ~480 MB · Balanced)"},
    {"id": "medium", "label": "medium (Multilingual · ~1.5 GB · High Accuracy)"},
    {"id": "large-v3-turbo", "label": "large-v3-turbo (Multilingual · ~1.6 GB · Best)"},
]


def _default_is_installed(model_id: str) -> bool:
    if model_id not in SUPPORTED_LOCAL_WHISPER_MODELS:
        return False
    try:
        from faster_whisper.utils import download_model  # type: ignore

        path = download_model(model_id, local_files_only=True)
        return bool(path)
    except Exception:
        return False


def _default_download(model_id: str, progress_cb: Callable[[int, str], None]) -> None:
    from faster_whisper.utils import _MODELS  # type: ignore
    from huggingface_hub import snapshot_download  # type: ignore

    repo_id = _MODELS.get(model_id, model_id)
    progress_cb(5, f"Connecting to download {model_id}...")

    class _ProgressTqdm:
        def __init__(self, *args: Any, **kwargs: Any) -> None:
            self.total = float(kwargs.get("total") or 0.0)
            self.n = float(kwargs.get("initial") or 0.0)

        def update(self, n: float = 1) -> None:
            self.n += float(n or 0)
            if self.total > 0:
                pct = max(5, min(98, int((self.n / self.total) * 100)))
                progress_cb(pct, f"Downloading {model_id}... {pct}%")

        def close(self) -> None:
            pass

        def __enter__(self) -> "_ProgressTqdm":
            return self

        def __exit__(self, *_args: Any) -> None:
            self.close()

    snapshot_download(
        repo_id,
        allow_patterns=["config.json", "preprocessor_config.json", "model.bin", "tokenizer.json", "vocabulary.*"],
        tqdm_class=_ProgressTqdm,
    )
    progress_cb(100, f"{model_id} installed")


class STTModelManager:
    """Explicit manual download and cache inspection for local faster-whisper models."""

    def __init__(
        self,
        bus: Optional[EventBus] = None,
        loop: Optional[asyncio.AbstractEventLoop] = None,
        is_installed_fn: Optional[Callable[[str], bool]] = None,
        download_fn: Optional[Callable[[str, Callable[[int, str], None]], None]] = None,
    ) -> None:
        self.bus = bus
        self.loop = loop
        self._is_installed_fn = is_installed_fn or _default_is_installed
        self._download_fn = download_fn or _default_download
        self._lock = threading.Lock()
        self._thread: Optional[threading.Thread] = None
        self._state: str = "idle"
        self._model_id: str = ""
        self._progress: int = 0
        self._message: str = ""
        self._error: str = ""

    def is_installed(self, model_id: str) -> bool:
        clean = (model_id or "").strip()
        if not clean:
            return False
        return bool(self._is_installed_fn(clean))

    def list_models(self) -> list[dict[str, Any]]:
        return [
            {
                "id": item["id"],
                "label": item["label"],
                "installed": self.is_installed(item["id"]),
            }
            for item in MODEL_CATALOG
        ]

    def status(self) -> dict[str, Any]:
        with self._lock:
            return {
                "state": self._state,
                "model": self._model_id,
                "progress": self._progress,
                "message": self._message,
                "error": self._error,
            }

    def _emit_progress(self) -> None:
        if self.bus is None:
            return
        payload = {"type": "stt_download_progress", "payload": self.status()}
        if self.loop is not None and not self.loop.is_closed():
            asyncio.run_coroutine_threadsafe(self.bus.publish("ws.broadcast", payload), self.loop)

    def start_install(self, model_id: str) -> dict[str, Any]:
        clean = (model_id or "").strip()
        if clean not in SUPPORTED_LOCAL_WHISPER_MODELS:
            return {"started": False, "error": f"Unsupported model: {clean}"}
        with self._lock:
            if self._state == "downloading":
                return {"started": False, "error": f"Already downloading {self._model_id}"}
            self._state = "downloading"
            self._model_id = clean
            self._progress = 2
            self._message = f"Preparing {clean}..."
            self._error = ""

        self._emit_progress()

        def _progress_cb(pct: int, msg: str) -> None:
            with self._lock:
                self._progress = max(0, min(100, int(pct)))
                self._message = str(msg)
            self._emit_progress()

        def _worker() -> None:
            try:
                self._download_fn(clean, _progress_cb)
                with self._lock:
                    self._state = "installed"
                    self._progress = 100
                    self._message = f"{clean} ready"
                    self._error = ""
            except Exception as exc:
                logger.warning("STT model download failed for %s: %s", clean, exc)
                with self._lock:
                    self._state = "error"
                    self._error = str(exc)
                    self._message = f"Download failed: {exc}"
            finally:
                self._emit_progress()

        self._thread = threading.Thread(target=_worker, daemon=True, name=f"STTInstall-{clean}")
        self._thread.start()
        return {"started": True, "model": clean}
