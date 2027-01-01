from __future__ import annotations

import ctypes
import logging
import sys
import threading
import uuid
from ctypes import wintypes
from typing import Any, Callable, Optional

logger = logging.getLogger(__name__)


class _GUID(ctypes.Structure):
    _fields_ = [
        ("Data1", wintypes.DWORD),
        ("Data2", wintypes.WORD),
        ("Data3", wintypes.WORD),
        ("Data4", ctypes.c_ubyte * 8),
    ]

    @classmethod
    def from_str(cls, s: str) -> "_GUID":
        u = uuid.UUID(s)
        return cls(
            u.time_low,
            u.time_mid,
            u.time_hi_version,
            (ctypes.c_ubyte * 8).from_buffer_copy(u.bytes[8:]),
        )


class _Win32CoreAudioMeter:
    """Lightweight Windows WASAPI default render endpoint peak meter via Core Audio COM."""

    def __init__(self) -> None:
        self._ole32: Any = None
        self._enum_ptr = ctypes.c_void_p()
        self._dev_ptr = ctypes.c_void_p()
        self._meter_ptr = ctypes.c_void_p()
        self._get_peak_fn: Any = None
        self._com_inited = False
        try:
            self._init_com()
        except Exception:
            self.close()
            raise

    def _init_com(self) -> None:
        if sys.platform != "win32":
            raise OSError("WASAPI Core Audio is Windows-only")
        ole32 = ctypes.OleDLL("ole32")
        ole32.CoInitializeEx(None, 0)
        self._ole32 = ole32
        self._com_inited = True

        clsid_enum = _GUID.from_str("BCDE0395-E52F-467C-8E3D-C4579291692E")
        iid_enum = _GUID.from_str("A95664D2-9614-4F35-A746-DE8DB63617E6")
        iid_meter = _GUID.from_str("C02216F6-8C67-4B5B-9D00-D008E73E0064")

        hr = ole32.CoCreateInstance(
            ctypes.byref(clsid_enum),
            None,
            23,
            ctypes.byref(iid_enum),
            ctypes.byref(self._enum_ptr),
        )
        if hr != 0 or not self._enum_ptr.value:
            raise OSError(f"CoCreateInstance IMMDeviceEnumerator failed: {hr:#x}")

        vtbl = ctypes.cast(
            ctypes.cast(self._enum_ptr, ctypes.POINTER(ctypes.c_void_p))[0],
            ctypes.POINTER(ctypes.c_void_p),
        )
        get_default = ctypes.WINFUNCTYPE(
            ctypes.c_long, ctypes.c_void_p, ctypes.c_int, ctypes.c_int, ctypes.POINTER(ctypes.c_void_p)
        )(vtbl[4])
        hr2 = get_default(self._enum_ptr, 0, 0, ctypes.byref(self._dev_ptr))
        if hr2 != 0 or not self._dev_ptr.value:
            raise OSError(f"GetDefaultAudioEndpoint failed: {hr2:#x}")

        dvtbl = ctypes.cast(
            ctypes.cast(self._dev_ptr, ctypes.POINTER(ctypes.c_void_p))[0],
            ctypes.POINTER(ctypes.c_void_p),
        )
        activate = ctypes.WINFUNCTYPE(
            ctypes.c_long,
            ctypes.c_void_p,
            ctypes.POINTER(_GUID),
            wintypes.DWORD,
            ctypes.c_void_p,
            ctypes.POINTER(ctypes.c_void_p),
        )(dvtbl[3])
        hr3 = activate(self._dev_ptr, ctypes.byref(iid_meter), 23, None, ctypes.byref(self._meter_ptr))
        if hr3 != 0 or not self._meter_ptr.value:
            raise OSError(f"Activate IAudioMeterInformation failed: {hr3:#x}")

        mvtbl = ctypes.cast(
            ctypes.cast(self._meter_ptr, ctypes.POINTER(ctypes.c_void_p))[0],
            ctypes.POINTER(ctypes.c_void_p),
        )
        self._get_peak_fn = ctypes.WINFUNCTYPE(
            ctypes.c_long, ctypes.c_void_p, ctypes.POINTER(ctypes.c_float)
        )(mvtbl[3])

    def read_peak(self) -> float:
        if self._get_peak_fn is None or not self._meter_ptr.value:
            return 0.0
        peak = ctypes.c_float(0.0)
        hr = self._get_peak_fn(self._meter_ptr, ctypes.byref(peak))
        if hr != 0:
            raise OSError(f"GetPeakValue failed: {hr:#x}")
        return max(0.0, min(1.0, float(peak.value)))

    def close(self) -> None:
        for ptr in (self._meter_ptr, self._dev_ptr, self._enum_ptr):
            if ptr.value:
                try:
                    vtbl = ctypes.cast(
                        ctypes.cast(ptr, ctypes.POINTER(ctypes.c_void_p))[0],
                        ctypes.POINTER(ctypes.c_void_p),
                    )
                    ctypes.WINFUNCTYPE(wintypes.ULONG, ctypes.c_void_p)(vtbl[2])(ptr)
                except Exception:
                    pass
                ptr.value = None
        self._get_peak_fn = None
        if self._com_inited and self._ole32 is not None:
            try:
                self._ole32.CoUninitialize()
            except Exception:
                pass
            self._com_inited = False


class SystemAudioMonitor:
    """Zero-ML, 20 Hz Windows desktop audio energy monitor with graceful fallback."""

    def __init__(
        self,
        peak_reader: Optional[Callable[[], float]] = None,
        sample_interval_sec: float = 0.05,
    ) -> None:
        self._peak_reader = peak_reader
        self.sample_interval_sec = max(0.02, float(sample_interval_sec))
        self.available: bool = True
        self.last_peak: float = 0.0
        self._baseline: float = 0.0
        self._loud_ticks: int = 0
        self._music_ticks: int = 0
        self._quiet_ticks: int = 0
        self._latched_spike: bool = False
        self._lock = threading.Lock()
        self._stop = threading.Event()
        self._thread: Optional[threading.Thread] = None

    def sample_once(self, reader: Optional[Callable[[], float]] = None) -> float:
        fn = reader or self._peak_reader
        if fn is None:
            return 0.0
        try:
            peak = max(0.0, min(1.0, float(fn())))
        except Exception as exc:
            self.available = False
            logger.debug("SystemAudioMonitor sample unavailable: %s", exc)
            return 0.0

        with self._lock:
            self.last_peak = peak
            if self._baseline <= 0.0:
                self._baseline = peak
            if (peak - self._baseline) >= 0.45 and peak >= 0.55:
                self._latched_spike = True
            self._baseline = (0.94 * self._baseline) + (0.06 * peak)

            if peak >= 0.55:
                self._loud_ticks += 1
                self._quiet_ticks = 0
            elif 0.12 <= peak < 0.55:
                self._music_ticks += 1
                self._loud_ticks = max(0, self._loud_ticks - 1)
                self._quiet_ticks = 0
            elif peak < 0.015:
                self._quiet_ticks += 1
                self._loud_ticks = 0
                self._music_ticks = max(0, self._music_ticks - 1)
            else:
                self._loud_ticks = max(0, self._loud_ticks - 1)
                self._quiet_ticks = 0
        return peak

    def consume_cue(self) -> str:
        with self._lock:
            if not self.available:
                return "normal"
            if self._latched_spike:
                self._latched_spike = False
                return "spike"
            if self._loud_ticks >= 8:
                return "loud_action"
            if self._music_ticks >= 20:
                return "music"
            if self._quiet_ticks >= 25:
                return "quiet"
            return "normal"

    def _run(self) -> None:
        meter: Optional[_Win32CoreAudioMeter] = None
        reader = self._peak_reader
        if reader is None:
            try:
                meter = _Win32CoreAudioMeter()
                reader = meter.read_peak
            except Exception as exc:
                self.available = False
                logger.debug("WASAPI Core Audio unavailable: %s", exc)
                return
        try:
            while not self._stop.wait(self.sample_interval_sec):
                self.sample_once(reader=reader)
                if not self.available:
                    break
        finally:
            if meter is not None:
                meter.close()

    def start(self) -> None:
        if self._thread is not None and self._thread.is_alive():
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._run, daemon=True, name="SystemAudioMonitor")
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        if self._thread is not None and self._thread.is_alive():
            self._thread.join(timeout=1.0)
        self._thread = None
