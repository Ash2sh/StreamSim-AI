from __future__ import annotations

import ctypes
import logging
import os
import re
import sys
from ctypes import wintypes
from typing import Callable, Optional

logger = logging.getLogger(__name__)

MAX_WINDOW_TITLE_LEN = 80
PROCESS_QUERY_LIMITED_INFORMATION = 0x1000

_PRIVATE_TAG_RE = re.compile(
    r"\s*(?:\[(?:inprivate|incognito|private(?:\s+browsing)?|инкогнито|приватный\s+просмотр)\]"
    r"|\((?:inprivate|incognito|private(?:\s+browsing)?|инкогнито|приватный\s+просмотр)\)"
    r"|(?:^|[—\-–|:]\s*)(?:inprivate|incognito|private\s+browsing|инкогнито|приватный\s+просмотр)(?:\s*[—\-–|:]\s*|$))",
    re.IGNORECASE,
)
_TRAILING_SEP_RE = re.compile(r"[\s\-–—|:]+$")
_MULTI_SPACE_RE = re.compile(r"\s{2,}")


def sanitize_window_title(title: str, max_len: int = MAX_WINDOW_TITLE_LEN) -> str:
    clean = _PRIVATE_TAG_RE.sub(" ", (title or "").strip())
    clean = _MULTI_SPACE_RE.sub(" ", clean).strip()
    clean = _TRAILING_SEP_RE.sub("", clean).strip()
    if len(clean) > max_len:
        return clean[: max_len - 3].rstrip() + "..."
    return clean


def _win32_foreground_hwnd() -> int:
    if sys.platform != "win32":
        return 0
    return int(ctypes.windll.user32.GetForegroundWindow() or 0)


def _win32_window_title(hwnd: int) -> str:
    if sys.platform != "win32" or not hwnd:
        return ""
    u32 = ctypes.windll.user32
    length = int(u32.GetWindowTextLengthW(hwnd) or 0)
    if length <= 0:
        return ""
    buf = ctypes.create_unicode_buffer(length + 1)
    u32.GetWindowTextW(hwnd, buf, length + 1)
    return buf.value or ""


def _win32_window_pid(hwnd: int) -> int:
    if sys.platform != "win32" or not hwnd:
        return 0
    pid = wintypes.DWORD(0)
    ctypes.windll.user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    return int(pid.value or 0)


def _win32_process_name(pid: int) -> str:
    if sys.platform != "win32" or not pid:
        return ""
    k32 = ctypes.windll.kernel32
    handle = k32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
    if not handle:
        return ""
    try:
        size = wintypes.DWORD(512)
        buf = ctypes.create_unicode_buffer(512)
        if k32.QueryFullProcessImageNameW(handle, 0, buf, ctypes.byref(size)):
            return os.path.basename(buf.value)
        return ""
    finally:
        k32.CloseHandle(handle)


def get_active_window_info(
    *,
    get_foreground_hwnd: Optional[Callable[[], int]] = None,
    get_window_title: Optional[Callable[[int], str]] = None,
    get_window_pid: Optional[Callable[[int], int]] = None,
    get_process_name: Optional[Callable[[int], str]] = None,
    own_pid: Optional[int] = None,
) -> Optional[dict[str, str]]:
    """Return compact foreground window {process, title}, ignoring StreamSim-AI's own windows."""
    try:
        fg_fn = get_foreground_hwnd or _win32_foreground_hwnd
        title_fn = get_window_title or _win32_window_title
        pid_fn = get_window_pid or _win32_window_pid
        proc_fn = get_process_name or _win32_process_name

        hwnd = fg_fn()
        if not hwnd:
            return None
        pid = pid_fn(hwnd)
        self_pid = os.getpid() if own_pid is None else own_pid
        if pid and pid == self_pid:
            return None

        raw_title = title_fn(hwnd)
        title = sanitize_window_title(raw_title)
        if "streamsim-ai" in title.casefold():
            return None

        proc = (proc_fn(pid) or "").strip() if pid else ""
        if not proc and not title:
            return None
        out: dict[str, str] = {}
        if proc:
            out["process"] = proc
        if title:
            out["title"] = title
        if raw_title:
            out["raw_title"] = raw_title
        return out
    except Exception as exc:
        logger.debug("get_active_window_info failed: %s", exc)
        return None
