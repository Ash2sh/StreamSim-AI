window.OverlayWidgets = (() => {
  const handlers = new Map();
  let emotesManifest = {};

  function register(eventType, handler) {
    handlers.set(eventType, handler);
  }

  function getEmotes() {
    return emotesManifest;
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
      const res = await fetch("/assets/emotes/emotes_manifest.json");
      if (res.ok) {
        emotesManifest = await res.json();
      }
    } catch (_err) {
      emotesManifest = {};
    }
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

  // Built-in state & mode handlers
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
    const banner = document.getElementById("edit-banner");
    if (root) {
      root.classList.toggle("edit-mode", Boolean(p.edit_mode));
      const scale = Number(p.scale ?? 1.0);
      const opacity = Number(p.opacity ?? 0.95);
      root.style.transform = `scale(${scale})`;
      root.style.transformOrigin = "top left";
      root.style.opacity = String(opacity);
    }
    if (banner) {
      banner.classList.toggle("hidden", !p.edit_mode);
    }
  });

  register("system_toast", (p) => {
    const slot = document.getElementById("toast-slot");
    if (!slot) return;
    slot.textContent = p.message || "";
    slot.classList.remove("hidden");
    setTimeout(() => slot.classList.add("hidden"), 3500);
  });

  function connectWS() {
    const proto = location.protocol === "https:" ? "wss:" : "ws:";
    const ws = new WebSocket(`${proto}//${location.host}/ws`);
    ws.onmessage = (ev) => {
      try {
        dispatch(JSON.parse(ev.data));
      } catch (_e) {}
    };
    ws.onclose = () => {
      setTimeout(connectWS, 1500);
    };
  }

  window.addEventListener("DOMContentLoaded", async () => {
    await loadManifest();
    connectWS();
  });

  return { register, getEmotes, escapeHtml, dispatch };
})();
