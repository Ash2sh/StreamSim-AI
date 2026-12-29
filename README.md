# StreamSim-AI

Ultra-lightweight, extensible Windows 10/11 desktop overlay that simulates a hyper-realistic English-language Twitch livestream reacting in real time to your screen and microphone via an OpenAI-compatible API (**OmniRoute**), plus an offline **Demo Mode**.

## Features
- **Real Twitch Realism:** Animated 7TV `.webp` emotes, SVG badges (`mod`, `vip`, `sub`, `prime`, `founder`), hype-scaled chat velocity, and StreamElements-style 3-tier GIF/TTS donations.
- **Living Community & Long-Term Memory:** Newcomers organically evolve into `familiar` and `regular` viewers with persistent `personal_notes`, Q&A threads, and hybrid BM25/embedding stream lore.
- **Gaming-Safe Performance:** Zero `backdrop-filter`, zero `torch`/local embeddings, single reused `mss` context with 64x36 frame-diffing, 40-node DOM cap, and `pygame.mixer.init()` only.
- **Hotkeys (Conflict-Free & Editable):** `Ctrl+Alt+M` Mute Mic | `Ctrl+Alt+E` Edit/Click-Through | `Ctrl+Alt+9` Win Challenge | `Ctrl+Alt+0` Fail Challenge | `Ctrl+Alt+H` Hide/Show Overlay.

## Quick Start (Dev)
```powershell
uv venv .venv --python 3.12
uv pip install --python .venv\Scripts\python.exe -r requirements.txt -r requirements-dev.txt
.venv\Scripts\python.exe scripts/fetch_assets.py
.venv\Scripts\pytest.exe -q
.venv\Scripts\python.exe main.py --demo
```

## Build Windows Release (`--onedir`)
```powershell
powershell -ExecutionPolicy Bypass -File scripts/build_exe.ps1
dist\StreamSim-AI\StreamSim-AI.exe --demo
```
