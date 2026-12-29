# StreamSim-AI — Engineering & Agent Rules

## 1. Shift-Left TDD Protocol (MANDATORY)
Every function, class method, feature handler, and API endpoint follows **Red -> Green -> Refactor**:
1. Write unit/integration tests in `tests/test_<module>.py` FIRST.
2. Run `.venv\Scripts\pytest.exe -q` and confirm **Red**.
3. Write minimal, clean production code until `.venv\Scripts\pytest.exe -q` is **100% Green** (0 failures, 0 errors).
4. Refactor safely while keeping `pytest -q` green.
5. Unit tests MUST run offline, deterministically, and fast (< 3s total) — mock OmniRoute API, `edge-tts`, `sounddevice`, `mss`, and `pygame.mixer`.

## 2. Hard Performance & Optimization Bans
- **ZERO `torch`, `sentence-transformers`, or local embedding weights.** Memory retrieval uses pure-Python BM25/tag scoring or cached NumPy float32 cosine similarity (< 1ms).
- **ZERO `backdrop-filter` in `overlay/web/overlay.css`.** Transparent Win32 WebView2 windows with `backdrop-filter` trigger expensive DWM recomposition and drop game FPS. Use semi-transparent `rgba()` fills + subtle `box-shadow`.
- **ZERO `pygame.init()`.** Call ONLY `pygame.mixer.init()`.
- **Strict DOM Recycling:** Cap `#chat-feed` to **40 DOM nodes** (prune oldest immediately). Animate ONLY `transform` and `opacity`. Zero idle `requestAnimationFrame` loops.
- **Zero-Leak Screen Capture:** Reuse a single `mss.mss()` context inside `ScreenCapturer`. Run 64x36 grayscale NumPy frame-diff before JPEG encoding (`1024x576`, `quality=55`).
- **Non-Blocking Event Loop:** Offload synchronous/CPU work (`mss`, `Pillow`, `numpy`, `faster-whisper`, disk I/O) via `asyncio.to_thread()`.
- **Audio Feedback Policy:** NEVER auto-mute or gate the microphone during TTS playback.

## 3. Clean Consumer UI & Debug Gating
- `debug_mode: false` is the default in `config.json`.
- `/api/metrics` and `/api/test/*` MUST return `403 Forbidden` when `debug_mode == false`.
- `psutil` MUST NOT be polled when `debug_mode == false`.
- `scripts/build_exe.ps1` MUST exclude `tests/`, `scripts/bench_perf.py`, and `test_*.py`.

## 4. Mandatory Threading Model
1. **Main Thread:** `pywebview.start()` (Edge WebView2) + `SetProcessDpiAwarenessContext(-4)` (`PER_MONITOR_AWARE_V2`).
2. **Backend Daemon Thread:** `asyncio` event loop running `uvicorn` (`127.0.0.1:8765`), `StreamEngine`, `HypePacer`, `MediaQueue`.
3. **Audio Capture Thread:** `sounddevice.InputStream` pushing `float32` frames into a thread-safe queue.
4. **Hotkeys & Tray:** `pynput.keyboard.Listener` (daemon) + `pystray.Icon.run_detached()`.

## 5. How to Add a New Chatter Feature
1. Create `core/features/<name>.py` subclassing `BaseFeature` (`core/features/base.py`):
   - Set `event_type: str`
   - Implement `prompt_instruction() -> str` (static, assembled at startup)
   - Implement `get_context_state(state) -> dict` (compact live flags)
   - Implement `async def handle(event: dict, state, bus) -> None` (Pydantic validation, state update, `bus.publish(...)`)
   - Optionally override `async def on_tick(state, bus) -> None`
2. Register it in `FeatureRegistry` (`core/features/registry.py`) or via `registry.register(MyFeature())`.
3. Add a frontend widget in `overlay/web/widgets/<name>.js` calling `OverlayWidgets.register("<ws_event_type>", handler)`.
4. Write unit tests in `tests/test_features.py` BEFORE implementing.
