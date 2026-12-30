from __future__ import annotations

import logging
import os
import socket
import time
from dataclasses import dataclass
from typing import Iterable, Optional

logger = logging.getLogger(__name__)


@dataclass
class PortGuardResult:
    ok: bool
    action: str  # "free" | "recovered" | "occupied_by_other"
    pid: Optional[int] = None
    process_name: str = ""
    message: str = ""


def _is_port_free(host: str, port: int) -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            sock.bind((host, port))
            return True
        except OSError:
            return False


def is_streamsim_process(name: str, cmdline: Iterable[str]) -> bool:
    """Return True only when a process clearly belongs to StreamSim-AI."""
    low_name = (name or "").strip().casefold()
    if "streamsim" in low_name:
        return True
    cmd_joined = " ".join(str(a or "") for a in cmdline).casefold()
    if "streamsim" in cmd_joined and ("main.py" in cmd_joined or "streamsim-ai" in cmd_joined):
        return True
    return False


def _inspect_and_recover_port(host: str, port: int, wait_sec: float) -> PortGuardResult:
    import psutil  # noqa: PLC0415

    own_pid = os.getpid()
    listener_pid: Optional[int] = None
    try:
        for conn in psutil.net_connections(kind="inet"):
            laddr = getattr(conn, "laddr", None)
            if laddr and getattr(laddr, "port", None) == port and str(getattr(conn, "status", "")).upper() == "LISTEN":
                if conn.pid and conn.pid != own_pid:
                    listener_pid = int(conn.pid)
                    break
    except Exception as exc:
        logger.debug("psutil.net_connections failed on port %s: %s", port, exc)

    if listener_pid is None:
        return PortGuardResult(
            ok=False,
            action="occupied_by_other",
            message=f"Port {host}:{port} is already in use by an unknown process.",
        )

    proc_name = ""
    cmdline: list[str] = []
    try:
        proc = psutil.Process(listener_pid)
        proc_name = proc.name()
        cmdline = proc.cmdline()
        if not is_streamsim_process(proc_name, cmdline):
            msg = (
                f"Port {host}:{port} is already in use by unrelated process "
                f"{proc_name or 'unknown'} (PID {listener_pid}). Will not terminate it."
            )
            logger.error(msg)
            return PortGuardResult(
                ok=False,
                action="occupied_by_other",
                pid=listener_pid,
                process_name=proc_name,
                message=msg,
            )

        logger.warning("Terminating stale StreamSim-AI process %s (PID %s) holding port %s.", proc_name, listener_pid, port)
        proc.terminate()
        try:
            proc.wait(timeout=min(1.0, max(0.1, float(wait_sec))))
        except psutil.TimeoutExpired:
            logger.warning("Stale StreamSim-AI PID %s did not exit after terminate(); killing.", listener_pid)
            proc.kill()
    except psutil.NoSuchProcess:
        pass
    except Exception as exc:
        msg = f"Failed inspecting/recovering port {port} (PID {listener_pid}, {proc_name}): {exc}"
        logger.error(msg)
        return PortGuardResult(ok=False, action="occupied_by_other", pid=listener_pid, process_name=proc_name, message=msg)

    deadline = time.monotonic() + max(0.1, float(wait_sec))
    while time.monotonic() < deadline:
        if _is_port_free(host, port):
            return PortGuardResult(
                ok=True,
                action="recovered",
                pid=listener_pid,
                process_name=proc_name,
                message=f"Recovered port {port} from stale StreamSim-AI PID {listener_pid}.",
            )
        time.sleep(0.05)

    return PortGuardResult(
        ok=False,
        action="occupied_by_other",
        pid=listener_pid,
        process_name=proc_name,
        message=f"Port {host}:{port} remained busy after terminating PID {listener_pid}.",
    )


def ensure_port_available(host: str, port: int, wait_sec: float = 3.0) -> PortGuardResult:
    """Fast-path check if port is free; otherwise recover stale StreamSim-AI or report blocker."""
    if _is_port_free(host, port):
        return PortGuardResult(ok=True, action="free")
    return _inspect_and_recover_port(host, port, wait_sec=wait_sec)
