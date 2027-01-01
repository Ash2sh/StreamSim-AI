from __future__ import annotations

import json
import subprocess
from pathlib import Path
from unittest.mock import MagicMock

from fastapi.testclient import TestClient

from config import AppConfig
from core.cast import CastManager
from core.engine import StreamEngine
from core.event_bus import EventBus
from core.features.challenges import ChallengesFeature
from core.features.donations import DonationsFeature
from core.features.echo_burst import EchoBurstFeature
from core.features.registry import FeatureRegistry
from core.memory import StreamMemory
from core.pacing import HypePacer
from core.state import StreamState
from core.ws_server import create_app


def _make_test_app(tmp_data_dir: Path, debug_mode: bool = False):
    cfg = AppConfig(debug_mode=debug_mode)
    bus = EventBus()
    state = StreamState()
    cast = CastManager(bus=bus)
    mem = StreamMemory()
    reg = FeatureRegistry()
    reg.register(EchoBurstFeature())
    reg.register(DonationsFeature(cooldown_sec=20.0))
    reg.register(ChallengesFeature())
    pacer = HypePacer(bus=bus, state=state)
    media_queue = MagicMock()
    media_queue.sfx_volume = cfg.sfx_volume
    media_queue.tts_volume = cfg.tts_volume
    engine = StreamEngine(config=cfg, state=state, cast=cast, memory=mem, registry=reg, bus=bus, client=MagicMock())
    return create_app(
        config=cfg,
        state=state,
        cast=cast,
        memory=mem,
        registry=reg,
        bus=bus,
        engine=engine,
        pacer=pacer,
        media_queue=media_queue,
    )


def test_api_config_devices_and_stream_controls(tmp_data_dir: Path) -> None:
    app = _make_test_app(tmp_data_dir, debug_mode=False)
    client = TestClient(app)

    r = client.get("/api/config")
    assert r.status_code == 200
    assert r.json()["debug_mode"] is False

    r2 = client.post("/api/config", json={"demo_mode": True, "sfx_volume": 0.5})
    assert r2.status_code == 200
    assert r2.json()["demo_mode"] is True

    r_dev = client.get("/api/devices")
    assert r_dev.status_code == 200
    assert "microphones" in r_dev.json()
    assert "monitors" in r_dev.json()

    assert client.post("/api/stream/start").status_code == 200
    assert client.post("/api/stream/reset-context").status_code == 200
    assert client.post("/api/stream/stop").status_code == 200


def test_debug_endpoints_return_403_when_debug_mode_false(tmp_data_dir: Path) -> None:
    app = _make_test_app(tmp_data_dir, debug_mode=False)
    client = TestClient(app)

    assert client.get("/api/metrics").status_code == 403
    for ev in ("donation", "mega_donation", "hype_spike", "challenge", "chat_burst"):
        assert client.post(f"/api/test/{ev}").status_code == 403


def test_debug_endpoints_return_200_when_debug_mode_true(tmp_data_dir: Path) -> None:
    app = _make_test_app(tmp_data_dir, debug_mode=True)
    client = TestClient(app)

    r = client.get("/api/metrics")
    assert r.status_code == 200
    data = r.json()
    assert "rss_mb" in data
    assert "viewer_tiers" in data
    assert "loaded_features" in data

    for ev in ("donation", "mega_donation", "hype_spike", "challenge", "chat_burst"):
        assert client.post(f"/api/test/{ev}").status_code == 200
    # Second consecutive donation test must bypass 20s cooldown
    assert client.post("/api/test/donation").status_code == 200


def test_config_post_hot_reloads_subsystems(tmp_data_dir: Path) -> None:
    app = _make_test_app(tmp_data_dir, debug_mode=False)
    client = TestClient(app)
    r = client.post(
        "/api/config",
        json={
            "api_key": "live-key-123",
            "sfx_volume": 0.35,
            "tts_volume": 0.45,
            "chat_chaos": 0.9,
            "hotkeys": {"edit_mode": "ctrl+alt+e"},
        },
    )
    assert r.status_code == 200
    data = r.json()
    assert data["api_key"] == "live-key-123"
    assert data["sfx_volume"] == 0.35
    assert data["hotkeys"]["edit_mode"] == "ctrl+alt+e"


def test_overlay_and_dashboard_ui_contracts(tmp_data_dir: Path) -> None:
    app = _make_test_app(tmp_data_dir, debug_mode=False)
    client = TestClient(app)

    r_ov = client.get("/overlay")
    assert r_ov.status_code == 200
    assert "chat-feed" in r_ov.text
    overlay_js = client.get("/overlay.js").text
    assert "OverlayWidgets" in overlay_js
    assert "emotes_manifest.json" in overlay_js

    css_text = client.get("/overlay.css").text
    assert "backdrop-filter" not in css_text.lower()
    assert len(css_text) > 100

    r_dash = client.get("/dashboard")
    assert r_dash.status_code == 200
    assert "/dashboard.css" in r_dash.text
    assert "/dashboard.js" in r_dash.text
    assert "<style" not in r_dash.text.lower()
    assert "Headphones" in r_dash.text
    assert "Ctrl+Alt+E" in r_dash.text or "hotkeys" in r_dash.text
    assert "debug_mode" in r_dash.text

    r_dash_css = client.get("/dashboard.css")
    assert r_dash_css.status_code == 200
    assert "text/css" in r_dash_css.headers.get("content-type", "")
    assert "--bg-canvas" in r_dash_css.text
    assert "--accent" in r_dash_css.text
    assert "tabular-nums" in r_dash_css.text
    assert "backdrop-filter" not in r_dash_css.text.lower()

    r_dash_js = client.get("/dashboard.js")
    assert r_dash_js.status_code == 200
    assert "javascript" in r_dash_js.headers.get("content-type", "")
    assert "/api/metrics" in r_dash_js.text
    assert "wsReconnectDelay" in r_dash_js.text
    assert "saveSettings" in r_dash_js.text

    chat_js = (Path(__file__).resolve().parent.parent / "overlay" / "web" / "widgets" / "chat.js").read_text(encoding="utf-8")
    assert "40" in chat_js
    assert "getEmotes" in chat_js


def test_overlay_layout_api_and_transparent_css(tmp_data_dir: Path) -> None:
    app = _make_test_app(tmp_data_dir, debug_mode=False)
    client = TestClient(app)

    r_get = client.get("/api/overlay/layout")
    assert r_get.status_code == 200
    layout = r_get.json()
    for key in ("chat", "donation", "challenge", "stats"):
        assert key in layout

    r_post = client.post(
        "/api/overlay/layout",
        json={"chat": {"left_pct": 72.0, "top_pct": 30.0, "width": 420, "height": 520}},
    )
    assert r_post.status_code == 200
    assert r_post.json()["chat"]["left_pct"] == 72.0

    r_edit = client.post("/api/overlay/edit-mode", json={"edit_mode": True})
    assert r_edit.status_code == 200
    assert "edit_mode" in r_edit.json()

    css_text = client.get("/overlay.css").text
    assert "backdrop-filter" not in css_text.lower()
    assert "text-shadow" in css_text.lower()
    assert "resize-handle" in css_text
    assert "background: transparent" in css_text


def test_extended_debug_memory_state_viewer_endpoints_and_gating(tmp_data_dir: Path) -> None:
    # 1. debug_mode=False -> 403 on all /api/debug/* endpoints
    app_closed = _make_test_app(tmp_data_dir, debug_mode=False)
    c_closed = TestClient(app_closed)
    assert c_closed.get("/api/debug/state").status_code == 403
    assert c_closed.get("/api/debug/memory").status_code == 403
    assert c_closed.post("/api/debug/memory", json={"summary": "x"}).status_code == 403
    assert c_closed.delete("/api/debug/memory/0").status_code == 403
    assert c_closed.get("/api/debug/viewers").status_code == 403
    assert c_closed.delete("/api/debug/viewers/foo").status_code == 403

    # Consumer audio level & stream context endpoints always work
    r_lvl = c_closed.get("/api/audio/level")
    assert r_lvl.status_code == 200
    lvl_json = r_lvl.json()
    assert "threshold" in lvl_json
    assert "base_threshold" in lvl_json
    assert "noise_floor" in lvl_json
    assert "adaptive_vad" in lvl_json
    r_ctx = c_closed.post("/api/stream/context", json={"category": "Hollow Knight", "topic": "Pantheon 5", "vibe": "tryhard"})
    assert r_ctx.status_code == 200
    assert r_ctx.json()["stream_context"]["category"] == "Hollow Knight"

    # 2. debug_mode=True -> 200 on all /api/debug/* endpoints
    app_open = _make_test_app(tmp_data_dir, debug_mode=True)
    c_open = TestClient(app_open)
    r_dbg_state = c_open.get("/api/debug/state")
    assert r_dbg_state.status_code == 200
    dbg_json = r_dbg_state.json()
    assert isinstance(dbg_json.get("stt_log"), list)
    assert "visual_focus" not in dbg_json
    assert "llm_status" in dbg_json
    assert "timeout_sec" in dbg_json["llm_status"]
    assert "last_error" in dbg_json["llm_status"]
    assert "last_timed_out" in dbg_json["llm_status"]
    r_add = c_open.post("/api/debug/memory", json={"summary": "Test memory item", "tags": ["test"], "importance": 4})
    assert r_add.status_code == 200
    assert len(c_open.get("/api/debug/memory").json()["entries"]) == 1
    assert c_open.delete("/api/debug/memory/0").status_code == 200
    assert len(c_open.get("/api/debug/memory").json()["entries"]) == 0
    assert len(c_open.get("/api/debug/viewers").json()["viewers"]) >= 5

    dash = c_open.get("/dashboard").text
    assert "stt_mode" in dash
    assert "tts_voice" in dash
    assert "chat_language" in dash
    assert "include_streamers" in dash
    dash_js = c_open.get("/dashboard.js").text
    assert "/api/debug/memory" in dash_js
    assert "/api/debug/state" in dash_js


def test_safe_data_reset_and_prompts_and_progression_endpoints(tmp_data_dir: Path) -> None:
    app = _make_test_app(tmp_data_dir, debug_mode=False)
    c = TestClient(app)

    # Progression & live controls work when debug_mode=False (no psutil leaked)
    r_prog = c.get("/api/progression")
    assert r_prog.status_code == 200
    assert "rank" in r_prog.json()
    assert c.post("/api/stream/mic-mute").status_code == 200
    assert c.post("/api/challenge/complete").status_code == 200
    assert c.post("/api/challenge/fail").status_code == 200

    # Prompt defaults & reset
    r_def = c.get("/api/prompts/defaults")
    assert r_def.status_code == 200
    assert "core_realism" in r_def.json()
    assert c.post("/api/prompts/reset").status_code == 200

    # Safe reset requires confirm=True and preserves config.api_key
    c.post("/api/config", json={"api_key": "keep-my-key", "streamer_name": "NovaLive"})
    assert c.post("/api/data/reset", json={"confirm": False, "reset_memory": True}).status_code == 400
    r_rst = c.post(
        "/api/data/reset",
        json={"confirm": True, "reset_memory": True, "reset_viewers": True, "reset_progression": True},
    )
    assert r_rst.status_code == 200
    assert c.get("/api/config").json()["api_key"] == "keep-my-key"

    # Dashboard UI contracts: 4 tabs, streamer profile, prompt overrides, Set Default
    dash = c.get("/dashboard").text
    dash_js = c.get("/dashboard.js").text
    assert "streamer_name" in dash
    assert "streamer_bio" in dash
    assert "family_friendly" in dash
    assert "has_camera" in dash
    assert "stt-install-btn" in dash
    assert "stt-loading-banner" in dash
    assert "stt_model_not_installed" in dash_js
    assert "system_audio_enabled" in dash
    assert "Set Default" in dash
    assert ">128<" not in dash
    ov = c.get("/overlay").text
    assert ">128<" not in ov
    assert "tab-live" in dash and "tab-progression" in dash and "tab-settings" in dash and "settings-advanced" in dash

    # Verify debug test triggers do not use legacy hardcoded handles
    ws_src = (Path(__file__).resolve().parent.parent / "core" / "ws_server.py").read_text(encoding="utf-8")
    assert "GigaWhale42" not in ws_src
    assert "kaizer_mod" not in ws_src


def test_exclude_overlay_from_capture_and_vad_silence_config_and_dashboard(tmp_data_dir: Path) -> None:
    cfg = AppConfig(debug_mode=False)
    assert cfg.exclude_overlay_from_capture is True

    bus = EventBus()
    state = StreamState()
    cast = CastManager(bus=bus)
    mem = StreamMemory()
    reg = FeatureRegistry()
    pacer = HypePacer(bus=bus, state=state)
    overlay_ctrl = MagicMock()
    overlay_ctrl.mode_payload.return_value = {"edit_mode": False, "visible": True, "scale": 1.0, "opacity": 0.95}
    engine = StreamEngine(config=cfg, state=state, cast=cast, memory=mem, registry=reg, bus=bus, client=MagicMock())
    app = create_app(
        config=cfg,
        state=state,
        cast=cast,
        memory=mem,
        registry=reg,
        bus=bus,
        engine=engine,
        overlay_ctrl=overlay_ctrl,
        pacer=pacer,
        media_queue=MagicMock(),
    )
    c = TestClient(app)

    r = c.post(
        "/api/config",
        json={
            "exclude_overlay_from_capture": False,
            "vad_silence_sec": 0.4,
            "capture_resolution": "1600x900",
            "capture_jpeg_quality": 85,
            "vad_adaptive": False,
            "stt_language": "auto",
            "llm_timeout_sec": 45.0,
            "vision_detail": "auto",
        },
    )
    assert r.status_code == 200
    assert r.json()["exclude_overlay_from_capture"] is False
    assert r.json()["vad_silence_sec"] == 0.4
    assert r.json()["capture_resolution"] == "1600x900"
    assert r.json()["capture_jpeg_quality"] == 85
    assert r.json()["vad_adaptive"] is False
    assert r.json()["stt_language"] == "auto"
    assert r.json()["llm_timeout_sec"] == 45.0
    assert r.json()["vision_detail"] == "auto"
    overlay_ctrl.set_exclude_from_capture.assert_called_with(False)

    dash = c.get("/dashboard").text
    assert "exclude_overlay_from_capture" in dash
    assert "vad_silence_sec" in dash
    assert "capture_resolution" in dash
    assert "capture_jpeg_quality" in dash
    assert "vad_adaptive" in dash
    assert 'id="llm_timeout_sec"' in dash
    assert 'id="vision_detail"' in dash
    assert 'value="auto"' in dash
    assert 'value="large-v3-turbo"' in dash
    assert 'value="medium"' in dash
    assert 'value="small"' in dash
    assert 'value="base"' in dash
    assert 'id="vad_threshold" type="range" min="0.0005"' in dash
    assert "stt-log-list" in dash
    assert "mic-rms" in dash


def test_chat_widget_mention_highlighting_xss_safety_and_emotes(tmp_data_dir: Path) -> None:
    root = Path(__file__).resolve().parent.parent
    css_text = (root / "overlay" / "web" / "overlay.css").read_text(encoding="utf-8")
    assert ".chat-mention" in css_text
    assert "backdrop-filter" not in css_text.lower()

    chat_js_path = (root / "overlay" / "web" / "widgets" / "chat.js").as_posix()
    node_script = f"""
const fs = require("fs");
const feed = {{
  children: [],
  appendChild(el) {{ this.children.push(el); }},
  removeChild(el) {{
    const idx = this.children.indexOf(el);
    if (idx >= 0) this.children.splice(idx, 1);
  }},
  get firstElementChild() {{ return this.children[0] || null; }},
}};
global.document = {{
  getElementById(id) {{ return id === "chat-feed" ? feed : null; }},
  createElement(tag) {{ return {{ tag, className: "", innerHTML: "" }}; }},
}};
let handler = null;
global.window = {{
  OverlayWidgets: {{
    register(name, fn) {{ if (name === "chat_message") handler = fn; }},
    getEmotes() {{ return {{ KEKW: "/assets/emotes/KEKW.webp" }}; }},
    escapeHtml(str) {{
      return String(str)
        .replace(/&/g, "&amp;")
        .replace(/</g, "&lt;")
        .replace(/>/g, "&gt;")
        .replace(/"/g, "&quot;")
        .replace(/'/g, "&#39;");
    }},
  }},
}};
eval(fs.readFileSync({json.dumps(chat_js_path)}, "utf8"));

handler({{ user: "dante_btw", color: "#FF4500", badges: ["sub"], text: "hello chat" }});
handler({{ user: "ariavibes", color: "#FF69B4", badges: [], text: "yo @dante_btw, nice call KEKW" }});
handler({{ user: "kaizer_mod", color: "#00AD03", badges: ["mod"], text: "welcome @brand_new_fan!" }});
handler({{
  user: "xss_troll",
  color: "red;background:url(javascript:alert(1))",
  badges: [],
  text: "@<script>alert(1)</script> <img src=x onerror=alert(1)> @ok_user",
}});
for (let i = 0; i < 50; i++) {{
  handler({{ user: "chatter_" + i, color: "#9147FF", badges: [], text: "msg " + i }});
}}
console.log(JSON.stringify({{
  knownHtml: feed.children[0] ? null : null,
  count: feed.children.length,
}}));
"""
    # Let's capture the 3 test rows before the 50-message cap loop overwrites them!
    node_script = node_script.replace(
        'for (let i = 0; i < 50; i++) {',
        'const saved = feed.children.slice(0, 4).map(c => c.innerHTML);\nfor (let i = 0; i < 50; i++) {',
    ).replace(
        'console.log(JSON.stringify({\n  knownHtml: feed.children[0] ? null : null,\n  count: feed.children.length,\n}));',
        'console.log(JSON.stringify({ saved, count: feed.children.length }));',
    )
    proc = subprocess.run(
        ["node", "-e", node_script],
        capture_output=True,
        text=True,
        check=True,
    )
    out = json.loads(proc.stdout)
    saved = out["saved"]
    assert out["count"] == 40

    known_html = saved[1]
    assert '<span class="chat-mention" style="color:#FF4500">@dante_btw</span>,' in known_html
    assert '<img class="chat-emote" src="/assets/emotes/KEKW.webp" alt="KEKW" title="KEKW" />' in known_html

    unknown_html = saved[2]
    assert '<span class="chat-mention">@brand_new_fan</span>!' in unknown_html

    xss_html = saved[3]
    assert "<script>" not in xss_html
    assert "onerror=" not in xss_html or "&lt;img" in xss_html
    assert "javascript:alert" not in xss_html
    assert "color:#9147FF" in xss_html
    assert '<span class="chat-mention">@ok_user</span>' in xss_html


def test_dashboard_html_escapes_dynamic_strings() -> None:
    root = Path(__file__).resolve().parent.parent
    dash_js = (root / "overlay" / "web" / "dashboard.js").read_text(encoding="utf-8")
    assert "function escapeHtml" in dash_js

    # Verify escapeHtml is used across dynamic renderers
    for fn_marker, expected_calls in [
        ("async function loadAll()", ["escapeHtml(m.name)", "escapeHtml(m.index)"]),
        ("function renderProgression(p)", ["escapeHtml(a.title)", "escapeHtml(a.desc)", "escapeHtml(g.title)", "escapeHtml(it.text)", "escapeHtml(it.kind)"]),
        ("function renderRecap(r)", ["escapeHtml(r.top_donor"]),
        ("async function refreshDebugState()", ["escapeHtml(item.timestamp)", "escapeHtml(item.mode)", "escapeHtml(item.text)", "escapeHtml(item.error)"]),
        ("async function refreshDebugMemory()", ["escapeHtml(e.summary)", "escapeHtml((e.tags"]),
        ("async function refreshMemories()", ["escapeHtml(e.summary", "escapeHtml((e.keywords"]),
    ]:
        assert fn_marker in dash_js
        section = dash_js.split(fn_marker, 1)[1].split("\n}", 1)[0]
        for expected in expected_calls:
            assert expected in section, f"Missing {expected} inside {fn_marker}"

    # Behavioral XSS check via Node on dashboard.js
    xss = '<img src=x onerror=alert(1)>"\'&'
    node_script = f"""
const elements = new Map();
function makeEl(id) {{
  const el = {{ id, innerHTML: "", textContent: "", value: "", checked: false, style: {{}}, classList: {{ toggle() {{}}, add() {{}}, remove() {{}} }}, options: [], appendChild() {{}}, addEventListener() {{}}, setAttribute() {{}}, removeAttribute() {{}} }};
  elements.set(id, el);
  return el;
}}
global.location = {{ origin: "http://127.0.0.1:8765", protocol: "http:", host: "127.0.0.1:8765" }};
global.window = {{ addEventListener() {{}} }};
global.document = {{
  getElementById(id) {{ return elements.get(id) || makeEl(id); }},
  querySelectorAll() {{ return []; }},
  querySelector() {{ return null; }},
  addEventListener() {{}},
  createElement() {{ return {{ value: "", textContent: "" }}; }},
}};
const payloads = {{
  "/api/config": {{ debug_mode: false, monitor_index: 1, prompt_overrides: {{}} }},
  "/api/devices": {{ monitors: [{{ index: 1, name: {json.dumps(xss)} }}], microphones: [{{ index: 2, name: {json.dumps(xss)} }}] }},
  "/api/prompts/defaults": {{}},
  "/api/progression": {{
    level: 1, level_xp: 0, level_xp_next: 100, xp: 0, total_streams: 1,
    peak_viewers_all_time: 10, total_donations_usd: 0, challenge_streak: 0, best_challenge_streak: 0,
    rank: {{ name: "New", perk: "None", viewer_ceiling: 100 }},
    unlocked_achievements: [],
    achievements_catalog: [{{ id: "a1", title: {json.dumps(xss)}, desc: {json.dumps(xss)} }}],
    session_goals: [{{ title: {json.dumps(xss)}, xp: 10, current: 0, target: 1, done: false }}],
    activity_feed: [{{ text: {json.dumps(xss)}, kind: {json.dumps(xss)} }}],
  }},
  "/api/debug/state": {{
    stt_log: [{{ timestamp: {json.dumps(xss)}, mode: {json.dumps(xss)}, duration_sec: 1, latency_ms: 2, text: {json.dumps(xss)}, error: {json.dumps(xss)} }}],
  }},
  "/api/debug/memory": {{
    entries: [{{ index: 0, importance: 5, summary: {json.dumps(xss)}, tags: [{json.dumps(xss)}] }}],
  }},
  "/api/memories": {{
    entries: [{{ index: 0, summary: {json.dumps(xss)}, keywords: [{json.dumps(xss)}], cooldown_sec: 180 }}],
  }},
}};
global.fetch = async (url) => ({{ ok: true, json: async () => payloads[url] }});
eval({json.dumps(dash_js)});
(async () => {{
  await loadAll();
  renderRecap({{ xp_gained: 10, peak_viewers: 50, donations_total: 5, top_donor: {json.dumps(xss)}, challenges_won: 1, challenges_failed: 0, new_regulars: 1 }});
  await refreshDebugState();
  await refreshDebugMemory();
  await refreshMemories();
  const ids = ["monitor_index", "mic_device", "achievements-grid", "goals-list", "activity-feed", "recap-grid", "stt-log-list", "memory-list", "memories-list"];
  const out = {{}};
  for (const id of ids) out[id] = elements.get(id).innerHTML;
  console.log(JSON.stringify(out));
}})();
"""
    proc = subprocess.run(["node", "-"], input=node_script, capture_output=True, text=True, check=True)
    rendered = json.loads(proc.stdout)
    for k, html in rendered.items():
        assert "<img src=x" not in html, f"Unescaped HTML in {k}: {html}"
        assert "&lt;img src=x onerror=alert(1)&gt;" in html, f"Expected escaped payload in {k}: {html}"


def test_chat_js_case_sensitive_emotes_and_chat_delete() -> None:
    import shutil
    node = shutil.which("node")
    if not node:
        pytest.skip("Node.js not installed")

    chat_js_path = Path(__file__).resolve().parent.parent / "overlay" / "web" / "widgets" / "chat.js"
    chat_js = chat_js_path.read_text(encoding="utf-8")

    harness = f"""
const handlers = new Map();
const feedChildren = [];
const feed = {{
  children: feedChildren,
  get firstElementChild() {{ return feedChildren[0] || null; }},
  appendChild(el) {{ feedChildren.push(el); }},
  removeChild(el) {{ const idx = feedChildren.indexOf(el); if (idx >= 0) feedChildren.splice(idx, 1); }},
  querySelector(sel) {{
    const m = /^\\[data-msg-id="([^"]+)"\\]$/.exec(sel);
    if (!m) return null;
    return feedChildren.find(c => c.dataset && c.dataset.msgId === m[1]) || null;
  }},
}};
global.window = {{
  OverlayWidgets: {{
    register(name, fn) {{ handlers.set(name, fn); }},
    getEmotes() {{ return {{ KEKW: "/assets/emotes/KEKW.webp" }}; }},
    escapeHtml(s) {{
      return String(s).replace(/&/g,"&amp;").replace(/</g,"&lt;").replace(/>/g,"&gt;").replace(/"/g,"&quot;").replace(/'/g,"&#39;");
    }},
  }},
}};
global.document = {{
  getElementById(id) {{ return id === "chat-feed" ? feed : null; }},
  createElement() {{
    const el = {{
      className: "",
      dataset: {{}},
      innerHTML: "",
      querySelector(cls) {{
        if (cls === ".chat-text") {{
          return {{
            set innerHTML(v) {{ el._deletedHtml = v; }},
          }};
        }}
        return null;
      }},
    }};
    return el;
  }},
}};
{chat_js}
const chatHandler = handlers.get("chat_message");
const delHandler = handlers.get("chat_delete");
chatHandler({{ msg_id: "m1", user: "u1", color: "#fff", badges: [], text: "KEKW vs kekw" }});
delHandler({{ msg_id: "m1" }});
console.log(JSON.stringify({{ html: feedChildren[0].innerHTML, deletedHtml: feedChildren[0]._deletedHtml }}));
"""
    res = subprocess.run([node, "-e", harness], capture_output=True, text=True, check=True)
    out = json.loads(res.stdout.strip())
    assert '<img class="chat-emote" src="/assets/emotes/KEKW.webp"' in out["html"]
    assert "vs kekw" in out["html"]
    assert "chat-deleted" in out["deletedHtml"]
    assert "&lt;message deleted&gt;" in out["deletedHtml"]


def test_overlay_and_dashboard_ws_use_exponential_backoff() -> None:
    root = Path(__file__).resolve().parent.parent
    overlay_js = (root / "overlay" / "web" / "overlay.js").read_text(encoding="utf-8")
    dash_js = (root / "overlay" / "web" / "dashboard.js").read_text(encoding="utf-8")

    for src in (overlay_js, dash_js):
        assert "wsReconnectDelay" in src
        assert "onopen" in src
        assert "30000" in src
    assert "/api/emotes" in overlay_js


def test_dashboard_modular_structure_and_settings_subcategories(tmp_data_dir: Path) -> None:
    app = _make_test_app(tmp_data_dir, debug_mode=False)
    client = TestClient(app)

    r_html = client.get("/dashboard")
    r_css = client.get("/dashboard.css")
    r_js = client.get("/dashboard.js")
    assert r_html.status_code == 200
    assert r_css.status_code == 200
    assert r_js.status_code == 200
    assert "text/css" in r_css.headers.get("content-type", "")
    assert "javascript" in r_js.headers.get("content-type", "")

    html = r_html.text
    assert "<style" not in html.lower()
    # Ensure no inline <script> code block (external src="/dashboard.js" only)
    import re
    inline_scripts = [
        m for m in re.finditer(r"<script\b([^>]*)>([\s\S]*?)</script>", html, flags=re.IGNORECASE)
        if m.group(2).strip()
    ]
    assert inline_scripts == [], f"Unexpected inline script blocks: {inline_scripts}"

    for pane_id in ("settings-channel", "settings-ai-voice", "settings-audio", "settings-capture", "settings-hotkeys", "settings-advanced"):
        assert pane_id in html
    assert 'data-tab="live"' in html
    assert 'data-tab="progression"' in html
    assert 'data-tab="settings"' in html
    assert 'data-tab="advanced"' not in html
    assert "subnav-divider" in html
    assert html.index('id="api_base_url"') < html.index('id="api_key"')
    assert "live-readiness-pill" in html
    assert "live-mic-fill" in html
    assert "live-mic-rms" not in html
    assert 'id="studio-more-menu" popover' in html
    assert "ws-disconnect-banner" in html
    assert "disclosure-drawer" in html
    assert "dirty-bar" in html

    # Node behavioral check: live/offline button visibility, readiness pill, dirty bar & discardSettings()
    dash_js = r_js.text
    node_script = f"""
const elements = new Map();
function makeClassList(initial = []) {{
  const set = new Set(initial);
  return {{
    add(c) {{ set.add(c); }},
    remove(c) {{ set.delete(c); }},
    toggle(c, force) {{
      if (force === undefined) {{ if (set.has(c)) set.delete(c); else set.add(c); }}
      else if (force) set.add(c);
      else set.delete(c);
    }},
    contains(c) {{ return set.has(c); }},
  }};
}}
function makeEl(id, initialClasses = []) {{
  const el = {{
    id,
    innerHTML: "",
    textContent: "",
    value: "",
    checked: false,
    style: {{}},
    classList: makeClassList(initialClasses),
    options: [],
    appendChild() {{}},
    addEventListener() {{}},
    setAttribute() {{}},
    removeAttribute() {{}},
    focus() {{}},
  }};
  elements.set(id, el);
  return el;
}}
makeEl("btn-stop", ["hidden"]);
makeEl("dirty-bar", ["hidden"]);
global.location = {{ origin: "http://127.0.0.1:8765", protocol: "http:", host: "127.0.0.1:8765" }};
global.window = {{ addEventListener() {{}} }};
global.document = {{
  getElementById(id) {{ return elements.get(id) || makeEl(id); }},
  querySelectorAll() {{ return []; }},
  querySelector() {{ return null; }},
  addEventListener() {{}},
  createElement() {{ return {{ value: "", textContent: "" }}; }},
}};
const payloads = {{
  "/api/config": {{ debug_mode: false, monitor_index: 1, streamer_name: "InitName", prompt_overrides: {{}} }},
  "/api/devices": {{ monitors: [{{ index: 1, name: "Main" }}], microphones: [] }},
  "/api/prompts/defaults": {{}},
  "/api/progression": {{
    level: 1, level_xp: 0, level_xp_next: 100, xp: 0, total_streams: 0,
    peak_viewers_all_time: 0, total_donations_usd: 0, challenge_streak: 0, best_challenge_streak: 0,
    rank: {{ name: "New", perk: "None", viewer_ceiling: 100 }},
    unlocked_achievements: [], achievements_catalog: [], session_goals: [], activity_feed: [],
  }},
}};
global.fetch = async (url) => ({{ ok: true, json: async () => payloads[url] || {{}} }});
eval({json.dumps(dash_js)});
(async () => {{
  await loadAll();
  updateStreamControlsUI(false, false);
  const offlineStartHidden = elements.get("btn-start").classList.contains("hidden");
  const offlineStopHidden = elements.get("btn-stop").classList.contains("hidden");

  elements.get("demo_mode").checked = false;
  elements.get("api_key").value = "";
  elements.get("api_base_url").value = "https://api.openai.com/v1";
  updateReadinessUI();
  const missingKeyHtml = elements.get("live-readiness-pill").innerHTML;

  elements.get("demo_mode").checked = true;
  updateReadinessUI();
  const demoReadyHtml = elements.get("live-readiness-pill").innerHTML;

  elements.get("demo_mode").checked = false;
  elements.get("api_key").value = "sk-test";
  updateReadinessUI();
  const liveReadyHtml = elements.get("live-readiness-pill").innerHTML;

  updateStreamControlsUI(true, false);
  const liveStartHidden = elements.get("btn-start").classList.contains("hidden");
  const liveStopHidden = elements.get("btn-stop").classList.contains("hidden");

  elements.get("streamer_name").value = "ModifiedName";
  checkDirty();
  const dirtyVisible = !elements.get("dirty-bar").classList.contains("hidden");

  discardSettings();
  const restoredVal = elements.get("streamer_name").value;
  const dirtyHiddenAfterDiscard = elements.get("dirty-bar").classList.contains("hidden");

  console.log(JSON.stringify({{
    offlineStartHidden,
    offlineStopHidden,
    liveStartHidden,
    liveStopHidden,
    dirtyVisible,
    restoredVal,
    dirtyHiddenAfterDiscard,
    missingKeyHtml,
    demoReadyHtml,
    liveReadyHtml,
  }}));
}})();
"""
    proc = subprocess.run(["node", "-"], input=node_script, capture_output=True, text=True, check=True)
    out = json.loads(proc.stdout)
    assert "Add API key" in out["missingKeyHtml"]
    assert "Demo mode ready" in out["demoReadyHtml"]
    assert "Ready to go live" in out["liveReadyHtml"]
    assert out["offlineStartHidden"] is False
    assert out["offlineStopHidden"] is True
    assert out["liveStartHidden"] is True
    assert out["liveStopHidden"] is False
    assert out["dirtyVisible"] is True
    assert out["restoredVal"] == "InitName"
    assert out["dirtyHiddenAfterDiscard"] is True


def test_chat_visuals_reply_header_zerowidth_paint_action_and_40_node_cap(tmp_data_dir: Path) -> None:
    import shutil
    node = shutil.which("node")
    if not node:
        pytest.skip("node not installed")

    chat_js = (Path(__file__).resolve().parent.parent / "overlay" / "web" / "widgets" / "chat.js").read_text(
        encoding="utf-8"
    )
    script = """
const handlers = new Map();
const feedChildren = [];
const feed = {
  children: feedChildren,
  get firstElementChild() { return feedChildren[0] || null; },
  appendChild(el) { feedChildren.push(el); },
  removeChild(el) { const idx = feedChildren.indexOf(el); if (idx >= 0) feedChildren.splice(idx, 1); },
};
global.window = {
  OverlayWidgets: {
    register(name, fn) { handlers.set(name, fn); },
    getEmotes() {
      return {
        KEKW: "/assets/emotes/KEKW.webp",
        cvHazmat: "/assets/emotes/cvHazmat.webp",
        WAYTOODANK: "/assets/emotes/WAYTOODANK.webp",
      };
    },
    getZeroWidthEmotes() {
      return new Set(["cvHazmat"]);
    },
    escapeHtml(s) {
      return String(s).replace(/&/g,"&amp;").replace(/</g,"&lt;").replace(/>/g,"&gt;").replace(/"/g,"&quot;").replace(/'/g,"&#39;");
    },
  },
};
global.document = {
  getElementById(id) { return id === "chat-feed" ? feed : null; },
  createElement() { return { className: "", dataset: {}, innerHTML: "" }; },
};
""" + chat_js + """
const chatHandler = handlers.get("chat_message");
chatHandler({ msg_id: "a1", user: "Alice", color: "#ff69b4", badges: [], text: "nice boss fight", name_paint: "sunset" });
chatHandler({ msg_id: "b1", user: "Bob", color: "#1e90ff", badges: [], text: "@Alice agreed 100%!" });
chatHandler({ msg_id: "c1", user: "Carol", color: "#00ff7f", badges: [], text: "KEKW cvHazmat" });
chatHandler({ msg_id: "c2", user: "CasingUser", color: "#ff4500", badges: [], text: "WayToodank vs kekw holy" });
chatHandler({ msg_id: "d1", user: "Dave", color: "#daa520", badges: [], text: "/me waves at chat" });
chatHandler({ msg_id: "e1", user: "Eve", color: "#fff", badges: [], text: "@GhostUser hello" });

const aliceHtml = feedChildren[0].innerHTML;
const bobHtml = feedChildren[1].innerHTML;
const carolHtml = feedChildren[2].innerHTML;
const casingHtml = feedChildren[3].innerHTML;
const daveEl = feedChildren[4];
const eveHtml = feedChildren[5].innerHTML;

for (let i = 0; i < 45; i++) {
  chatHandler({ msg_id: "x" + i, user: "U" + i, color: "#fff", badges: [], text: "msg " + i });
}

console.log(JSON.stringify({
  hasPaint: aliceHtml.includes("paint-sunset"),
  hasReplyHdr: bobHtml.includes("chat-reply-hdr") && bobHtml.includes("Replying to @Alice"),
  hasZeroWidthStack: carolHtml.includes("chat-emote-stack") && carolHtml.includes("chat-emote-zw"),
  casingEmoteMatched: casingHtml.includes('alt="WAYTOODANK"') && casingHtml.includes("vs kekw holy"),
  isActionClass: daveEl.className.includes("is-action"),
  actionStrippedPrefix: !daveEl.innerHTML.includes("/me "),
  unknownNoReplyHdr: !eveHtml.includes("chat-reply-hdr"),
  nodeCountAfter50: feedChildren.length,
}));
"""
    res = subprocess.run([node, "-"], input=script, capture_output=True, text=True, check=True)
    out = json.loads(res.stdout.strip())
    assert out == {
        "hasPaint": True,
        "hasReplyHdr": True,
        "hasZeroWidthStack": True,
        "casingEmoteMatched": True,
        "isActionClass": True,
        "actionStrippedPrefix": True,
        "unknownNoReplyHdr": True,
        "nodeCountAfter50": 40,
    }


def test_emotes_meta_endpoint(tmp_data_dir: Path) -> None:
    app = _make_test_app(tmp_data_dir, debug_mode=False)
    c = TestClient(app)
    r = c.get("/api/emotes/meta")
    assert r.status_code == 200
    data = r.json()
    assert "zero_width" in data
    assert "cvHazmat" in data["zero_width"]


def test_v150_version_and_dashboard_hygiene() -> None:
    import config

    assert config.APP_VERSION == "1.5.0"
    web_dir = Path(__file__).resolve().parent.parent / "overlay" / "web"
    dash_css = (web_dir / "dashboard.css").read_text(encoding="utf-8")
    dash_html = (web_dir / "dashboard.html").read_text(encoding="utf-8")
    for dead_sel in (".page-intro", ".pref-control-auto", ".status-dot.muted"):
        assert dead_sel not in dash_css
    assert "data-dirty-track" not in dash_html


def test_websocket_disconnect_cleans_up_active_clients(tmp_data_dir: Path, monkeypatch) -> None:
    from fastapi import WebSocketDisconnect
    from core.ws_server import ConnectionManager

    app = _make_test_app(tmp_data_dir, debug_mode=False)

    async def _boom_send(self, ws, data=None):
        raise WebSocketDisconnect(code=1006)

    # Simulate disconnect during initial burst by failing send_json on WebSocket
    from starlette.websockets import WebSocket

    orig_send_json = WebSocket.send_json

    async def _fail_second(self, data, mode="text"):
        if data.get("type") == "layout_update":
            raise WebSocketDisconnect(code=1006)
        return await orig_send_json(self, data, mode=mode)

    monkeypatch.setattr(WebSocket, "send_json", _fail_second)
    client = TestClient(app)
    with client.websocket_connect("/ws"):
        pass

    # Subsequent connection succeeds without stale dead sockets in ConnectionManager
    monkeypatch.setattr(WebSocket, "send_json", orig_send_json)
    with client.websocket_connect("/ws") as ws2:
        msg = ws2.receive_json()
        assert msg["type"] == "state_update"


