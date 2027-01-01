from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager
import inspect
import logging
from typing import Any, Optional

import psutil
from fastapi import FastAPI, HTTPException, WebSocket, WebSocketDisconnect
from fastapi.responses import HTMLResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from ai.prompts import get_default_prompts
from ai.schemas import StreamContext
from ai.stt_models import STTModelManager
from ai.turn_models import TurnModelManager
from capture.audio import list_microphones
from config import APP_VERSION, AppConfig, PromptOverrides, WidgetLayout, resource_path, save_config
from core.cast import CastManager, _seed_regulars
from core.emotes import get_emote_manager
from core.engine import StreamEngine
from core.event_bus import EventBus
from core.features.registry import FeatureRegistry
from core.memory import StreamMemory
from core.state import StreamState

logger = logging.getLogger(__name__)


class ConnectionManager:
    def __init__(self) -> None:
        self.active: list[WebSocket] = []

    async def connect(self, ws: WebSocket) -> None:
        await ws.accept()
        self.active.append(ws)

    def disconnect(self, ws: WebSocket) -> None:
        if ws in self.active:
            self.active.remove(ws)

    async def broadcast_json(self, data: dict[str, Any]) -> None:
        dead: list[WebSocket] = []
        for ws in list(self.active):
            try:
                await ws.send_json(data)
            except Exception:
                dead.append(ws)
        for ws in dead:
            self.disconnect(ws)


    async def close_all(self) -> None:
        for ws in list(self.active):
            try:
                await ws.close()
            except Exception:
                pass
        self.active.clear()


def create_app(
    config: AppConfig,
    state: StreamState,
    cast: CastManager,
    memory: StreamMemory,
    registry: FeatureRegistry,
    bus: EventBus,
    engine: StreamEngine,
    overlay_ctrl: Any = None,
    pacer: Any = None,
    media_queue: Any = None,
    hotkey_dispatcher: Any = None,
    progression: Any = None,
    stt_model_mgr: Optional[STTModelManager] = None,
    turn_model_mgr: Optional[TurnModelManager] = None,
) -> FastAPI:
    ws_mgr = ConnectionManager()
    model_mgr = stt_model_mgr or STTModelManager(bus=bus)
    turn_mgr = turn_model_mgr or getattr(engine, "turn_model_mgr", None) or TurnModelManager(bus=bus)

    @asynccontextmanager
    async def lifespan(_app: FastAPI):
        yield
        await ws_mgr.close_all()
        if hasattr(engine, "aclose"):
            res = engine.aclose()
            if inspect.isawaitable(res):
                await res

    app = FastAPI(title="StreamSim-AI", version=APP_VERSION, lifespan=lifespan)

    async def _forward_ws(payload: dict[str, Any]) -> None:
        await ws_mgr.broadcast_json(payload)

    bus.subscribe("ws.broadcast", _forward_ws)

    web_dir = resource_path("overlay/web")
    assets_dir = web_dir / "assets"
    cache_emotes_dir = get_emote_manager().cache_dir
    if cache_emotes_dir.exists():
        app.mount("/assets/emotes-cache", StaticFiles(directory=str(cache_emotes_dir)), name="emotes-cache")
    if assets_dir.exists():
        app.mount("/assets", StaticFiles(directory=str(assets_dir)), name="assets")
    widgets_dir = web_dir / "widgets"
    if widgets_dir.exists():
        app.mount("/widgets", StaticFiles(directory=str(widgets_dir)), name="widgets")

    async def _read_web_file(filename: str, fallback: str = "") -> str:
        p = web_dir / filename
        if not p.exists():
            return fallback
        return await asyncio.to_thread(p.read_text, encoding="utf-8")

    @app.get("/overlay", response_class=HTMLResponse)
    async def get_overlay() -> HTMLResponse:
        return HTMLResponse(await _read_web_file("overlay.html", "<html><body>Overlay not built yet.</body></html>"))

    @app.get("/dashboard", response_class=HTMLResponse)
    async def get_dashboard() -> HTMLResponse:
        return HTMLResponse(await _read_web_file("dashboard.html", "<html><body>Dashboard not built yet.</body></html>"))

    @app.get("/overlay.css")
    async def get_overlay_css() -> HTMLResponse:
        return HTMLResponse(await _read_web_file("overlay.css"), media_type="text/css")

    @app.get("/overlay.js")
    async def get_overlay_js() -> HTMLResponse:
        return HTMLResponse(await _read_web_file("overlay.js"), media_type="application/javascript")

    @app.get("/dashboard.css")
    async def get_dashboard_css() -> HTMLResponse:
        return HTMLResponse(await _read_web_file("dashboard.css"), media_type="text/css")

    @app.get("/dashboard.js")
    async def get_dashboard_js() -> HTMLResponse:
        return HTMLResponse(await _read_web_file("dashboard.js"), media_type="application/javascript")

    @app.get("/api/emotes")
    async def get_emotes() -> dict[str, str]:
        return get_emote_manager().get_all_emotes()

    @app.get("/api/emotes/meta")
    async def get_emotes_meta() -> dict[str, Any]:
        return {"zero_width": get_emote_manager().get_zero_width_emotes()}

    @app.post("/api/emotes/refresh")
    async def refresh_emotes() -> dict[str, Any]:
        mgr = get_emote_manager()
        await asyncio.to_thread(mgr.reload)
        return {"count": len(mgr.get_all_emotes())}

    @app.get("/api/config")
    async def get_config() -> dict[str, Any]:
        return config.model_dump()

    @app.post("/api/config")
    async def update_config(patch: dict[str, Any]) -> dict[str, Any]:
        prev_monitor = config.monitor_index
        merged = config.model_dump()
        for k, v in patch.items():
            if k in ("hotkeys", "overlay_geometry", "widget_layout", "prompt_overrides") and isinstance(v, dict) and isinstance(merged.get(k), dict):
                merged[k].update(v)
            else:
                merged[k] = v
        updated = AppConfig.model_validate(merged)
        for field_name in AppConfig.model_fields:
            setattr(config, field_name, getattr(updated, field_name))
        await asyncio.to_thread(save_config, config)

        # Hot-reload live subsystems
        engine.apply_config(config)
        if pacer is not None and hasattr(pacer, "set_chat_chaos"):
            pacer.set_chat_chaos(config.chat_chaos)
        if pacer is not None and hasattr(pacer, "set_include_streamers"):
            pacer.set_include_streamers(config.include_streamers)
        if pacer is not None and hasattr(pacer, "set_chat_language"):
            pacer.set_chat_language(config.chat_language)
        if media_queue is not None:
            media_queue.sfx_volume = config.sfx_volume
            media_queue.tts_volume = config.tts_volume
            media_queue.sfx_enabled = config.sfx_enabled
            media_queue.tts_enabled = config.tts_enabled
            media_queue.tts_voice = config.tts_voice
            media_queue.tts_rate = config.tts_rate
            media_queue.tts_pitch = config.tts_pitch
        if hotkey_dispatcher is not None and hasattr(hotkey_dispatcher, "set_hotkeys"):
            hotkey_dispatcher.set_hotkeys(config.hotkeys)
        if overlay_ctrl is not None:
            if hasattr(overlay_ctrl, "set_exclude_from_capture"):
                overlay_ctrl.set_exclude_from_capture(config.exclude_overlay_from_capture)
            if config.monitor_index != prev_monitor and hasattr(overlay_ctrl, "move_to_monitor"):
                overlay_ctrl.move_to_monitor(config.monitor_index)
            await bus.publish("ws.broadcast", {"type": "overlay_mode", "payload": overlay_ctrl.mode_payload()})

        await bus.publish("ws.broadcast", {"type": "state_update", "payload": state.to_ws_payload()})
        await bus.publish(
            "ws.broadcast",
            {
                "type": "turn_status",
                "payload": {
                    "enabled": bool(config.smart_turn_enabled),
                    "installed": turn_mgr.is_installed() or bool(engine.turn_detector.status_dict().get("installed")),
                    "detector": engine.turn_detector.status_dict(),
                },
            },
        )
        return config.model_dump()

    @app.get("/api/overlay/layout")
    async def get_overlay_layout() -> dict[str, Any]:
        return config.widget_layout.model_dump()

    @app.post("/api/overlay/layout")
    async def update_overlay_layout(patch: dict[str, Any]) -> dict[str, Any]:
        merged = config.widget_layout.model_dump()
        for key, rect in patch.items():
            if key in merged and isinstance(rect, dict):
                merged[key].update(rect)
        config.widget_layout = WidgetLayout.model_validate(merged)
        await asyncio.to_thread(save_config, config)
        payload = config.widget_layout.model_dump()
        await bus.publish("ws.broadcast", {"type": "layout_update", "payload": payload})
        return payload

    @app.post("/api/overlay/layout/reset")
    async def reset_overlay_layout() -> dict[str, Any]:
        config.widget_layout = WidgetLayout()
        await asyncio.to_thread(save_config, config)
        payload = config.widget_layout.model_dump()
        await bus.publish("ws.broadcast", {"type": "layout_update", "payload": payload})
        return payload

    @app.post("/api/overlay/edit-mode")
    async def set_overlay_edit_mode(body: Optional[dict[str, Any]] = None) -> dict[str, Any]:
        if overlay_ctrl is not None:
            if body and "edit_mode" in body:
                overlay_ctrl.set_edit_mode(bool(body["edit_mode"]))
            else:
                overlay_ctrl.toggle_edit_mode()
            return overlay_ctrl.mode_payload()
        edit_val = bool(body.get("edit_mode", True)) if body else True
        payload = {
            "edit_mode": edit_val,
            "visible": True,
            "scale": config.overlay_geometry.scale,
            "opacity": config.overlay_geometry.opacity,
        }
        await bus.publish("ws.broadcast", {"type": "overlay_mode", "payload": payload})
        return payload

    @app.get("/api/audio/level")
    async def get_audio_level(preview: bool = False) -> dict[str, Any]:
        if engine.audio is None:
            thr = round(float(config.vad_threshold), 4)
            return {
                "rms": 0.0,
                "threshold": thr,
                "base_threshold": thr,
                "noise_floor": 0.0,
                "adaptive_vad": bool(config.vad_adaptive),
                "speaking": False,
                "muted": state.mic_muted,
            }
        if preview and not state.is_live and not state.mic_muted and hasattr(engine.audio, "touch_preview"):
            engine.audio.touch_preview(ttl_sec=10.0)
        eff = getattr(engine.audio, "effective_threshold", engine.audio.vad_threshold)
        nf = getattr(engine.audio, "noise_floor", 0.0)
        return {
            "rms": round(float(engine.audio.last_rms), 4),
            "threshold": round(float(eff), 4),
            "base_threshold": round(float(engine.audio.vad_threshold), 4),
            "noise_floor": round(float(nf), 4),
            "adaptive_vad": bool(getattr(engine.audio, "adaptive_vad", False)),
            "speaking": bool(engine.audio.is_speaking),
            "muted": bool(state.mic_muted),
        }

    @app.get("/api/stt/models")
    async def get_stt_models() -> dict[str, Any]:
        models = await asyncio.to_thread(model_mgr.list_models)
        return {
            "models": models,
            "download": model_mgr.status(),
            "load_state": getattr(engine.stt, "load_state", "unloaded"),
        }

    @app.post("/api/stt/models/install")
    async def install_stt_model(body: dict[str, Any]) -> dict[str, Any]:
        model_id = str(body.get("model", "")).strip() or config.local_whisper_model
        res = model_mgr.start_install(model_id)
        if not res.get("started"):
            raise HTTPException(status_code=400, detail=res.get("error", "Could not start download"))
        return res

    @app.get("/api/stt/status")
    async def get_stt_status() -> dict[str, Any]:
        return {
            "state": getattr(engine.stt, "load_state", "unloaded"),
            "model": getattr(engine.stt, "local_whisper_model", config.local_whisper_model),
            "download": model_mgr.status(),
        }

    @app.get("/api/turn/status")
    async def get_turn_status() -> dict[str, Any]:
        det_status = engine.turn_detector.status_dict()
        installed = await asyncio.to_thread(turn_mgr.is_installed)
        return {
            "enabled": bool(config.smart_turn_enabled),
            "installed": installed or bool(det_status.get("installed")),
            "detector": det_status,
            "download": turn_mgr.status(),
        }

    @app.post("/api/turn/install")
    async def install_turn_model() -> dict[str, Any]:
        def _on_ready(path: Any) -> None:
            det = engine.reload_turn_detector(path)
            lp = turn_mgr.loop
            if lp is not None and not lp.is_closed():
                asyncio.run_coroutine_threadsafe(
                    bus.publish(
                        "ws.broadcast",
                        {
                            "type": "turn_status",
                            "payload": {
                                "enabled": bool(config.smart_turn_enabled),
                                "installed": True,
                                "detector": det,
                            },
                        },
                    ),
                    lp,
                )

        res = turn_mgr.start_install(on_complete=_on_ready)
        if not res.get("started"):
            raise HTTPException(status_code=400, detail=res.get("error", "Could not start Smart Turn download"))
        return res

    @app.post("/api/audio/test-tts")
    async def test_tts(body: Optional[dict[str, Any]] = None) -> dict[str, Any]:
        if media_queue is None:
            return {"ok": False, "detail": "MediaQueue not attached"}
        text = str((body or {}).get("text", "Testing StreamSim text to speech audio."))
        ok = await media_queue.test_tts(text)
        return {"ok": ok}

    @app.post("/api/test-connection")
    async def test_connection() -> dict[str, Any]:
        ok, detail = await engine.client.test_connection()
        return {"ok": ok, "detail": detail}

    @app.post("/api/stream/context")
    async def set_stream_context(body: dict[str, Any]) -> dict[str, Any]:
        merged = state.stream_context.model_dump()
        merged.update({k: v for k, v in body.items() if k in ("category", "topic", "vibe") and v})
        state.stream_context = StreamContext.model_validate(merged)
        state.record_timeline_event(state.stream_context.category, state.stream_context.topic)
        await bus.publish("ws.broadcast", {"type": "state_update", "payload": state.to_ws_payload()})
        return {"stream_context": state.stream_context.model_dump()}

    @app.get("/api/devices")
    async def get_devices() -> dict[str, Any]:
        monitors = (
            await asyncio.to_thread(engine.screen.list_monitors)
            if engine.screen
            else [{"index": 1, "name": "Primary Monitor"}]
        )
        mics = await asyncio.to_thread(list_microphones)
        return {"microphones": mics, "monitors": monitors}

    @app.get("/api/progression")
    async def get_progression() -> dict[str, Any]:
        if progression is not None:
            return progression.to_payload()
        from core.progression import ProgressionManager

        return ProgressionManager().to_payload()

    @app.get("/api/prompts/defaults")
    async def api_prompt_defaults() -> dict[str, str]:
        return get_default_prompts(registry)

    @app.post("/api/prompts/reset")
    async def api_prompts_reset() -> dict[str, Any]:
        config.prompt_overrides = PromptOverrides()
        await asyncio.to_thread(save_config, config)
        engine.apply_config(config)
        return {"reset": True, "prompt_overrides": config.prompt_overrides.model_dump()}

    @app.post("/api/data/reset")
    async def api_data_reset(body: dict[str, Any]) -> dict[str, Any]:
        if not body.get("confirm"):
            raise HTTPException(status_code=400, detail="Confirmation required (confirm: true)")
        wiped: list[str] = []
        if body.get("reset_memory"):
            memory.entries.clear()
            memory._rebuild_index()
            await asyncio.to_thread(memory.save)
            wiped.append("memory")
        if body.get("reset_viewers"):
            cast.viewers = _seed_regulars()
            cast.promoted_recent.clear()
            cast.drain_promotions()
            await asyncio.to_thread(cast.save)
            wiped.append("viewers")
        if body.get("reset_progression") and progression is not None:
            await asyncio.to_thread(progression.reset)
            await bus.publish("ws.broadcast", {"type": "progression_update", "payload": progression.to_payload()})
            wiped.append("progression")
        state.reset_context()
        await bus.publish("ws.broadcast", {"type": "state_update", "payload": state.to_ws_payload()})
        return {"reset": wiped}

    @app.post("/api/stream/mic-mute")
    async def toggle_mic_mute(body: Optional[dict[str, Any]] = None) -> dict[str, Any]:
        if body and "muted" in body:
            state.mic_muted = bool(body["muted"])
        else:
            state.mic_muted = not state.mic_muted
        if engine.audio is not None:
            engine.audio.muted = state.mic_muted
        await bus.publish("ws.broadcast", {"type": "state_update", "payload": state.to_ws_payload()})
        return {"mic_muted": state.mic_muted}

    @app.post("/api/challenge/complete")
    async def api_challenge_complete() -> dict[str, Any]:
        chal = registry.get("challenge")
        if chal is not None and hasattr(chal, "complete"):
            await chal.complete(state, bus)
        return {"ok": True}

    @app.post("/api/challenge/fail")
    async def api_challenge_fail() -> dict[str, Any]:
        chal = registry.get("challenge")
        if chal is not None and hasattr(chal, "fail"):
            await chal.fail(state, bus)
        return {"ok": True}

    @app.post("/api/stream/start")
    async def start_stream() -> Any:
        needs_local_stt = (
            not config.demo_mode
            and (
                config.stt_mode == "local"
                or (config.stt_mode == "auto" and not config.stt_base_url.strip())
            )
        )
        if needs_local_stt and getattr(engine.stt, "_local_model", None) is None:
            if not await asyncio.to_thread(model_mgr.is_installed, config.local_whisper_model):
                return JSONResponse(
                    status_code=409,
                    content={
                        "code": "stt_model_not_installed",
                        "model": config.local_whisper_model,
                        "detail": f"Local Whisper model '{config.local_whisper_model}' is not installed. Please install it in Settings.",
                    },
                )
        await engine.start()
        return {"is_live": state.is_live, "demo_mode": state.demo_mode}

    @app.post("/api/stream/stop")
    async def stop_stream() -> dict[str, Any]:
        recap = await engine.stop()
        return {"is_live": state.is_live, "recap": recap}

    @app.post("/api/stream/reset-context")
    async def reset_context() -> dict[str, Any]:
        state.reset_context()
        await bus.publish("ws.broadcast", {"type": "state_update", "payload": state.to_ws_payload()})
        await bus.publish(
            "ws.broadcast",
            {"type": "challenge_update", "payload": {"status": "none", "title": "", "description": "", "remaining_sec": 0, "reward_usd": 0}},
        )
        return {"reset": True, "stream_context": state.stream_context.model_dump()}

    def _require_debug() -> None:
        if not config.debug_mode:
            raise HTTPException(status_code=403, detail="Debug mode is disabled")

    @app.get("/api/metrics")
    async def get_metrics() -> dict[str, Any]:
        _require_debug()
        proc = psutil.Process()
        latencies = engine.client.latencies_ms
        avg_lat = round(sum(latencies) / len(latencies), 1) if isinstance(latencies, list) and latencies else 0.0
        return {
            "cpu_percent": proc.cpu_percent(interval=None),
            "rss_mb": round(proc.memory_info().rss / (1024 * 1024), 2),
            "ws_clients": len(ws_mgr.active),
            "avg_api_latency_ms": avg_lat,
            "viewer_tiers": cast.tier_counts(),
            "memory_count": len(memory.entries),
            "loaded_features": registry.list_features(),
        }

    @app.post("/api/test/{event}")
    async def trigger_test_event(event: str) -> dict[str, Any]:
        _require_debug()
        def _pick_regular(idx: int, fallback: str) -> tuple[str, str, list[str], str]:
            regs = [v for v in cast.viewers.values() if v.tier.value == "regular"]
            mods = [v for v in cast.viewers.values() if v.tier.value == "mod"]
            if idx == -1 and mods:
                p = mods[0]
                return p.username, p.tier.value, p.badges, p.color
            if regs:
                p = regs[idx % len(regs)]
                return p.username, p.tier.value, p.badges, p.color
            return fallback, "regular", ["sub"], "#9147FF"

        reg_u, _, _, _ = _pick_regular(0, "stream_reg")
        mod_u, mod_t, mod_b, mod_c = _pick_regular(-1, "stream_mod")
        reg2_u, reg2_t, reg2_b, reg2_c = _pick_regular(1, "stream_vip")

        if event == "donation":
            await registry.dispatch(
                [{"type": "donation", "_force": True, "user": reg_u, "amount": 15.0, "voice_style": "male_energetic", "text": "Test tier 2 donation!"}],
                state,
                bus,
            )
        elif event == "mega_donation":
            await registry.dispatch(
                [{"type": "donation", "_force": True, "user": reg_u, "amount": 100.0, "voice_style": "male_deep", "text": "MEGA WHALE INCOMING!"}],
                state,
                bus,
            )
        elif event == "hype_spike":
            state.adjust_hype(45)
            await registry.dispatch([{"type": "echo_burst", "tokens": ["POGGERS", "KEKW", "Clap"], "count": 8}], state, bus)
            await bus.publish("ws.broadcast", {"type": "state_update", "payload": state.to_ws_payload()})
        elif event == "challenge":
            state.active_challenge = None
            await registry.dispatch(
                [{"type": "challenge", "action": "propose", "title": "Debug Challenge", "description": "Win in 60s", "duration_sec": 60, "reward_usd": 25.0}],
                state,
                bus,
            )
        elif event == "chat_burst":
            await bus.publish(
                "chat.queued",
                {
                    "messages": [
                        {"user": reg2_u, "tier": reg2_t, "badges": reg2_b, "color": reg2_c, "text": "test chat burst catJAM", "is_echo": False},
                        {"user": mod_u, "tier": mod_t, "badges": mod_b, "color": mod_c, "text": "debug mode active PogChamp", "is_echo": False},
                    ],
                    "hype": state.hype,
                },
            )
        else:
            raise HTTPException(status_code=404, detail=f"Unknown test event: {event}")
        return {"triggered": event}

    @app.get("/api/debug/state")
    async def get_debug_state() -> dict[str, Any]:
        _require_debug()
        stt_status = getattr(engine.stt, "last_status", {})
        stt_log = engine.stt.get_activity_log() if hasattr(engine.stt, "get_activity_log") else []
        raw_llm_status = (
            engine.client.get_debug_status()
            if hasattr(engine.client, "get_debug_status")
            else None
        )
        if isinstance(raw_llm_status, dict):
            llm_status = raw_llm_status
        else:
            raw_to = getattr(engine.client, "timeout_sec", config.llm_timeout_sec)
            raw_err = getattr(engine.client, "last_error", "")
            raw_timed = getattr(engine.client, "last_timed_out", False)
            llm_status = {
                "timeout_sec": raw_to if isinstance(raw_to, (int, float)) else config.llm_timeout_sec,
                "last_error": raw_err if isinstance(raw_err, str) else "",
                "last_timed_out": raw_timed if isinstance(raw_timed, bool) else False,
            }
        return {
            "is_live": state.is_live,
            "demo_mode": state.demo_mode,
            "mic_muted": state.mic_muted,
            "viewers": state.viewers,
            "hype": state.hype,
            "donations_total": round(state.donations_total, 2),
            "stream_context": state.stream_context.model_dump(),
            "active_challenge": (
                {
                    "title": state.active_challenge.title,
                    "remaining_sec": state.active_challenge.remaining_sec,
                    "reward_usd": state.active_challenge.reward_usd,
                }
                if state.active_challenge
                else None
            ),
            "recent_scenes": [text for _, text in state.recent_scenes],
            "recent_speeches": [text for _, text in state.recent_speeches],
            "pending_threads": [{"user": t.user, "text": t.text} for t in state.pending_threads],
            "recent_messages": list(state.recent_messages),
            "stt_status": stt_status,
            "stt_log": stt_log,
            "turn_status": engine.turn_detector.status_dict(),
            "active_poll": state.active_poll.to_dict() if state.active_poll else None,
            "llm_status": llm_status,
        }

    @app.get("/api/memories")
    async def list_memories() -> dict[str, Any]:
        entries = memory.list_entries()
        return {"count": len(entries), "entries": entries}

    @app.put("/api/memories/{index}")
    async def update_memory_entry(index: int, body: dict[str, Any]) -> dict[str, Any]:
        ok = memory.update_entry(
            index,
            summary=body.get("summary"),
            tags=body.get("tags"),
            keywords=body.get("keywords"),
            sticky_ticks=body.get("sticky_ticks"),
            cooldown_sec=body.get("cooldown_sec"),
            importance=body.get("importance"),
        )
        if not ok:
            raise HTTPException(status_code=404, detail="Memory index out of range")
        await asyncio.to_thread(memory.save)
        return {"updated": index, "entries": memory.list_entries()}

    @app.delete("/api/memories/{index}")
    async def delete_memory_entry(index: int) -> dict[str, Any]:
        if not memory.delete_entry(index):
            raise HTTPException(status_code=404, detail="Memory index out of range")
        await asyncio.to_thread(memory.save)
        return {"deleted": index, "count": len(memory.entries)}

    @app.get("/api/debug/memory")
    async def get_debug_memory() -> dict[str, Any]:
        _require_debug()
        return {
            "count": len(memory.entries),
            "entries": [
                {
                    "index": i,
                    "summary": e.summary,
                    "tags": e.tags,
                    "importance": e.importance,
                    "has_embedding": bool(e.embedding),
                }
                for i, e in enumerate(memory.entries)
            ],
        }

    @app.post("/api/debug/memory")
    async def add_debug_memory(body: dict[str, Any]) -> dict[str, Any]:
        _require_debug()
        summary = str(body.get("summary", "")).strip()
        if not summary:
            raise HTTPException(status_code=400, detail="summary is required")
        tags = body.get("tags") or []
        importance = int(body.get("importance", 3))
        entry = memory.add_memory(summary=summary, tags=tags, importance=importance)
        await asyncio.to_thread(memory.save)
        return {"added": entry.summary, "count": len(memory.entries)}

    @app.delete("/api/debug/memory/{index}")
    async def delete_debug_memory(index: int) -> dict[str, Any]:
        _require_debug()
        if index < 0 or index >= len(memory.entries):
            raise HTTPException(status_code=404, detail="Memory index out of range")
        removed_summary = memory.entries[index].summary
        memory.delete_entry(index)
        await asyncio.to_thread(memory.save)
        return {"deleted": removed_summary, "count": len(memory.entries)}

    @app.get("/api/debug/viewers")
    async def get_debug_viewers() -> dict[str, Any]:
        _require_debug()
        sorted_viewers = sorted(
            cast.viewers.values(),
            key=lambda v: (v.tier.value, -v.loyalty, -v.messages_seen),
        )
        return {
            "tier_counts": cast.tier_counts(),
            "viewers": [
                {
                    "username": v.username,
                    "tier": v.tier.value,
                    "archetype": v.archetype.value,
                    "loyalty": v.loyalty,
                    "messages_seen": v.messages_seen,
                    "streamer_replies": v.streamer_replies,
                    "total_donated": v.total_donated,
                    "personal_notes": v.personal_notes,
                }
                for v in sorted_viewers[:100]
            ],
        }

    @app.delete("/api/debug/viewers/{username}")
    async def delete_debug_viewer(username: str) -> dict[str, Any]:
        _require_debug()
        if username not in cast.viewers:
            raise HTTPException(status_code=404, detail="Viewer not found")
        cast.viewers.pop(username)
        await asyncio.to_thread(cast.save)
        return {"deleted": username}

    @app.websocket("/ws")
    async def websocket_endpoint(ws: WebSocket) -> None:
        await ws_mgr.connect(ws)
        try:
            await ws.send_json({"type": "state_update", "payload": state.to_ws_payload()})
            await ws.send_json({"type": "layout_update", "payload": config.widget_layout.model_dump()})
            if progression is not None:
                await ws.send_json({"type": "progression_update", "payload": progression.to_payload()})
            if overlay_ctrl is not None:
                await ws.send_json({"type": "overlay_mode", "payload": overlay_ctrl.mode_payload()})
            if state.active_poll is not None:
                await ws.send_json({"type": "poll_update", "payload": state.active_poll.to_dict()})
            await ws.send_json(
                {
                    "type": "stt_status",
                    "payload": {
                        "state": getattr(engine.stt, "load_state", "unloaded"),
                        "model": getattr(engine.stt, "local_whisper_model", config.local_whisper_model),
                    },
                }
            )
            turn_installed = await asyncio.to_thread(turn_mgr.is_installed)
            await ws.send_json(
                {
                    "type": "turn_status",
                    "payload": {
                        "enabled": bool(config.smart_turn_enabled),
                        "installed": turn_installed or bool(engine.turn_detector.status_dict().get("installed")),
                        "detector": engine.turn_detector.status_dict(),
                    },
                }
            )
            while True:
                await ws.receive_text()
        except (WebSocketDisconnect, Exception):
            pass
        finally:
            ws_mgr.disconnect(ws)

    return app
