from __future__ import annotations

import asyncio
import logging
import threading
from pathlib import Path
from typing import Any, Callable, Optional

from ai.hf_progress import build_hf_progress_tqdm
from ai.turn_detector import SMART_TURN_FILENAME, SMART_TURN_REPO_ID
from config import user_data_path
from core.event_bus import EventBus

logger = logging.getLogger(__name__)


def find_cached_smart_turn_model() -> Optional[Path]:
    """Check local user_data/models and Hugging Face cache without any network I/O."""
    local_path = user_data_path("models") / SMART_TURN_FILENAME
    if local_path.exists() and local_path.stat().st_size > 0:
        return local_path
    try:
        from huggingface_hub import try_to_load_from_cache  # type: ignore

        cached = try_to_load_from_cache(repo_id=SMART_TURN_REPO_ID, filename=SMART_TURN_FILENAME)
        if isinstance(cached, str) and cached:
            p = Path(cached)
            if p.exists() and p.stat().st_size > 0:
                return p
    except Exception:
        pass
    return None


def _default_download_smart_turn(progress_cb: Callable[[int, str], None]) -> Path:
    from huggingface_hub import hf_hub_download  # type: ignore

    models_dir = user_data_path("models")
    models_dir.mkdir(parents=True, exist_ok=True)
    progress_cb(10, f"Downloading {SMART_TURN_FILENAME} (~8 MB)...")
    downloaded = hf_hub_download(
        repo_id=SMART_TURN_REPO_ID,
        filename=SMART_TURN_FILENAME,
        local_dir=str(models_dir),
        tqdm_class=build_hf_progress_tqdm(SMART_TURN_FILENAME, progress_cb),
    )
    progress_cb(100, f"{SMART_TURN_FILENAME} ready")
    return Path(downloaded)


class TurnModelManager:
    """Explicit manual download and cache inspection for Smart Turn v3 ONNX CPU model."""

    def __init__(
        self,
        bus: Optional[EventBus] = None,
        loop: Optional[asyncio.AbstractEventLoop] = None,
        find_cached_fn: Optional[Callable[[], Optional[Path]]] = None,
        download_fn: Optional[Callable[[Callable[[int, str], None]], Path]] = None,
    ) -> None:
        self.bus = bus
        self.loop = loop
        self._find_cached_fn = find_cached_fn or find_cached_smart_turn_model
        self._download_fn = download_fn or _default_download_smart_turn
        self._lock = threading.Lock()
        self._thread: Optional[threading.Thread] = None
        self._state: str = "idle"
        self._progress: int = 0
        self._message: str = ""
        self._error: str = ""

    def model_path(self) -> Optional[Path]:
        return self._find_cached_fn()

    def is_installed(self) -> bool:
        return self.model_path() is not None

    def status(self) -> dict[str, Any]:
        with self._lock:
            return {
                "state": self._state,
                "model": SMART_TURN_FILENAME,
                "progress": self._progress,
                "message": self._message,
                "error": self._error,
            }

    def _emit_progress(self) -> None:
        if self.bus is None:
            return
        payload = {"type": "turn_download_progress", "payload": self.status()}
        if self.loop is not None and not self.loop.is_closed():
            asyncio.run_coroutine_threadsafe(self.bus.publish("ws.broadcast", payload), self.loop)

    def start_install(self, on_complete: Optional[Callable[[Path], None]] = None) -> dict[str, Any]:
        with self._lock:
            if self._state == "downloading":
                return {"started": False, "error": f"Already downloading {SMART_TURN_FILENAME}"}
            self._state = "downloading"
            self._progress = 5
            self._message = f"Preparing {SMART_TURN_FILENAME}..."
            self._error = ""

        self._emit_progress()

        def _progress_cb(pct: int, msg: str) -> None:
            with self._lock:
                self._progress = max(0, min(100, int(pct)))
                self._message = str(msg)
            self._emit_progress()

        def _worker() -> None:
            try:
                path = self._download_fn(_progress_cb)
                with self._lock:
                    self._state = "installed"
                    self._progress = 100
                    self._message = f"{SMART_TURN_FILENAME} ready"
                    self._error = ""
                if on_complete is not None:
                    on_complete(path)
            except Exception as exc:
                logger.warning("Smart Turn v3 download failed: %s", exc)
                with self._lock:
                    self._state = "error"
                    self._error = str(exc)
                    self._message = f"Download failed: {exc}"
            finally:
                self._emit_progress()

        self._thread = threading.Thread(target=_worker, daemon=True, name="TurnModelInstall")
        self._thread.start()
        return {"started": True, "model": SMART_TURN_FILENAME}
