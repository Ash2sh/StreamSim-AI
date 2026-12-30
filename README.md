# StreamSim-AI

An ultra-lightweight Windows 10/11 desktop livestream simulator that reacts in real time to your screen and microphone through a transparent, click-through Edge WebView2 overlay—powered by any local or cloud OpenAI-compatible Vision/Chat API, plus a built-in offline **Demo Mode**.

---

## Overview & Key Features

- **Real-Time Screen Vision, Desktop Audio & Voice/STT Simulation:**
  - Captures your selected monitor via a single reused `mss` context with fast 64×36 zonal color-aware frame diffing and pure-NumPy screen activity classification (`static`, `typing`, `scrolling`, `scene_change`, `active`), skipping LLM calls on static frames while triggering a periodic conversational heartbeat (`heartbeat_interval_sec`) and detecting active-window switches immediately.
  - Reads the active foreground window (title & process name via Win32 `ctypes`, stripping private-browsing tags), tracks multi-axis mood (`energy`, `warmth`, `chaos`), session uptime/time-of-day/rolling timeline, and classifies adaptive voice delivery (`whisper`, `normal`, `loud`, `shouting`) with Whisper ASR phonetic tolerance, RU/EN hallucination filtering, loop-hardened decoding, and content-aware TTS self-echo suppression.
  - Supports **fast local voice triggers** (RU/EN mic-check confirmation waves and reading-pause/resume commands), **1.0s pre-roll audio buffering**, **speech queue coalescing & bounded parallel LLM execution** (up to 2 concurrent requests with speaker reservation & atomic state locking), **smart turn-taking** (`ai/turn_detector.py` with pure-NumPy Whisper `[1, 80, 800]` log-mel features for `pipecat-ai/smart-turn-v3` ONNX CPU — installable with live status badge in Settings — plus EN/RU heuristic fallback), **resume-speech reply cancellation**, cooldown-gated **chatpops** (`👀`, `PauseChamp`, `?`), and optional lightweight **Windows WASAPI desktop audio awareness** (`system_audio_enabled`).
  - Built-in **Privacy Guard** (`capture/privacy_guard.py`) with a configurable denylist (password managers, banking sites, incognito/private windows, DRM apps) that pauses screen capture while sensitive windows are focused (voice-only continues safely), plus a **Windows Startup Port/Orphan Guard** (`core/port_guard.py`) that recovers stale StreamSim-AI processes cleanly.
  - Listens continuously via `sounddevice` using a pure-NumPy 70 Hz high-pass adaptive RMS Voice Activity Detector (VAD)—with **zero microphone auto-muting** during TTS playback.
  - Includes an offline **Demo Mode** (`--demo`) for testing chat pacing, donations, challenges, and progression without an API key.
- **Self-Guided Dynamic Visual Focus (`next_focus`):**
  - The AI model can emit `next_focus` to steer what UI element, dialog, HUD counter, or character action to inspect on the next tick.
  - Triggers at most **one forced frame refresh** (`force=True`) per unchanged static-screen streak when a new `next_focus` appears, while `VISUAL REACTION PRIORITY` keeps chat messages grounded in concrete visible details rather than generic filler.
- **Living Viewer Cast, Relationship Depth, Memory & Channel Progression:**
  - Procedurally generates a fresh cast of regulars and a moderator from `data/usernames.csv` on new installs or resets, with persistent community tiers (`newcomer` → `familiar` → `regular` / `mod`), **relationship bond depth** (`stranger` → `acquaintance` → `regular` → `companion`) with a **Sincerity Gate** (`core/sincerity.py`) for serious/personal topics, balanced `Natural + Pooled` turn rotation, and per-viewer `personal_notes`.
  - Cooldown-aware, keyword-triggered, sticky long-term memory (`stream_memory.json`) with quote-stripping, spaced-back archive summarization (`core/memory_summarizer.py`), and a Dashboard **Saved Memories** manager (`/api/memories`).
  - Channel progression (`progression.json`) with XP, levels, ranks (**New Streamer**, **Affiliate**, **Partner**, **Star Creator**), 8 unlockable achievements, per-session goals, and an end-of-stream session recap.
- **Transparent Win32 Click-Through Overlay & OBS Support:**
  - Full-monitor frameless Edge WebView2 overlay using Win32 `LWA_COLORKEY` + `WS_EX_NOACTIVATE` in live click-through mode, `LWA_ALPHA` in interactive Edit Mode, `WDA_EXCLUDEFROMCAPTURE` (with capture-mask fallback) to prevent LLM self-feedback, and a periodic Z-order/transparency watchdog for fullscreen apps.
  - Draggable and resizable widgets (**Chat**, **Stats/Hype Bar**, **Donations**, **Challenges**, and standalone **AI-Driven Twitch Polls**) with **60+ animated 7TV `.webp` emotes** (mood-based rotation + **7TV zero-width emote stacking**), **automatic Twitch-style `@user` reply headers**, subtle **7TV-style name paints**, `/me` action styling, SVG badges (`mod`, `vip`, `sub`, `prime`, `founder`), 3-tier donation alerts, and a strict 40-node DOM cap (`overlay/web/widgets/chat.js`).
  - Works directly as an **OBS Browser Source** at `http://127.0.0.1:8765/overlay`.
- **4-Tab Consumer Dashboard (`/dashboard`):**
  - **Live:** Stream start/stop, mic mute, Demo Mode toggle, overlay edit/reset controls, active challenge controls, session goals, live activity feed, and end-of-stream recap.
  - **Progression & Achievements:** Rank perks, level XP progress bar, lifetime stats, and achievement grid.
  - **Settings:** Streamer persona & safe resets, **Family-Friendly Mode** (top-priority prompt override + built-in RU/EN profanity/NSFW filter), **Webcam Toggle** (`has_camera`), **Manual STT Model Management** (installed status, explicit Download/Install progress bar, pre-stream live mic test, and in-memory loading banner), **System Audio Awareness** (`system_audio_enabled`), AI provider presets (with `/no_think` & `<think>` handling for local reasoning models and 429 retry backoff) & connection tester, STT/VAD tuning & live mic meter, TTS/SFX controls (with bracket/URL/markdown/Zalgo TTS sanitization), capture/language/context settings, and editable global hotkeys.
  - **Advanced:** Editable system prompt sections (with one-click defaults while protecting the JSON output contract) and a gated Developer Debug Mode toggle.
- **Local & Cloud OpenAI-Compatible AI Support:**
  - Built-in presets for **OpenAI**, **OpenRouter**, **Google Gemini (OpenAI API)**, **Groq**, **Ollama (Local)**, **LM Studio (Local)**, and any custom OpenAI-compatible endpoint (including **Gemma 4** and empty-key `localhost` / `127.0.0.1` servers).

---

## Quick Start

### Prerequisites
- **OS:** Windows 10 or Windows 11 (64-bit)
- **Python:** 3.12 (for running from source or building the executable)
- **Runtime:** Microsoft Edge WebView2 Runtime (pre-installed on Windows 11 and most Windows 10 systems)

### Running from Source

1. Create a Python 3.12 virtual environment and install dependencies:
   ```powershell
   uv venv .venv --python 3.12
   uv pip install --python .venv\Scripts\python.exe -r requirements.txt -r requirements-dev.txt
   ```
   *(Or with standard `pip`: `python -m venv .venv` and `.venv\Scripts\pip install -r requirements.txt -r requirements-dev.txt`.)*

2. Download and validate overlay assets (7TV `.webp` emotes, donation clips, SFX, and SVG badges):
   ```powershell
   .venv\Scripts\python.exe scripts/fetch_assets.py
   ```

3. Launch StreamSim-AI:
   ```powershell
   # Offline Demo Mode (no API key required)
   .venv\Scripts\python.exe main.py --demo

   # Live Mode (configure AI provider in the Dashboard at http://127.0.0.1:8765/dashboard)
   .venv\Scripts\python.exe main.py
   ```

#### CLI Flags (`main.py` / `StreamSim-AI.exe`)
- `--demo` — Start in offline Demo Mode without calling an external LLM API.
- `--no-overlay` — Run the FastAPI backend, tray icon, and `/dashboard` without spawning the pywebview overlay window (useful with OBS Browser Source).
- `--port <PORT>` — Override the local HTTP/WebSocket server port (default `8765`).
- `--debug` — Enable developer debug mode and telemetry endpoints for the session.
- `--check` — Verify bundled overlay/data resources and exit `0`.

### Building the Windows Release EXE (`--onedir`)

Build a standalone Windows directory distribution via PyInstaller:
```powershell
powershell -ExecutionPolicy Bypass -File scripts/build_exe.ps1
```
The build script bundles `overlay\web` and `data\usernames.csv`, excludes `tests/`, `scripts/bench_perf.py`, and `test_*.py`, and outputs `dist\StreamSim-AI\StreamSim-AI.exe`.

Verify and launch the built executable:
```powershell
dist\StreamSim-AI\StreamSim-AI.exe --check
dist\StreamSim-AI\StreamSim-AI.exe --demo
```

---

## Configuration Highlights

All settings can be edited live from the **Settings** tab in `/dashboard` (`http://127.0.0.1:8765/dashboard`) and are saved to `config.json`.

### Local vs. Cloud AI
- `api_base_url` — OpenAI-compatible base URL (e.g. `https://api.openai.com/v1`, `http://127.0.0.1:11434/v1` for Ollama, `http://127.0.0.1:1234/v1` for LM Studio). Loopback/local URLs work with an empty `api_key`.
- `model` — Vision/Chat model ID (e.g. `gpt-4o-mini`, `gemini-2.0-flash`, `llava`, `gemma-4`, or your local model name).
- `vision_detail` — Image detail level sent to the API: `high` (default, sharpest UI/text), `auto`, or `low`.
- `llm_timeout_sec` & `api_cooldown_sec` — Request timeout (`5–120s`, default `25.0`) and minimum interval between live ticks (`4–30s`, default `4.5`).

### Voice STT & Donation TTS
- **STT Modes (`stt_mode`):**
  - `auto` *(default)*: Tries `stt_base_url` API if configured → local `faster-whisper` (`int8` CPU) → raw WAV fallback to a multimodal LLM.
  - `local`: Offline CPU transcription via `faster-whisper` (`local_whisper_model`: `tiny.en`, `base.en`, `small.en`, `tiny`, `base`, `small`, `medium`, `large-v3-turbo`; `stt_language` supports `en`, `auto`, `ru`, `es`, `de`, `fr`, `pt`, `ja`, `ko`, etc.).
  - `direct_llm`: Sends normalized WAV audio directly to multimodal chat models.
  - `api`: Uses an OpenAI-compatible `/audio/transcriptions` endpoint (`stt_base_url`, `stt_api_key`, `stt_model`).
  - `disabled`: Screen-only reactions.
- **TTS & SFX:** Donation voiceovers use `edge-tts` with automatic script detection (Cyrillic text routes to `en-US-BrianMultilingualNeural` / `en-US-AvaMultilingualNeural` / `en-US-EmmaMultilingualNeural`; Latin text uses the 6-voice `en-US` / `en-GB` pool, configurable rate/pitch) and play sequentially with tier SFX exclusively via `pygame.mixer.init()`.

### Capture & VAD Tuning
- `capture_resolution` — `960x540`, `1024x576`, `1280x720` *(default)*, or `1600x900`.
- `capture_jpeg_quality` — JPEG compression quality (`40–95`, default `72`).
- `exclude_overlay_from_capture` — Uses Win32 `WDA_EXCLUDEFROMCAPTURE` (with widget bounding-box mask fallback) to prevent the LLM from reading its own chat overlay.
- `frame_diff_threshold` — Zonal 64×36 frame-diff sensitivity (default `0.018`).
- `vad_threshold`, `vad_adaptive`, `vad_silence_sec` — Pure-NumPy 70 Hz high-pass VAD with adaptive room noise-floor tracking. The microphone is **never** auto-muted or gated during TTS playback (use headphones or separate audio routing to avoid speaker bleed).

### Global Hotkeys (Layout-Independent VK-Code Matching)
Default bindings work across keyboard layouts and can be customized in Settings:
- `Ctrl+Alt+M` — Mute / Unmute Microphone (`mic_mute`)
- `Ctrl+Alt+E` — Toggle Overlay Edit / Click-Through Mode (`edit_mode`)
- `Ctrl+Alt+9` — Mark Active Challenge Won (`challenge_win`)
- `Ctrl+Alt+0` — Mark Active Challenge Failed (`challenge_fail`)
- `Ctrl+Alt+H` — Panic Hide / Show Overlay (`panic_hide`)

### Debug Mode & Security Gating
- `debug_mode` defaults to `false` in `config.json`.
- When `debug_mode` is `false`, `/api/metrics`, `/api/test/*`, and `/api/debug/*` return **`403 Forbidden`**, and `psutil` process metrics are not polled.

### Runtime Data Persistence
Writable runtime files (`config.json`, `viewers.json`, `stream_memory.json`, `progression.json`, and `streamsim.log` in frozen mode) are stored in:
1. `STREAMSIM_DATA_DIR` environment variable, if set.
2. `%APPDATA%\StreamSim-AI\` when running the frozen Windows executable.
3. The repository root when running from source.

---

## Architecture & Tech Stack

### Module Breakdown
- `main.py` — Entry point, CLI parsing, DPI awareness (`PER_MONITOR_AWARE_V2`), system tray (`pystray`), global VK hotkey dispatcher (`pynput`), backend daemon thread (`uvicorn`), and `pywebview` main loop.
- `config.py` — Pydantic v2 `AppConfig`, resource/data path resolution, and atomic JSON persistence.
- `core/` — `StreamEngine` orchestration (`engine.py`), `StreamState` (`state.py`), `EventBus` (`event_bus.py`), `HypePacer` (`pacing.py`), `CastManager` (`cast.py`), `StreamMemory` (`memory.py`), `SpacedSummarizer` (`memory_summarizer.py`), `SincerityGate` (`sincerity.py`), `PortGuard` (`port_guard.py`), `ProgressionManager` (`progression.py`), `UsernamePool` (`usernames.py`), `DemoSimulator` (`demo_mode.py`), FastAPI/WebSocket server (`ws_server.py`), and extensible chatter plugins in `core/features/` (`base.py`, `registry.py`, `donations.py`, `challenges.py`, `polls.py`, `echo_burst.py`).
- `ai/` — OpenAI-compatible `LLMClient` with `is_local_api_url` (`client.py`), static/cache-friendly prompt assembly & token-optimized user snapshots (`prompts.py`), Pydantic response schemas (`schemas.py`), `TurnDetector` (`turn_detector.py`), and multi-mode `SpeechToText` (`stt.py`).
- `capture/` — Single-context `mss` `ScreenCapturer` with 64×36 zonal color-aware diffing (`screen.py`), `PrivacyGuard` (`privacy_guard.py`), `window_info.py`, `system_audio.py`, and ring-buffered NumPy high-pass `AudioCapturer` (`audio.py`).
- `media/` — Sequential `MediaQueue` (`sound.py`) using `pygame.mixer.init()` and async `edge-tts` synthesis (`tts.py`).
- `overlay/` — Win32 `OverlayController` (`window.py`) and web UI assets in `overlay/web/` (`overlay.html`, `overlay.css`, `overlay.js`, `dashboard.html`, `widgets/chat.js`, `widgets/donations.js`, `widgets/challenges.js`).
- `scripts/` — Asset downloader (`fetch_assets.py`), performance/compliance benchmark (`bench_perf.py`), and PyInstaller release builder (`build_exe.ps1`).

### Tech Stack
- **Backend & Real-Time Bus:** Python 3.12, FastAPI, Uvicorn, WebSockets, Pydantic v2, httpx
- **Desktop Overlay:** `pywebview` (Edge WebView2), Win32 `ctypes` (`LWA_COLORKEY` / `LWA_ALPHA` / `WDA_EXCLUDEFROMCAPTURE`), `pynput`, `pystray`
- **Capture & Audio:** `mss`, NumPy, Pillow, `sounddevice`, `faster-whisper`, `edge-tts`, `pygame.mixer`

---

## Testing & Benchmarks

Run the offline unit/integration test suite (mocked LLM, TTS, audio, screen, and mixer):
```powershell
.venv\Scripts\pytest.exe -q
```

Run the capture/memory performance benchmark and static compliance checks:
```powershell
.venv\Scripts\python.exe scripts/bench_perf.py
```

---

## License

This project will be licensed under the **GNU General Public License v3.0 (GPL-3.0)**. The `LICENSE` file will be added manually by the repository owner.

---

## Datasets Used

- [10,000 Username Ideas by Category and Style](https://www.kaggle.com/datasets/israrlinkbuilder/10000-username-ideas-by-category-and-style)
- [Twitch Top Categories and Streams](https://www.kaggle.com/datasets/canerkonuk/twitch-top-categories-and-streams)
