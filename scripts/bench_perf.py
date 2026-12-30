"""Performance budget benchmark and static compliance checks for StreamSim-AI."""

from __future__ import annotations

import sys
import time
import tracemalloc
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from capture.screen import ScreenCapturer
from core.memory import StreamMemory


def bench_capture_and_diff() -> tuple[float, float]:
    cap = ScreenCapturer(diff_threshold=0.018)
    # Warm up single mss context and both force=True / force=False paths
    cap.capture_if_changed(monitor_index=1, force=True)
    cap.capture_if_changed(monitor_index=1, force=False)

    latencies_ms: list[float] = []
    for _ in range(25):
        t0 = time.perf_counter()
        cap.capture_if_changed(monitor_index=1, force=False)
        latencies_ms.append((time.perf_counter() - t0) * 1000.0)

    tracemalloc.start()
    snap_before = tracemalloc.take_snapshot()
    for _ in range(15):
        cap.capture_if_changed(monitor_index=1, force=False)
    snap_after = tracemalloc.take_snapshot()
    tracemalloc.stop()
    cap.close()

    diff_stats = snap_after.compare_to(snap_before, "lineno")
    growth_kb = sum(s.size_diff for s in diff_stats) / 1024.0
    avg_ms = sum(latencies_ms) / len(latencies_ms)
    return avg_ms, growth_kb


def bench_memory_retrieval() -> float:
    import tempfile

    with tempfile.TemporaryDirectory() as td:
        mem = StreamMemory(path=Path(td) / "mem.json")
        for i in range(150):
            mem.add_memory(
                summary=f"Stream moment {i} playing Elden Ring boss fight",
                tags=["elden", "boss", f"tag{i % 10}"],
                importance=(i % 5) + 1,
                embedding=[float((i + j) % 7) for j in range(64)],
            )

        t0 = time.perf_counter()
        for _ in range(50):
            mem.retrieve("elden ring boss", top_k=3)
        bm25_ms = ((time.perf_counter() - t0) * 1000.0) / 50.0
    return bm25_ms


def run_static_checks() -> list[str]:
    failures: list[str] = []
    req = (ROOT / "requirements.txt").read_text(encoding="utf-8").lower()
    for banned in ("torch", "sentence-transformers", "webrtcvad\n"):
        if banned in req:
            failures.append(f"Banned dependency '{banned.strip()}' found in requirements.txt")

    css_path = ROOT / "overlay" / "web" / "overlay.css"
    if css_path.exists():
        css = css_path.read_text(encoding="utf-8").lower()
        if "backdrop-filter" in css:
            failures.append("Banned 'backdrop-filter' found in overlay/web/overlay.css")

    for py_file in ROOT.rglob("*.py"):
        if ".venv" in py_file.parts or "tests" in py_file.parts or py_file.name == "bench_perf.py":
            continue
        text = py_file.read_text(encoding="utf-8", errors="ignore")
        if "pygame.init(" in text:
            failures.append(f"Banned 'pygame.init(' found in {py_file}")

    return failures


def main() -> int:
    avg_cap_ms, growth_kb = bench_capture_and_diff()
    mem_ms = bench_memory_retrieval()
    static_failures = run_static_checks()

    print(f"Capture + 64x36 diff avg: {avg_cap_ms:.2f} ms (budget < 20.0 ms)")
    print(f"Capture loop heap delta:  {growth_kb:.2f} KB")
    print(f"Memory retrieval (150):   {mem_ms:.3f} ms (budget < 1.0 ms)")

    ok = True
    if avg_cap_ms >= 20.0:
        print("FAIL: Capture + diff exceeded 20ms budget")
        ok = False
    if mem_ms >= 1.0:
        print("FAIL: Memory retrieval exceeded 1ms budget")
        ok = False
    if static_failures:
        for f in static_failures:
            print("FAIL:", f)
        ok = False

    print("BENCHMARK STATUS:", "PASS" if ok else "FAIL")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
