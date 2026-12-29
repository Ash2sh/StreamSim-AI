from __future__ import annotations

import logging
from typing import Any, Optional

import psutil
from fastapi import FastAPI, HTTPException, WebSocket, WebSocketDisconnect
from fastapi.responses import HTMLResponse
from fastapi.staticfiles import StaticFiles

from capture.audio import list_microphones
from config import AppConfig, HotkeyConfig, WidgetLayout, resource_path, save_config
from core.cast import CastManager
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
) -> FastAPI:
    app = FastAPI(title="StreamSim-AI", version="1.0.0")
    ws_mgr = ConnectionManager()

    async def _forward_ws(payload: dict[str, Any]) -> None:
        await ws_mgr.broadcast_json(payload)

    bus.subscribe("ws.broadcast", _forward_ws)

    web_dir = resource_path("overlay/web")
    assets_dir = web_dir / "assets"
    if assets_dir.exists():
        app.mount("/assets", StaticFiles(directory=str(assets_dir)), name="assets")
    widgets_dir = web_dir / "widgets"
    if widgets_dir.exists():
        app.mount("/widgets", StaticFiles(directory=str(widgets_dir)), name="widgets")

    @app.get("/overlay", response_class=HTMLResponse)
    async def get_overlay() -> HTMLResponse:
        p = web_dir / "overlay.html"
        if not p.exists():
            return HTMLResponse("<html><body>Overlay not built yet.</body></html>")
        return HTMLResponse(p.read_text(encoding="utf-8"))

    @app.get("/dashboard", response_class=HTMLResponse)
    async def get_dashboard() -> HTMLResponse:
        p = web_dir / "dashboard.html"
        if not p.exists():
            return HTMLResponse("<html><body>Dashboard not built yet.</body></html>")
        return HTMLResponse(p.read_text(encoding="utf-8"))

    @app.get("/overlay.css")
    async def get_overlay_css() -> HTMLResponse:
        p = web_dir / "overlay.css"
        content = p.read_text(encoding="utf-8") if p.exists() else ""
        return HTMLResponse(content, media_type="text/css")

    @app.get("/overlay.js")
    async def get_overlay_js() -> HTMLResponse:
        p = web_dir / "overlay.js"
        content = p.read_text(encoding="utf-8") if p.exists() else ""
        return HTMLResponse(content, media_type="application/javascript")

    @app.get("/api/config")
    async def get_config() -> dict[str, Any]:
        return config.model_dump()

    @app.post("/api/config")
    async def update_config(patch: dict[str, Any]) -> dict[str, Any]:
        prev_monitor = config.monitor_index
        merged = config.model_dump()
        for k, v in patch.items():
            if k in ("hotkeys", "overlay_geometry", "widget_layout") and isinstance(v, dict) and isinstance(merged.get(k), dict):
                merged[k].update(v)
            else:
                merged[k] = v
        updated = AppConfig.model_validate(merged)
        for field_name in AppConfig.model_fields:
            setattr(config, field_name, getattr(updated, field_name))
        save_config(config)

        # Hot-reload live subsystems
        engine.apply_config(config)
        if pacer is not None and hasattr(pacer, "set_chat_chaos"):
            pacer.set_chat_chaos(config.chat_chaos)
        if media_queue is not None:
            media_queue.sfx_volume = config.sfx_volume
            media_queue.tts_volume = config.tts_volume
        if hotkey_dispatcher is not None and hasattr(hotkey_dispatcher, "set_hotkeys"):
            hotkey_dispatcher.set_hotkeys(config.hotkeys)
        if overlay_ctrl is not None:
            if config.monitor_index != prev_monitor and hasattr(overlay_ctrl, "move_to_monitor"):
                overlay_ctrl.move_to_monitor(config.monitor_index)
            await bus.publish("ws.broadcast", {"type": "overlay_mode", "payload": overlay_ctrl.mode_payload()})

        await bus.publish("ws.broadcast", {"type": "state_update", "payload": state.to_ws_payload()})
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
        save_config(config)
        payload = config.widget_layout.model_dump()
        await bus.publish("ws.broadcast", {"type": "layout_update", "payload": payload})
        return payload

    @app.post("/api/overlay/layout/reset")
    async def reset_overlay_layout() -> dict[str, Any]:
        config.widget_layout = WidgetLayout()
        save_config(config)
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

    @app.get("/api/devices")
    async def get_devices() -> dict[str, Any]:
        monitors = engine.screen.list_monitors() if engine.screen else [{"index": 1, "name": "Primary Monitor"}]
        return {"microphones": list_microphones(), "monitors": monitors}

    @app.post("/api/stream/start")
    async def start_stream() -> dict[str, Any]:
        await engine.start()
        return {"is_live": state.is_live, "demo_mode": state.demo_mode}

    @app.post("/api/stream/stop")
    async def stop_stream() -> dict[str, Any]:
        await engine.stop()
        return {"is_live": state.is_live}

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
        if event == "donation":
            await registry.dispatch(
                [{"type": "donation", "_force": True, "user": "GigaWhale42", "amount": 15.0, "voice_style": "male_energetic", "text": "Test tier 2 donation!"}],
                state,
                bus,
            )
        elif event == "mega_donation":
            await registry.dispatch(
                [{"type": "donation", "_force": True, "user": "GigaWhale42", "amount": 100.0, "voice_style": "male_deep", "text": "MEGA WHALE INCOMING!"}],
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
                        {"user": "pixel_aria", "tier": "regular", "badges": ["vip", "sub"], "color": "#FF69B4", "text": "test chat burst catJAM", "is_echo": False},
                        {"user": "ModBot_Kai", "tier": "mod", "badges": ["mod", "founder"], "color": "#00AD03", "text": "debug mode active PogChamp", "is_echo": False},
                    ],
                    "hype": state.hype,
                },
            )
        else:
            raise HTTPException(status_code=404, detail=f"Unknown test event: {event}")
        return {"triggered": event}

    @app.websocket("/ws")
    async def websocket_endpoint(ws: WebSocket) -> None:
        await ws_mgr.connect(ws)
        await ws.send_json({"type": "state_update", "payload": state.to_ws_payload()})
        await ws.send_json({"type": "layout_update", "payload": config.widget_layout.model_dump()})
        if overlay_ctrl is not None:
            await ws.send_json({"type": "overlay_mode", "payload": overlay_ctrl.mode_payload()})
        try:
            while True:
                await ws.receive_text()
        except WebSocketDisconnect:
            ws_mgr.disconnect(ws)

    return app
