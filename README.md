<!-- TODO: Replace with Hero Demo GIF/Video
     Option A (GIF / WebP / PNG):
     <p align="center">
       <img src="docs/media/hero-demo.gif" alt="StreamSim-AI overlay reacting live to gameplay and voice" width="840" />
     </p>
     Option B (MP4 video):
     Drag and drop your edited .mp4 clip directly into GitHub's web editor to auto-embed a native video player. -->

> **Hero Demo Placeholder** — *Replace this block with your main hero GIF or short video showing StreamSim-AI reacting live over a game or desktop.*

# StreamSim-AI

A real-time AI livestream simulator for Windows that watches your screen, listens to your microphone, and brings a full stream to life through a transparent, click-through overlay — complete with live chat, voiced donations, polls, challenges, and channel progression. Free and open source, it works with local or cloud AI and includes an offline Demo Mode so you can try it right away with no API key.

[![Latest Release](https://img.shields.io/github/v/release/Ash2sh/StreamSim-AI?style=flat-square&label=release)](https://github.com/Ash2sh/StreamSim-AI/releases/latest)
[![Windows 10/11](https://img.shields.io/badge/platform-Windows%2010%20%2F%2011-0078D4?style=flat-square)](https://github.com/Ash2sh/StreamSim-AI/releases/latest)
[![License: GPL-3.0](https://img.shields.io/badge/license-GPL--3.0-blue?style=flat-square)](LICENSE)

---

## Your chat

StreamSim-AI gives you a chat room that actually pays attention. When you pull off a clutch play, die to a boss, open a new app, or think out loud into your mic, viewers react to what just happened — not with generic filler, but with jokes, questions, banter, and quick reactions to the moment on screen.

Over time, your chat stops feeling like random strangers. Every new channel starts with a fresh cast of regulars and a channel mod, and new viewers who hang around gradually grow from newcomers into familiars, regulars, and longtime companions. They remember inside jokes and moments from past streams, reply directly to each other in chat, and know when to drop the memes and be genuine if a conversation turns serious.

When things heat up, chat keeps the energy moving on its own. Viewers spin up live Twitch-style polls, dare you with timed challenges you can mark won or failed on the fly, and send voiced donations — in English, Russian, and other languages — complete with alert chimes and over 60 animated 7TV emotes (including stacked emotes, badges, and name paints).

<!-- TODO: Replace with Overlay Preview GIF/Screenshot
     Example:
     <p align="center">
       <img src="docs/media/overlay-preview.gif" alt="StreamSim-AI transparent chat, polls, challenges, and donation alerts on screen" width="820" />
     </p> -->

> **Overlay Preview Placeholder** — *Replace this block with a screenshot or short GIF of the live chat feed, animated 7TV emotes, polls, challenges, and donation alert over your game.*

---

## Your studio

Everything lives in a calm, three-tab Studio Dashboard in your browser:

- **Live** — Pick what you're playing or talking about, set the mood, hit **Go Live**, watch your live viewer count, hype meter, and mic level, track session goals, and wrap up with an end-of-stream recap.
- **Progression** — Earn XP just by going live, triggering Hype Trains, winning chat challenges, and growing regulars. Climb from **New Streamer** to **Affiliate**, **Partner**, and **Star Creator**, and unlock 8 channel achievements along the way.
- **Settings** — Tune your channel persona, AI provider, microphone, voices, privacy guard, and global shortcuts without ever editing a config file by hand.

Your overlay floats cleanly over your monitor and stays click-through while you play, so it never steals a click or tabs you out of a game. Press `Ctrl+Alt+E` (or click **Edit Overlay**) to drag and resize your Chat, Stats, Donations, Challenges, and Polls widgets anywhere you like, then lock them back into place.

Streaming or recording with OBS? Add `http://127.0.0.1:8765/overlay` directly as an **OBS Browser Source** — no window capture needed. And if you just want to see how it feels before connecting an AI provider, flip on **Offline Demo Mode** right from the Live tab (or launch with `--demo`) to test chat pacing, donations, challenges, and progression in seconds with no API key.

<!-- TODO: Replace with Studio Dashboard Screenshot/GIF
     Example:
     <p align="center">
       <img src="docs/media/studio-dashboard.png" alt="StreamSim-AI 3-tab Studio Dashboard showing Live, Progression, and Settings" width="820" />
     </p> -->

> **Studio Dashboard Placeholder** — *Replace this block with a screenshot or short GIF of the Studio Dashboard (`Live`, `Progression`, and `Settings` tabs).*

---

## Built to stay out of the way

A stream companion should never cost you frame rate or make you nervous about what's on your screen.

StreamSim-AI is intentionally light. There are no heavy PyTorch runtimes eating your graphics card, no frosted-glass blur effects slowing down Windows, and chat automatically keeps only the latest messages in view so it stays smooth over multi-hour sessions. When nothing on your screen is changing, it stays quiet instead of wasting power or API calls.

Privacy is built in from the start. **Privacy Guard** watches for sensitive windows — password managers like 1Password, Bitwarden, and KeePass, banking tabs, private/incognito browsers, and DRM apps — and automatically pauses screen capture the moment one comes into focus (while voice chat keeps working safely). You can add your own keywords anytime in Settings, and the overlay hides itself from screen capture so your AI never loops on its own chat.

Run it however you prefer: completely locally with **Ollama** or **LM Studio** (plus offline Whisper speech recognition), or connected to **OpenAI**, **OpenRouter**, **Google Gemini**, **Groq**, or any OpenAI-compatible provider. There is no account to create, no telemetry, and nothing to pay for.

---

## Getting started

### Windows release (recommended)

1. Download the latest `StreamSim-AI` release for Windows 10/11 (64-bit) from [GitHub Releases](https://github.com/Ash2sh/StreamSim-AI/releases/latest) and extract the folder anywhere on your PC.
2. Run `StreamSim-AI.exe`. Right-click the tray icon near your clock and choose **Open Dashboard** (or visit `http://127.0.0.1:8765/dashboard` in your browser).
3. Want to try it immediately without an API key? Open **More ▾** on the **Live** tab, turn on **Offline Demo Mode**, and click **Go Live** — or launch `StreamSim-AI.exe --demo`.
4. Ready for real AI reactions? Open **Settings → Voice & AI**, pick a preset (like OpenAI, Google Gemini, OpenRouter, Groq, Ollama, or LM Studio), test your connection, and hit **Go Live**.

*(Tip: Use headphones or separate audio routing when donation voices are enabled so your microphone doesn't pick up speaker playback — StreamSim-AI never auto-mutes your mic.)*

### Run from source

Requires **Windows 10/11 (64-bit)**, **Python 3.12**, and the **Microsoft Edge WebView2 Runtime** (pre-installed on Windows 11 and most Windows 10 PCs).

```powershell
# 1. Create a Python 3.12 virtual environment and install dependencies
uv venv .venv --python 3.12
uv pip install --python .venv\Scripts\python.exe -r requirements.txt -r requirements-dev.txt
# (Or with standard pip: python -m venv .venv; .venv\Scripts\pip install -r requirements.txt -r requirements-dev.txt)

# 2. Download overlay assets (7TV emotes, donation clips, SFX, SVG badges)
.venv\Scripts\python.exe scripts/fetch_assets.py

# 3. Launch in Offline Demo Mode (no API key required)
.venv\Scripts\python.exe main.py --demo

# Or launch in Live Mode (configure AI in http://127.0.0.1:8765/dashboard)
.venv\Scripts\python.exe main.py
```

---

## Technical details & for developers

Everything below is for power users, streamers who want to fine-tune settings, and contributors working on the codebase.

<details>
<summary><strong>Supported AI, Voice (STT) &amp; Donation TTS Options</strong></summary>

All settings can be edited live in `/dashboard` (**Settings**) and are saved atomically to `config.json`.

**AI Providers (`api_base_url`, `model`, `vision_detail`):**
- Built-in presets for **OpenAI**, **OpenRouter**, **Google Gemini (OpenAI API)**, **Groq**, **Ollama (Local)**, **LM Studio (Local)**, and any custom OpenAI-compatible endpoint (including Gemma 4 and keyless `localhost` / `127.0.0.1` servers).
- `vision_detail`: `high` *(default, sharpest UI/text)*, `auto`, or `low`.
- `llm_timeout_sec` (`5–120s`, default `25.0`), `api_cooldown_sec` (`4–30s`, default `4.5`), `heartbeat_interval_sec` (`10–120s`, default `28.0`), `llm_temperature` (default `0.85`), and `llm_max_tokens` (`200–4096`, default `900`).
- Editable system prompt sections (`prompt_overrides`) under **Settings → Advanced** with protected JSON output.

**Speech-to-Text (`stt_mode`):**
- `auto` *(default)*: Uses `stt_base_url` API if configured → local `faster-whisper` (`int8` CPU) → raw WAV fallback to a multimodal LLM.
- `local`: Offline CPU transcription via `faster-whisper` (`local_whisper_model`: `tiny.en`, `base.en`, `small.en`, `tiny`, `base`, `small`, `medium`, `large-v3-turbo`; downloadable in Settings; `stt_language` supports `auto`, `en`, `ru`, `es`, `de`, `fr`, `pt`, `ja`, `ko`, etc.).
- `direct_llm`: Sends gain-normalized WAV audio directly to multimodal chat models.
- `api`: Uses an OpenAI-compatible `/audio/transcriptions` endpoint (`stt_base_url`, `stt_api_key`, `stt_model`).
- `disabled`: Screen-only reactions.
- Pure-NumPy 70 Hz high-pass adaptive RMS VAD (`vad_threshold`, `vad_adaptive`, `vad_silence_sec`) with 1.0s pre-roll buffering, RU/EN hallucination filtering, content-aware TTS self-echo suppression, fast local voice triggers, optional **Smart Turn v3** ONNX CPU pause detection (`~8 MB`, installable from Settings), and optional Windows WASAPI desktop audio awareness (`system_audio_enabled`).

**Donation TTS & SFX:**
- Async `edge-tts` synthesis with automatic script detection: Cyrillic text routes to `en-US-BrianMultilingualNeural`, `en-US-AvaMultilingualNeural`, and `en-US-EmmaMultilingualNeural`; Latin text uses the 6-voice `en-US` / `en-GB` pool (`Guy`, `Andrew`, `Ryan`, `Aria`, `Jenny`, `Sonia`) with configurable `tts_rate` and `tts_pitch`.
- Sequential playback with 3-tier donation SFX exclusively via `pygame.mixer.init()`. The microphone is never auto-muted during TTS playback.

**Capture Tuning:**
- `capture_resolution`: `960x540`, `1024x576`, `1280x720` *(default)*, or `1600x900`; `capture_jpeg_quality` (`40–95`, default `72`); `frame_diff_threshold` (default `0.018`).
- `exclude_overlay_from_capture` *(default `true`)* uses Win32 `WDA_EXCLUDEFROMCAPTURE` with a widget bounding-box mask fallback.

</details>

<details>
<summary><strong>Global Hotkeys</strong></summary>

Layout-independent Windows VK-code matching works across keyboard layouts and full-screen games. Customize any binding in **Settings → Shortcuts**:

| Default Shortcut | Action | Config Key |
| --- | --- | --- |
| `Ctrl+Alt+M` | Mute / Unmute Microphone | `mic_mute` |
| `Ctrl+Alt+E` | Toggle Overlay Edit / Click-Through Mode | `edit_mode` |
| `Ctrl+Alt+9` | Mark Active Challenge Won | `challenge_win` |
| `Ctrl+Alt+0` | Mark Active Challenge Failed | `challenge_fail` |
| `Ctrl+Alt+H` | Panic Hide / Show Overlay | `panic_hide` |

</details>

<details>
<summary><strong>CLI Flags</strong></summary>

Supported by both `main.py` and `StreamSim-AI.exe`:

| Flag | Description |
| --- | --- |
| `--demo` | Start in offline Demo Mode without calling an external LLM API. |
| `--no-overlay` | Run the FastAPI backend, system tray, and `/dashboard` without spawning the desktop overlay window (ideal for OBS-only setups). |
| `--port <PORT>` | Override the local HTTP/WebSocket server port (default `8765`). |
| `--debug` | Enable developer debug mode and telemetry endpoints for the session. |
| `--check` | Verify bundled overlay/data resources and exit `0`. |

</details>

<details>
<summary><strong>Data Persistence &amp; Debug Gating</strong></summary>

Writable runtime files (`config.json`, `viewers.json`, `stream_memory.json`, `progression.json`, and `streamsim.log` in frozen mode) are stored in:

1. `STREAMSIM_DATA_DIR` environment variable, if set.
2. `%APPDATA%\StreamSim-AI\` when running the packaged Windows executable.
3. The repository root when running from source.

**Debug Gating:** `debug_mode` defaults to `false` in `config.json`. When `false`, `/api/metrics`, `/api/test/*`, and `/api/debug/*` return `403 Forbidden`, and `psutil` process metrics are not polled.

</details>

<details>
<summary><strong>Architecture &amp; Tech Stack</strong></summary>

**Tech Stack:**
- **Backend & Real-Time Bus:** Python 3.12, FastAPI, Uvicorn, WebSockets, Pydantic v2, httpx
- **Desktop Overlay:** `pywebview` (Edge WebView2), Win32 `ctypes` (`LWA_COLORKEY`, `LWA_ALPHA`, `WS_EX_NOACTIVATE`, `WDA_EXCLUDEFROMCAPTURE`, `PER_MONITOR_AWARE_V2`), `pynput`, `pystray`
- **Capture & Audio:** `mss`, NumPy, Pillow, `sounddevice`, `faster-whisper`, `edge-tts`, `pygame.mixer`

**Module Breakdown:**
- `main.py` — Entry point, CLI parsing, DPI awareness, system tray (`pystray`), global VK hotkey dispatcher (`pynput`), backend daemon thread (`uvicorn`), and `pywebview` main loop.
- `config.py` — Pydantic v2 `AppConfig`, resource/data path resolution, and atomic JSON persistence.
- `core/` — `StreamEngine` (`engine.py`), `StreamState` (`state.py`), `EventBus` (`event_bus.py`), `HypePacer` (`pacing.py`), `CastManager` (`cast.py`), `StreamMemory` (`memory.py`), `SpacedSummarizer` (`memory_summarizer.py`), `SincerityGate` (`sincerity.py`), `PortGuard` (`port_guard.py`), `ProgressionManager` (`progression.py`), `UsernamePool` (`usernames.py`), `DemoSimulator` (`demo_mode.py`), FastAPI/WebSocket server (`ws_server.py`), and chatter plugins in `core/features/` (`base.py`, `registry.py`, `donations.py`, `challenges.py`, `polls.py`, `echo_burst.py`).
- `ai/` — OpenAI-compatible `LLMClient` (`client.py`), cache-friendly prompt assembly (`prompts.py`), Pydantic response schemas (`schemas.py`), `TurnDetector` (`turn_detector.py` — pure-NumPy `[1, 80, 800]` log-mel features for `pipecat-ai/smart-turn-v3` ONNX CPU + EN/RU fallback), and multi-mode `SpeechToText` (`stt.py`).
- `capture/` — Single-context `mss` `ScreenCapturer` with 64×36 zonal color-aware frame diffing and pure-NumPy activity classification (`screen.py`), `PrivacyGuard` (`privacy_guard.py`), `window_info.py`, `system_audio.py`, and ring-buffered NumPy high-pass `AudioCapturer` (`audio.py`).
- `media/` — Sequential `MediaQueue` (`sound.py`) using `pygame.mixer.init()` and async `edge-tts` synthesis (`tts.py`).
- `overlay/` — Win32 `OverlayController` (`window.py`) and web UI assets in `overlay/web/` (`overlay.html`, `overlay.css`, `overlay.js`, `dashboard.html`, `dashboard.css`, `dashboard.js`, and modular widgets `chat.js`, `donations.js`, `challenges.js`, `polls.js` with a strict 40-node `#chat-feed` cap and zero `backdrop-filter`).
- `scripts/` — Asset downloader (`fetch_assets.py`), performance & compliance benchmark (`bench_perf.py`), and PyInstaller release builder (`build_exe.ps1`).

</details>

<details>
<summary><strong>Building the Windows EXE</strong></summary>

Build a standalone `--onedir` Windows distribution via PyInstaller:

```powershell
powershell -ExecutionPolicy Bypass -File scripts/build_exe.ps1
```

The script bundles `overlay\web` and `data\usernames.csv`, excludes `tests/`, `scripts/bench_perf.py`, and `test_*.py`, and outputs `dist\StreamSim-AI\StreamSim-AI.exe`.

Verify and launch the built executable:

```powershell
dist\StreamSim-AI\StreamSim-AI.exe --check
dist\StreamSim-AI\StreamSim-AI.exe --demo
```

</details>

<details>
<summary><strong>Testing &amp; Benchmarks</strong></summary>

Run the offline unit and integration test suite (mocked LLM, TTS, audio, screen, and mixer):

```powershell
.venv\Scripts\pytest.exe -q
```

Run the capture/memory performance benchmark and static compliance checks:

```powershell
.venv\Scripts\python.exe scripts/bench_perf.py
```

</details>

---

## License

StreamSim-AI is licensed under the **GNU General Public License v3.0 (GPL-3.0)** — see the [LICENSE](LICENSE) file for details.

## Credits

Datasets used for authentic username and category variety:

- [10,000 Username Ideas by Category and Style](https://www.kaggle.com/datasets/israrlinkbuilder/10000-username-ideas-by-category-and-style)
- [Twitch Top Categories and Streams](https://www.kaggle.com/datasets/canerkonuk/twitch-top-categories-and-streams)
