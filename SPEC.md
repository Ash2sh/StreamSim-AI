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
- `sfx.play` -> `{"file": str}`
- `tts.spoken` -> `{"text": str, "ts": float}`
- `llm.inflight` -> `{"active": bool}`
- `pacer.cancel_pending` -> `{}`

## 4. WebSocket Protocol (`ws://127.0.0.1:8765/ws`)
Envelope: `{"type": "<event_type>", "payload": {...}}`
- `chat_message`: `{msg_id, user, tier, badges, color, text, is_echo, name_paint?}`
- `chat_delete`: `{msg_id, user}`
- `state_update`: `{viewers, peak_viewers, session_elapsed_sec, hype, donations_total, is_live, mic_muted, demo_mode, chat_paused, mood, stream_context, active_challenge}`
- `donation_show`: `{id, user, amount, tier, text, gif_url}`
- `donation_hide`: `{id}`
- `challenge_update`: `{status, title, description, remaining_sec, reward_usd}`
- `poll_update` / `poll_clear`: `{poll_id, question, options, votes, percentages, total_votes, remaining_sec, ended, winner_index}`
- `layout_update`: `{chat, donation, challenge, stats, poll}`
- `overlay_mode`: `{edit_mode, visible, scale, opacity, exclude_from_capture, hotkeys}`
- `progression_update`: `{xp, level, level_xp, level_xp_next, rank, ...}`
- `stt_status` / `stt_download_progress` / `turn_status` / `turn_download_progress`
- `system_toast`: `{message}`
- `debug_event` *(ONLY emitted when `debug_mode == true`)*: `{scene_summary, dispatched_events, retrieved_memories, promoted_viewers, raw_json, frame_diff_skipped, llm_error, llm_timed_out}`

## 5. HTTP Endpoints
- `GET /overlay`, `GET /dashboard`, `GET /overlay.{css,js}`, `GET /dashboard.{css,js}`
- `GET /api/config`, `POST /api/config`
- `GET /api/overlay/layout`, `POST /api/overlay/layout`, `POST /api/overlay/layout/reset`, `POST /api/overlay/edit-mode`
- `GET /api/emotes`, `GET /api/emotes/meta`, `POST /api/emotes/refresh`
- `GET /api/devices`, `GET /api/audio/level`, `POST /api/audio/test-tts`, `POST /api/test-connection`
- `GET /api/stt/models`, `POST /api/stt/models/install`, `GET /api/stt/status`
- `GET /api/turn/status`, `POST /api/turn/install`
- `GET /api/progression`, `GET /api/memories`, `PUT /api/memories/{index}`, `DELETE /api/memories/{index}`
- `GET /api/prompts/defaults`, `POST /api/prompts/reset`, `POST /api/data/reset`
- `POST /api/stream/start`, `POST /api/stream/stop`, `POST /api/stream/mic-mute`, `POST /api/stream/context`, `POST /api/stream/reset-context`
- `POST /api/challenge/complete`, `POST /api/challenge/fail`
- **Debug-only (`403` when `debug_mode == false`):**
  - `GET /api/metrics`, `GET /api/debug/state`, `GET /api/debug/viewers`, `DELETE /api/debug/viewers/{username}`
  - `GET /api/debug/memory`, `POST /api/debug/memory`, `DELETE /api/debug/memory/{index}`
  - `POST /api/test/{event}` (`donation`, `mega_donation`, `hype_spike`, `challenge`, `chat_burst`)

## 6. Global Hotkeys (Configurable via `config.json` / Dashboard, VK-code layout-independent)
- `Ctrl+Alt+M`: Toggle Microphone Mute
- `Ctrl+Alt+E`: Toggle Overlay Edit Mode (Click-Through <-> Draggable/Resizable)
- `Ctrl+Alt+9`: Complete Active Challenge
- `Ctrl+Alt+0`: Fail Active Challenge
- `Ctrl+Alt+H`: Panic Toggle (Hide/Show Overlay)
