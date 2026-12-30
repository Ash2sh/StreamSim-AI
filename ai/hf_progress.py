from __future__ import annotations

import io
import threading
from typing import Any, Callable

from huggingface_hub.utils import tqdm as hf_tqdm


def build_hf_progress_tqdm(
    label: str,
    progress_cb: Callable[[int, str], None],
) -> type[hf_tqdm]:
    """Build a real huggingface_hub.utils.tqdm subclass reporting 5..98% cleanly without console output."""
    lock = threading.Lock()
    state: dict[str, Any] = {"max_pct": 5, "seen_bytes": False}

    class _HubProgressTqdm(hf_tqdm):
        def __init__(self, *args: Any, **kwargs: Any) -> None:
            kwargs.pop("name", None)
            kwargs["disable"] = False
            kwargs.setdefault("file", io.StringIO())
            self._is_byte_bar = str(kwargs.get("unit", "") or "").upper() == "B"
            super().__init__(*args, **kwargs)
            self.disable = False
            self._is_byte_bar = str(getattr(self, "unit", "") or "").upper() == "B"

        def _maybe_report(self) -> None:
            total = float(getattr(self, "total", 0) or 0.0)
            n = float(getattr(self, "n", 0) or 0.0)
            if total <= 0.0:
                return
            with lock:
                if self._is_byte_bar:
                    state["seen_bytes"] = True
                elif state["seen_bytes"]:
                    return
                pct = max(5, min(98, int((n / total) * 100.0)))
                if pct > state["max_pct"]:
                    state["max_pct"] = pct
                    progress_cb(pct, f"Downloading {label}... {pct}%")

        def update(self, n: int | float | None = 1) -> bool | None:
            res = super().update(n if n is not None else 1)
            self._maybe_report()
            return res

        def refresh(self, nolock: bool = False, lock_args: Any = None) -> None:
            super().refresh(nolock=nolock, lock_args=lock_args)
            self._maybe_report()

        def display(self, msg: Any = None, pos: Any = None) -> bool:
            return True

        def clear(self, nolock: bool = False) -> None:
            pass

    return _HubProgressTqdm
