<p align="center">
  <img src="docs/media/hero-demo.gif" alt="StreamSim-AI overlay running over Noita with live chat, poll, challenge, and donation alert" width="840" />
</p>

# StreamSim-AI

An AI livestream simulator for Windows. It watches your screen, listens to your mic, and runs a live chat, voiced donations, polls, challenges, and channel progression in a transparent overlay over your games.

Works with local models (Ollama, LM Studio) or cloud APIs (OpenAI, Gemini, OpenRouter, Groq). Includes an offline Demo Mode if you just want to try it without an API key.

[![Latest Release](https://img.shields.io/github/v/release/Ash2sh/StreamSim-AI?style=flat-square&label=release)](https://github.com/Ash2sh/StreamSim-AI/releases/latest)
[![Windows 10/11](https://img.shields.io/badge/platform-Windows%2010%20%2F%2011-0078D4?style=flat-square)](https://github.com/Ash2sh/StreamSim-AI/releases/latest)
[![License: GPL-3.0](https://img.shields.io/badge/license-GPL--3.0-blue?style=flat-square)](LICENSE)

## What's inside

- **Reactive chat:** Viewers react to what's on your screen and what you say, reply to each other, and spam 60+ animated 7TV emotes, badges, and name paints.
- **Regulars with memory:** Viewers return across sessions, grow from newcomers into regulars, and remember past jokes and stream moments.
- **Donations, polls & challenges:** Voiced TTS donations (English, Russian, and more), live chat polls, and timed challenges you can mark won or failed on the fly.
- **Click-through overlay & OBS:** Floats over games without stealing clicks (`Ctrl+Alt+E` to move/resize widgets), or use `http://127.0.0.1:8765/overlay` as an OBS Browser Source.

<p align="center">
  <img src="docs/media/chat-closeup.gif" alt="Close-up of the StreamSim-AI live chat overlay with banter, badges, and animated 7TV emotes" />
</p>

## Studio Dashboard

Run sessions, track ranks and achievements, and tweak AI, mic, voices, and hotkeys in your browser at `http://127.0.0.1:8765/dashboard`.

<p align="center">
  <img src="docs/media/studio-dashboard.png" alt="Studio Dashboard Live tab with active challenge, hype meter, donations, and goals" width="840" />
</p>
<p align="center">
  <img src="docs/media/studio-progression.png" alt="Studio Dashboard Progression tab with rank, stats, and achievements" width="760" />
</p>

## Getting started

### Windows release

1. Download the latest zip from [Releases](https://github.com/Ash2sh/StreamSim-AI/releases/latest) and extract it.
2. Run `StreamSim-AI.exe`, then right-click the tray icon and open **Dashboard**.
3. Want to test it right away? Turn on **Offline Demo Mode** under **More ▾** on the Live tab (or run `StreamSim-AI.exe --demo`).
4. For real AI reactions, open **Settings → Voice & AI**, pick a provider (OpenAI, Gemini, OpenRouter, Groq, Ollama, or LM Studio), and hit **Go Live**.

*Tip: Use headphones when donation voices are on so your mic doesn't pick up speaker audio.*

### Run from source

Needs Windows 10/11 (64-bit), Python 3.12, and Edge WebView2 (already installed on most Windows machines).

```powershell
uv venv .venv --python 3.12
uv pip install --python .venv\Scripts\python.exe -r requirements.txt -r requirements-dev.txt
.venv\Scripts\python.exe scripts/fetch_assets.py
.venv\Scripts\python.exe main.py --demo   # or main.py for Live Mode
```

## Technical details

<details>
<summary><strong>Hotkeys &amp; CLI flags</strong></summary>

Default global hotkeys (editable in **Settings → Shortcuts**):

| Shortcut | Action |
| --- | --- |
| `Ctrl+Alt+M` | Mute / unmute mic |
| `Ctrl+Alt+E` | Toggle overlay edit / click-through mode |
| `Ctrl+Alt+9` | Mark active challenge won |
| `Ctrl+Alt+0` | Mark active challenge failed |
| `Ctrl+Alt+H` | Panic hide / show overlay |

CLI flags (`main.py` and `StreamSim-AI.exe`):

| Flag | What it does |
| --- | --- |
| `--demo` | Start in offline Demo Mode (no API calls) |
| `--no-overlay` | Run backend + dashboard without desktop overlay (for OBS-only setups) |
| `--port <PORT>` | Override local server port (default `8765`) |
| `--debug` | Enable debug mode and `/api/metrics`, `/api/test/*`, `/api/debug/*` |
| `--check` | Verify bundled assets and exit |

</details>

<details>
<summary><strong>AI, STT, TTS &amp; persistence options</strong></summary>

All settings live in **Settings** and save atomically to `config.json`.

- **AI:** OpenAI-compatible APIs (OpenAI, OpenRouter, Gemini, Groq, Ollama, LM Studio, custom URLs). Supports `vision_detail`, cooldown/heartbeat tuning, and custom prompt overrides.
- **STT (`stt_mode`):** `auto`, `local` (`faster-whisper` int8 CPU), `direct_llm` (raw WAV), `api`, or `disabled`. Uses a pure-NumPy adaptive VAD with optional Smart Turn v3 ONNX pause detection (`~8 MB`) and optional Windows WASAPI desktop audio capture.
- **TTS:** Async `edge-tts` with automatic Cyrillic/Latin voice routing (`en-US-*MultilingualNeural` for Cyrillic, `en-US`/`en-GB` pool for Latin) + 3-tier donation SFX via `pygame.mixer`.
- **Data directory:** Stored in `STREAMSIM_DATA_DIR` if set, `%APPDATA%\StreamSim-AI\` for the `.exe`, or the repo root when running from source.

</details>

<details>
<summary><strong>Architecture, build &amp; tests</strong></summary>

- **Stack:** Python 3.12, FastAPI, Uvicorn, Pydantic v2, `pywebview` (WebView2) + Win32 `ctypes`, `mss`, NumPy, `sounddevice`, `faster-whisper`, `edge-tts`, `pygame.mixer`.
- **Layout:** `main.py` (entry/tray/hotkeys), `config.py`, `core/` (engine, state, pacing, cast, memory, progression, WS server, features), `ai/` (LLM, prompts, STT, turn detector), `capture/` (screen, audio, privacy guard), `media/` (SFX/TTS queue), `overlay/` (Win32 window + `overlay/web/` UI), `scripts/`.
- **Build EXE:** `powershell -ExecutionPolicy Bypass -File scripts/build_exe.ps1` → `dist\StreamSim-AI\StreamSim-AI.exe`.
- **Tests & perf check:** `.venv\Scripts\pytest.exe -q` and `.venv\Scripts\python.exe scripts/bench_perf.py`.

</details>

## License & credits

Licensed under [GPL-3.0](LICENSE).

Username and category lists built with [10,000 Username Ideas](https://www.kaggle.com/datasets/israrlinkbuilder/10000-username-ideas-by-category-and-style) and [Twitch Top Categories](https://www.kaggle.com/datasets/canerkonuk/twitch-top-categories-and-streams).
