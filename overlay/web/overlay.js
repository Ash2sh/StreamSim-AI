window.OverlayWidgets = (() => {
  const handlers = new Map();
  let emotesManifest = {};
  let zeroWidthEmotes = new Set(["cvHazmat", "SoSnowy", "IceCold", "SantaHat", "RainTime", "CandyCane", "Mask"]);
  let currentLayout = {
    chat: { left_pct: 77.0, top_pct: 34.0, width: 400, height: 540 },
    donation: { left_pct: 34.0, top_pct: 56.0, width: 520, height: 260 },
    challenge: { left_pct: 35.0, top_pct: 3.0, width: 480, height: 78 },
    stats: { left_pct: 77.0, top_pct: 29.0, width: 400, height: 34 },
    poll: { left_pct: 77.0, top_pct: 14.0, width: 400, height: 140 },
  };

  function register(eventType, handler) {
    handlers.set(eventType, handler);
  }

  function getEmotes() {
    return emotesManifest;
  }

  function getZeroWidthEmotes() {
    return zeroWidthEmotes;
  }

  function escapeHtml(str) {
    return String(str)
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;")
      .replace(/'/g, "&#39;");
  }

  async function loadManifest() {
    try {
      const metaRes = await fetch("/api/emotes/meta");
      if (metaRes.ok) {
        const meta = await metaRes.json();
        if (Array.isArray(meta && meta.zero_width)) {
          zeroWidthEmotes = new Set(meta.zero_width.map(String));
        }
      }
    } catch (_err) {}
    try {
      const res = await fetch("/api/emotes");
      if (res.ok) {
        emotesManifest = await res.json();
        return;
      }
    } catch (_err) {}
    try {
      const res = await fetch("/assets/emotes/emotes_manifest.json");
      if (res.ok) {
        emotesManifest = await res.json();
      }
    } catch (_err) {
      emotesManifest = {};
    }
  }

  function applyLayout(layout) {
    if (!layout) return;
    currentLayout = layout;
    for (const [key, rect] of Object.entries(layout)) {
      const el = document.getElementById(`widget-${key}`);
      if (!el || !rect) continue;
      el.style.left = `${rect.left_pct}%`;
      el.style.top = `${rect.top_pct}%`;
      el.style.width = `${rect.width}px`;
      el.style.height = `${rect.height}px`;
    }
  }

  async function saveWidgetRect(key, el) {
    const vw = Math.max(1, window.innerWidth);
    const vh = Math.max(1, window.innerHeight);
    const r = el.getBoundingClientRect();
    const rect = {
      left_pct: Number(((r.left / vw) * 100).toFixed(2)),
      top_pct: Number(((r.top / vh) * 100).toFixed(2)),
      width: Math.round(r.width),
      height: Math.round(r.height),
    };
    currentLayout[key] = rect;
    try {
      await fetch("/api/overlay/layout", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ [key]: rect }),
      });
    } catch (_err) {}
  }

  async function resetLayout() {
    try {
      const res = await fetch("/api/overlay/layout/reset", { method: "POST" });
      if (res.ok) applyLayout(await res.json());
    } catch (_err) {}
  }

  async function lockEditMode() {
    try {
      await fetch("/api/overlay/edit-mode", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ edit_mode: false }),
      });
    } catch (_err) {}
  }

  function setupDragAndResize() {
    let active = null;

    document.addEventListener("pointerdown", (e) => {
      const root = document.getElementById("overlay-root");
      if (!root || !root.classList.contains("edit-mode")) return;
      if (e.target.closest("#edit-toolbar")) return;

      const resizeEl = e.target.closest(".resize-handle");
      const widgetEl = e.target.closest(".hud-widget");
      if (!widgetEl) return;

      const key = widgetEl.dataset.widget;
      const rect = widgetEl.getBoundingClientRect();
      active = {
        mode: resizeEl ? "resize" : "drag",
        key,
        el: widgetEl,
        startX: e.clientX,
        startY: e.clientY,
        origLeft: rect.left,
        origTop: rect.top,
        origW: rect.width,
        origH: rect.height,
      };
      widgetEl.setPointerCapture(e.pointerId);
      e.preventDefault();
    });

    document.addEventListener("pointermove", (e) => {
      if (!active) return;
      const dx = e.clientX - active.startX;
      const dy = e.clientY - active.startY;
      if (active.mode === "drag") {
        const vw = Math.max(1, window.innerWidth);
        const vh = Math.max(1, window.innerHeight);
        const nx = Math.max(0, Math.min(vw - active.origW, active.origLeft + dx));
        const ny = Math.max(0, Math.min(vh - active.origH, active.origTop + dy));
        active.el.style.left = `${((nx / vw) * 100).toFixed(2)}%`;
        active.el.style.top = `${((ny / vh) * 100).toFixed(2)}%`;
      } else {
        const nw = Math.max(180, Math.round(active.origW + dx));
        const nh = Math.max(32, Math.round(active.origH + dy));
        active.el.style.width = `${nw}px`;
        active.el.style.height = `${nh}px`;
      }
    });

    function endPointer() {
      if (!active) return;
      const { key, el } = active;
      active = null;
      saveWidgetRect(key, el);
    }

    document.addEventListener("pointerup", endPointer);
    document.addEventListener("pointercancel", endPointer);
  }

  function dispatch(msg) {
    if (!msg || !msg.type) return;
    const fn = handlers.get(msg.type);
    if (typeof fn === "function") {
      try {
        fn(msg.payload || {});
      } catch (err) {
        console.error("Widget handler error:", msg.type, err);
      }
    }
  }

  register("layout_update", (p) => applyLayout(p));

  register("state_update", (p) => {
    const root = document.getElementById("overlay-root");
    const dot = document.getElementById("live-dot");
    const lbl = document.getElementById("live-label");
    const viewers = document.getElementById("stat-viewers");
    const donos = document.getElementById("stat-donos");
    const hypeLbl = document.getElementById("hype-label");
    const hypeFill = document.getElementById("hype-fill");

    if (dot) dot.classList.toggle("online", Boolean(p.is_live));
    if (lbl) lbl.textContent = p.is_live ? (p.demo_mode ? "DEMO" : "LIVE") : "OFFLINE";
    if (viewers) viewers.textContent = String(p.viewers ?? 0);
    if (donos) donos.textContent = `$${Number(p.donations_total ?? 0).toFixed(2)}`;

    const hype = Math.max(0, Math.min(100, Number(p.hype ?? 0)));
    if (hypeLbl) hypeLbl.textContent = `HYPE ${hype}%`;
    if (hypeFill) hypeFill.style.transform = `scaleX(${(hype / 100).toFixed(2)})`;
    if (root) root.classList.toggle("hype-train", hype >= 80);
  });

  register("overlay_mode", (p) => {
    const root = document.getElementById("overlay-root");
    const toolbar = document.getElementById("edit-toolbar");
    const lockBtn = document.getElementById("btn-lock-edit");
    if (root) {
      root.classList.toggle("edit-mode", Boolean(p.edit_mode));
    }
    if (toolbar) {
      toolbar.classList.toggle("hidden", !p.edit_mode);
    }
    if (lockBtn && p.hotkeys && p.hotkeys.edit_mode) {
      lockBtn.textContent = `Lock & Save (${String(p.hotkeys.edit_mode).toUpperCase()})`;
    }
  });

  let toastTimer = null;

  register("system_toast", (p) => {
    const slot = document.getElementById("toast-slot");
    if (!slot) return;
    slot.textContent = p.message || "";
    slot.classList.remove("hidden");
    if (toastTimer) clearTimeout(toastTimer);
    toastTimer = setTimeout(() => slot.classList.add("hidden"), 3500);
  });

  let wsReconnectDelay = 1500;

  function connectWS() {
    const proto = location.protocol === "https:" ? "wss:" : "ws:";
    const ws = new WebSocket(`${proto}//${location.host}/ws`);
    ws.onopen = () => {
      wsReconnectDelay = 1500;
    };
    ws.onmessage = (ev) => {
      try {
        dispatch(JSON.parse(ev.data));
      } catch (_e) {}
    };
    ws.onclose = () => {
      const wait = wsReconnectDelay;
      wsReconnectDelay = Math.min(30000, Math.round(wsReconnectDelay * 1.8));
      setTimeout(connectWS, wait);
    };
  }

  window.addEventListener("DOMContentLoaded", async () => {
    applyLayout(currentLayout);
    setupDragAndResize();
    await loadManifest();
    connectWS();
  });

  return { register, getEmotes, getZeroWidthEmotes, escapeHtml, dispatch, resetLayout, lockEditMode };
})();
