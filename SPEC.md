# StreamSim-AI — Technical Specification (Single Source of Truth)

## 1. Persisted JSON Schemas (`schema_version: 1`, `extra="ignore"`)
All persisted files (`config.json`, `viewers.json`, `stream_memory.json`, `progression.json`) use `schema_version: 1` and Pydantic `ConfigDict(extra="ignore")`.
Runtime data is stored via `user_data_path()` in `%APPDATA%\StreamSim-AI\` when frozen on Windows (surviving executable rebuilds and updates), in the repository root during dev runs, or via the `STREAMSIM_DATA_DIR` env override for tests; bundled web assets use `resource_path()` (`sys._MEIPASS` when frozen).

## 2. Dynamic Viewer Lifecycle (`core/cast.py` + `viewers.json`)
- **Seed:** 5 initial regulars (including 1 `mod`).
- **Tiers:**
  - `newcomer`: `loyalty` 0–2, `badges: []` (or rare `prime`). Reacts ONLY to live screen/speech; NEVER accesses `long_term_memories`.
  - `familiar`: Auto-promoted when `messages_seen >= 3` OR `streamer_replies >= 1` OR `loyalty >= 3`. Unlocks `sub` badge, up to 5 rolling `personal_notes`. Passive chat messages cap progression at `familiar`.
  - `regular`: Auto-promoted only with genuine engagement (`streamer_replies > 0` or `total_donated > 0`) AND (`loyalty >= 7` OR (`streamer_replies >= 2` and `messages_seen >= 5`) OR `total_donated > 0`). Unlocks `sub`/`vip`/`founder` badges, full access to `long_term_memories`, accounts for ~75–80% of donations.
  - `mod`: Moderator tier with `mod` badge and full memory access.
- **Pruning:** If `newcomer` count > 250, prune oldest unengaged newcomers (`streamer_replies == 0`, `total_donated == 0`). NEVER prune `familiar`, `regular`, or `mod`.
- **O(1) Prompt Sampling:** Sample 3–4 `regular`s + 2 `familiar`s per LLM tick.
- **Extensible Field:** `traits: dict[str, Any]` on every `ViewerProfile`.

## 3. EventBus (`core/event_bus.py`)
Lightweight async pub/sub (`subscribe(event_name, handler)`, `unsubscribe(event_name, handler)`, `await publish(event_name, payload)`). Exceptions in individual handlers are caught and logged so one faulty subscriber never breaks the stream loop.

Core internal events:
- `ws.broadcast` -> `{"type": str, "payload": dict}`
- `donation.accepted` -> `{"user": str, "amount": float, "tier": str, "voice_style": str, "text": str, "gif_url": str}`
- `challenge.updated` -> `{"status": str, "title": str, "description": str, "remaining_sec": int, "reward_usd": float}`
- `chat.queued` -> `{"messages": list[dict], "hype": int}`
- `echo.burst` -> `{"tokens": list[str], "count": int}`

## 4. WebSocket Protocol (`ws://127.0.0.1:8765/ws`)
Envelope: `{"type": "<event_type>", "payload": {...}}`
- `chat_message`: `{user, tier, badges, color, text, is_echo}`
- `state_update`: `{viewers, hype, donations_total, is_live, mic_muted, demo_mode, stream_context}`
- `donation_show`: `{id, user, amount, tier, text, gif_url}`
- `donation_hide`: `{id}`
- `challenge_update`: `{status, title, description, remaining_sec, reward_usd}`
- `overlay_mode`: `{edit_mode, visible, scale, opacity}`
- `system_toast`: `{level, message}`
- `debug_event` *(ONLY emitted when `debug_mode == true`)*: `{scene_summary, dispatched_events, retrieved_memories, promoted_viewers, raw_json, frame_diff_skipped}`

## 5. HTTP Endpoints
- `GET /overlay`, `GET /dashboard`
- `GET /api/config`, `POST /api/config`
- `GET /api/devices`
- `POST /api/stream/start`, `POST /api/stream/stop`, `POST /api/stream/reset-context`
- **Debug-only (`403` when `debug_mode == false`):**
  - `GET /api/metrics`
  - `POST /api/test/{event}` (`donation`, `mega_donation`, `hype_spike`, `challenge`, `chat_burst`)

## 6. Global Hotkeys (Configurable via `config.json` / Dashboard, VK-code layout-independent)
- `Ctrl+Alt+M`: Toggle Microphone Mute
- `Ctrl+Alt+E`: Toggle Overlay Edit Mode (Click-Through <-> Draggable/Resizable)
- `Ctrl+Alt+9`: Complete Active Challenge
- `Ctrl+Alt+0`: Fail Active Challenge
- `Ctrl+Alt+H`: Panic Toggle (Hide/Show Overlay)
