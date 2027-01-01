let metricsTimer = null;
let promptDefaults = {};
let activeTabName = "live";
let activeSettingsSubtab = "channel";
let isStreamLive = false;
let configSnapshot = {};
let sttModelsCache = [];
let wsReconnectDelay = 2000;
let activeHotkeyRecorder = null;
let micPollInFlight = false;
let sttHideTimer = null;
let turnHideTimer = null;

const TRACKED_INPUT_IDS = [
  "streamer_name",
  "streamer_bio",
  "chat_language",
  "include_streamers",
  "family_friendly",
  "has_camera",
  "custom_instructions",
  "api_base_url",
  "api_key",
  "model",
  "embedding_model",
  "api_cooldown_sec",
  "llm_timeout_sec",
  "llm_temperature",
  "llm_max_tokens",
  "mic_device",
  "vad_threshold",
  "vad_silence_sec",
  "vad_adaptive",
  "stt_mode",
  "stt_language",
  "local_whisper_model",
  "stt_base_url",
  "stt_api_key",
  "stt_model",
  "smart_turn_enabled",
  "tts_enabled",
  "sfx_enabled",
  "tts_voice",
  "tts_rate",
  "tts_pitch",
  "donation_cooldown_sec",
  "sfx_volume",
  "tts_volume",
  "system_audio_enabled",
  "monitor_index",
  "capture_resolution",
  "capture_jpeg_quality",
  "vision_detail",
  "frame_diff_threshold",
  "exclude_overlay_from_capture",
  "chat_chaos",
  "hype_sensitivity",
  "privacy_guard_enabled",
  "privacy_denylist",
  "hk-mic",
  "hk-edit",
  "hk-win",
  "hk-fail",
  "hk-hide",
  "pr-core_realism",
  "pr-username_rules",
  "pr-conversation_rules",
  "pr-memory_rules",
  "pr-feature_rules",
];

function escapeHtml(str) {
  return String(str ?? "")
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;")
    .replace(/'/g, "&#39;");
}

function byId(id) {
  return document.getElementById(id);
}

function switchTab(name, btn) {
  if (name === "advanced") {
    jumpToSettings("advanced");
    return;
  }
  activeTabName = name;
  document.querySelectorAll(".tab-pane").forEach((el) => el.classList.add("hidden"));
  const target = byId(`tab-${name}`);
  if (target) target.classList.remove("hidden");
  document.querySelectorAll(".nav-tab").forEach((b) => b.classList.remove("active"));
  if (btn) {
    btn.classList.add("active");
  } else {
    const matching = document.querySelector(`.nav-tab[data-tab="${name}"]`);
    if (matching) matching.classList.add("active");
  }
  if (typeof window.scrollTo === "function") {
    window.scrollTo({ top: 0, behavior: "auto" });
  }
}

function switchSettingsSubtab(name, btn) {
  activeSettingsSubtab = name;
  document.querySelectorAll(".settings-pane").forEach((el) => el.classList.add("hidden"));
  const target = byId(`settings-${name}`);
  if (target) target.classList.remove("hidden");
  document.querySelectorAll(".subnav-btn").forEach((b) => b.classList.remove("active"));
  if (btn) {
    btn.classList.add("active");
  } else {
    const matching = document.querySelector(`.subnav-btn[data-subtab="${name}"]`);
    if (matching) matching.classList.add("active");
  }
  if (name === "advanced") {
    refreshMemories();
  }
  if (typeof window.scrollTo === "function") {
    window.scrollTo({ top: 0, behavior: "auto" });
  }
}

function jumpToSettings(subtab, focusId) {
  switchTab("settings");
  if (subtab) switchSettingsSubtab(subtab);
  if (focusId) {
    const el = byId(focusId);
    if (el) {
      let parent = el.parentElement;
      while (parent) {
        if (parent.tagName === "DETAILS") parent.open = true;
        parent = parent.parentElement;
      }
      if (typeof el.focus === "function") el.focus();
    }
  }
}

function updateRangeLabels() {
  byId("lbl-sfx").textContent = Math.round(Number(byId("sfx_volume").value || 0) * 100) + "%";
  byId("lbl-tts").textContent = Math.round(Number(byId("tts_volume").value || 0) * 100) + "%";
  byId("lbl-chaos").textContent = Math.round(Number(byId("chat_chaos").value || 0) * 100) + "%";
  byId("lbl-hype").textContent = Number(byId("hype_sensitivity").value || 1).toFixed(1) + "x";
  byId("lbl-temp").textContent = Number(byId("llm_temperature").value || 0.85).toFixed(2);
  byId("lbl-vad").textContent = Number(byId("vad_threshold").value || 0.005).toFixed(4);
  byId("lbl-vad-sil").textContent = Number(byId("vad_silence_sec").value || 0.8).toFixed(1) + "s";
  byId("lbl-diff").textContent = Number(byId("frame_diff_threshold").value || 0.018).toFixed(3);
  byId("lbl-jpeg-q").textContent = String(byId("capture_jpeg_quality").value || 72);
}

function captureConfigSnapshot() {
  const snap = {};
  for (const id of TRACKED_INPUT_IDS) {
    const el = byId(id);
    if (!el) continue;
    snap[id] = el.type === "checkbox" ? Boolean(el.checked) : String(el.value ?? "");
  }
  configSnapshot = snap;
  checkDirty();
}

function checkDirty() {
  let dirty = false;
  for (const id of Object.keys(configSnapshot)) {
    const el = byId(id);
    if (!el) continue;
    const cur = el.type === "checkbox" ? Boolean(el.checked) : String(el.value ?? "");
    if (cur !== configSnapshot[id]) {
      dirty = true;
      break;
    }
  }
  const bar = byId("dirty-bar");
  if (bar) bar.classList.toggle("hidden", !dirty);
  updatePromptOverrideBadges();
  updateReadinessUI();
}

function discardSettings() {
  for (const id of Object.keys(configSnapshot)) {
    const el = byId(id);
    if (!el) continue;
    if (el.type === "checkbox") {
      el.checked = Boolean(configSnapshot[id]);
    } else {
      el.value = configSnapshot[id];
    }
  }
  updateRangeLabels();
  checkDirty();
  showSavedToast("Changes discarded");
}

function updatePromptOverrideBadges() {
  for (const key of Object.keys(promptDefaults)) {
    const input = byId(`pr-${key}`);
    const badge = byId(`pr-badge-${key}`);
    if (!input || !badge) continue;
    const isModified = input.value.trim() !== (promptDefaults[key] || "").trim() && input.value.trim() !== "";
    badge.textContent = isModified ? "Modified" : "Default";
    badge.style.color = isModified ? "#fbbf24" : "";
  }
}

function applyProviderPreset() {
  const val = byId("provider_preset").value;
  if (!val) return;
  const [url, model] = val.split("|");
  byId("api_base_url").value = url;
  byId("model").value = model;
  checkDirty();
}

function setDefaultPrompt(key) {
  const el = byId(`pr-${key}`);
  if (el) el.value = promptDefaults[key] || "";
  checkDirty();
}

async function resetAllPrompts() {
  await fetch("/api/prompts/reset", { method: "POST" });
  for (const key of Object.keys(promptDefaults)) {
    const el = byId(`pr-${key}`);
    if (el) el.value = promptDefaults[key] || "";
  }
  captureConfigSnapshot();
  showSavedToast("Prompts reset");
}

let toastTimer = null;
function showSavedToast(message = "Saved!") {
  const toast = byId("save-toast");
  if (!toast) return;
  toast.textContent = message;
  toast.classList.add("visible");
  if (toastTimer) clearTimeout(toastTimer);
  toastTimer = setTimeout(() => {
    toast.classList.remove("visible");
  }, 1900);
}

function updateStreamControlsUI(live, demoMode) {
  isStreamLive = Boolean(live);
  const dot = byId("status-dot");
  const txt = byId("status-text");
  const btnStart = byId("btn-start");
  const btnStop = byId("btn-stop");
  const stage = byId("hero-stage");
  if (dot) dot.classList.toggle("live", isStreamLive);
  if (txt) txt.textContent = isStreamLive ? (demoMode ? "DEMO LIVE" : "LIVE") : "OFFLINE";
  if (btnStart) btnStart.classList.toggle("hidden", isStreamLive);
  if (btnStop) btnStop.classList.toggle("hidden", !isStreamLive);
  if (stage) stage.classList.toggle("is-live", isStreamLive);
  updateReadinessUI();
}

function updateReadinessUI() {
  const pill = byId("live-readiness-pill");
  if (!pill) return;

  const isDemo = Boolean(byId("demo_mode")?.checked);
  const baseUrl = (byId("api_base_url")?.value || "").trim();
  const apiKey = (byId("api_key")?.value || "").trim();
  const isLocalUrl = /127\.0\.0\.1|localhost/i.test(baseUrl);
  const sttMode = byId("stt_mode")?.value || "auto";
  const modelId = byId("local_whisper_model")?.value || "tiny.en";
  const sttItem = sttModelsCache.find((m) => m.id === modelId);
  const needsLocalStt = !isDemo && (sttMode === "local" || (sttMode === "auto" && !(byId("stt_base_url")?.value || "").trim()));

  if (!isDemo && !apiKey && !isLocalUrl) {
    pill.className = "pill pill-interactive pill-ready-warn";
    pill.setAttribute("data-action-subtab", "ai-voice");
    pill.setAttribute("data-action-focus", "api_key");
    pill.innerHTML = `<span class="status-dot warn"></span><span>Add API key to go live →</span>`;
    return;
  }

  if (needsLocalStt && sttItem && !sttItem.installed) {
    pill.className = "pill pill-interactive pill-ready-warn";
    pill.setAttribute("data-action-subtab", "ai-voice");
    pill.setAttribute("data-action-focus", "local_whisper_model");
    pill.innerHTML = `<span class="status-dot warn"></span><span>Download voice model (${escapeHtml(modelId)}) →</span>`;
    return;
  }

  pill.className = "pill pill-ready-ok";
  pill.removeAttribute("data-action-subtab");
  pill.removeAttribute("data-action-focus");
  pill.innerHTML = `<span class="status-dot ok"></span><span>${isDemo ? "Demo mode ready" : "Ready to go live"}</span>`;
}

async function loadAll() {
  const obsEl = byId("obs-url");
  if (obsEl) obsEl.textContent = `${location.origin}/overlay`;

  const [cfgRes, devRes, prRes, progRes] = await Promise.all([
    fetch("/api/config"),
    fetch("/api/devices"),
    fetch("/api/prompts/defaults"),
    fetch("/api/progression"),
  ]);
  const cfg = await cfgRes.json();
  const devs = await devRes.json();
  promptDefaults = await prRes.json();
  const prog = await progRes.json();
  renderProgression(prog);

  byId("streamer_name").value = cfg.streamer_name || "";
  byId("streamer_bio").value = cfg.streamer_bio || "";
  const ov = cfg.prompt_overrides || {};
  for (const key of Object.keys(promptDefaults)) {
    byId(`pr-${key}`).value = ov[key] ? ov[key] : (promptDefaults[key] || "");
  }

  byId("api_base_url").value = cfg.api_base_url || "";
  byId("api_key").value = cfg.api_key || "";
  byId("model").value = cfg.model || "";
  byId("embedding_model").value = cfg.embedding_model || "";
  byId("api_cooldown_sec").value = cfg.api_cooldown_sec ?? 4.5;
  byId("llm_timeout_sec").value = cfg.llm_timeout_sec ?? 25;
  byId("llm_temperature").value = cfg.llm_temperature ?? 0.85;
  byId("llm_max_tokens").value = cfg.llm_max_tokens ?? 900;
  byId("custom_instructions").value = cfg.custom_instructions || "";

  byId("stt_mode").value = cfg.stt_mode || "auto";
  byId("local_whisper_model").value = cfg.local_whisper_model || "tiny.en";
  const sttLangEl = byId("stt_language");
  const sttLangVal = cfg.stt_language || "en";
  if (sttLangEl && sttLangEl.options && !Array.from(sttLangEl.options).some((o) => o.value === sttLangVal)) {
    const opt = document.createElement("option");
    opt.value = sttLangVal;
    opt.textContent = sttLangVal;
    sttLangEl.appendChild(opt);
  }
  if (sttLangEl) sttLangEl.value = sttLangVal;

  byId("stt_base_url").value = cfg.stt_base_url || "";
  byId("stt_api_key").value = cfg.stt_api_key || "";
  byId("stt_model").value = cfg.stt_model || "whisper-1";
  byId("vad_threshold").value = cfg.vad_threshold ?? 0.005;
  byId("vad_adaptive").checked = cfg.vad_adaptive !== false;
  byId("vad_silence_sec").value = cfg.vad_silence_sec ?? 0.8;
  byId("smart_turn_enabled").checked = cfg.smart_turn_enabled !== false;
  refreshTurnStatus();

  byId("tts_enabled").checked = cfg.tts_enabled !== false;
  byId("sfx_enabled").checked = cfg.sfx_enabled !== false;
  byId("tts_voice").value = cfg.tts_voice || "auto";
  byId("tts_rate").value = cfg.tts_rate || "+0%";
  byId("tts_pitch").value = cfg.tts_pitch || "+0Hz";
  byId("donation_cooldown_sec").value = cfg.donation_cooldown_sec ?? 20;
  byId("sfx_volume").value = cfg.sfx_volume ?? 0.75;
  byId("tts_volume").value = cfg.tts_volume ?? 0.85;

  byId("frame_diff_threshold").value = cfg.frame_diff_threshold ?? 0.018;
  byId("capture_resolution").value = cfg.capture_resolution || "1280x720";
  byId("capture_jpeg_quality").value = cfg.capture_jpeg_quality ?? 72;
  byId("vision_detail").value = cfg.vision_detail || "high";
  byId("exclude_overlay_from_capture").checked = cfg.exclude_overlay_from_capture !== false;
  byId("system_audio_enabled").checked = Boolean(cfg.system_audio_enabled);
  byId("chat_chaos").value = cfg.chat_chaos ?? 0.6;
  byId("hype_sensitivity").value = cfg.hype_sensitivity ?? 1.0;
  byId("chat_language").value = cfg.chat_language || "en";
  byId("include_streamers").checked = cfg.include_streamers !== false;
  byId("family_friendly").checked = Boolean(cfg.family_friendly);
  byId("has_camera").checked = Boolean(cfg.has_camera);
  byId("privacy_guard_enabled").checked = cfg.privacy_guard_enabled !== false;
  byId("privacy_denylist").value = Array.isArray(cfg.privacy_denylist) ? cfg.privacy_denylist.join(", ") : "";
  byId("demo_mode").checked = Boolean(cfg.demo_mode);
  byId("debug_mode").checked = Boolean(cfg.debug_mode);

  if (cfg.hotkeys) {
    byId("hk-mic").value = cfg.hotkeys.mic_mute || "ctrl+alt+m";
    byId("hk-edit").value = cfg.hotkeys.edit_mode || "ctrl+alt+e";
    byId("hk-win").value = cfg.hotkeys.challenge_win || "ctrl+alt+9";
    byId("hk-fail").value = cfg.hotkeys.challenge_fail || "ctrl+alt+0";
    byId("hk-hide").value = cfg.hotkeys.panic_hide || "ctrl+alt+h";
  }

  if (cfg.headphones_tip_dismissed) {
    byId("headphones-banner").classList.add("hidden");
  }
  updateRangeLabels();

  const monSel = byId("monitor_index");
  monSel.innerHTML = (devs.monitors || [])
    .map((m) => `<option value="${escapeHtml(m.index)}">${escapeHtml(m.name)}</option>`)
    .join("");
  monSel.value = String(cfg.monitor_index);

  const micSel = byId("mic_device");
  micSel.innerHTML =
    `<option value="">Default Microphone</option>` +
    (devs.microphones || [])
      .map((m) => `<option value="${escapeHtml(m.index)}">${escapeHtml(m.name)}</option>`)
      .join("");
  if (cfg.mic_device !== null && cfg.mic_device !== undefined) {
    micSel.value = String(cfg.mic_device);
  }

  applyDebugVisibility(Boolean(cfg.debug_mode));
  captureConfigSnapshot();
  refreshSttModels();
}

async function refreshSttModels() {
  try {
    const res = await fetch("/api/stt/models");
    if (!res.ok) return;
    const data = await res.json();
    sttModelsCache = data.models || [];
    const sel = byId("local_whisper_model");
    const cur = sel.value;
    sel.innerHTML = sttModelsCache
      .map(
        (m) =>
          `<option value="${escapeHtml(m.id)}">${escapeHtml(m.label)} — ${m.installed ? "✓ Ready" : "Not downloaded"}</option>`
      )
      .join("");
    if (cur) sel.value = cur;
    updateSttDownloadUI(data.download);
    updateSttInstallButtonState(sttModelsCache);
    updateReadinessUI();
  } catch (_e) {}
}

function updateSttInstallButtonState(models) {
  const selVal = byId("local_whisper_model").value;
  const item = models.find((m) => m.id === selVal);
  const btn = byId("stt-install-btn");
  if (btn && item) {
    btn.textContent = item.installed ? "Re-verify" : "Download Model";
  }
}

function updateSttDownloadUI(dl) {
  if (!dl) return;
  const wrap = byId("stt-dl-wrap");
  const bar = byId("stt-dl-bar");
  const msg = byId("stt-dl-msg");
  if (!wrap || !bar || !msg) return;
  if (sttHideTimer) {
    clearTimeout(sttHideTimer);
    sttHideTimer = null;
  }
  if (dl.state === "downloading" || dl.state === "error") {
    wrap.classList.remove("hidden");
    bar.style.width = `${dl.progress || 0}%`;
    msg.textContent = dl.message || dl.error || "";
  } else if (dl.state === "installed") {
    wrap.classList.remove("hidden");
    bar.style.width = "100%";
    msg.textContent = dl.message || "Ready!";
    sttHideTimer = setTimeout(() => wrap.classList.add("hidden"), 2500);
  } else {
    wrap.classList.add("hidden");
  }
}

async function installSelectedSttModel() {
  const modelId = byId("local_whisper_model").value;
  await fetch("/api/stt/models/install", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ model: modelId }),
  });
}

function applyTurnStatusUI(data) {
  if (!data) return;
  const badge = byId("turn-status-badge");
  const btn = byId("turn-install-btn");
  const det = data.detector || {};
  if (badge) {
    const isOnnx = det.mode === "onnx";
    badge.textContent = isOnnx ? "Enhanced Active" : data.enabled ? "Standard" : "Off";
    badge.style.background = isOnnx ? "var(--green-soft)" : "rgba(255, 255, 255, 0.08)";
    badge.style.color = isOnnx ? "var(--green)" : "var(--text-secondary)";
  }
  if (btn) {
    btn.textContent = data.installed ? "Re-verify" : "Download (~8 MB)";
  }
  if (data.download) updateTurnDownloadUI(data.download);
}

function updateTurnDownloadUI(dl) {
  if (!dl) return;
  const wrap = byId("turn-dl-wrap");
  const bar = byId("turn-dl-bar");
  const msg = byId("turn-dl-msg");
  if (!wrap || !bar || !msg) return;
  if (turnHideTimer) {
    clearTimeout(turnHideTimer);
    turnHideTimer = null;
  }
  if (dl.state === "downloading" || dl.state === "error") {
    wrap.classList.remove("hidden");
    bar.style.width = `${dl.progress || 0}%`;
    msg.textContent = dl.message || dl.error || "";
  } else if (dl.state === "installed") {
    wrap.classList.remove("hidden");
    bar.style.width = "100%";
    msg.textContent = dl.message || "Natural pause detection ready!";
    turnHideTimer = setTimeout(() => wrap.classList.add("hidden"), 2500);
  } else {
    wrap.classList.add("hidden");
  }
}

async function refreshTurnStatus() {
  try {
    const res = await fetch("/api/turn/status");
    if (res.ok) applyTurnStatusUI(await res.json());
  } catch (_e) {}
}

async function installTurnModel() {
  await fetch("/api/turn/install", { method: "POST" });
}

function renderProgression(p) {
  if (!p) return;
  const pct = Math.min(100, Math.round((p.level_xp / Math.max(1, p.level_xp_next)) * 100));
  byId("rank-pill").textContent = `Lv.${p.level} · ${p.rank.name}`;
  byId("kpi-xp-lbl").textContent = `${p.level_xp} / ${p.level_xp_next}`;
  byId("kpi-xp-bar").style.width = pct + "%";

  byId("prog-rank-title").textContent = `${p.rank.name} — Level ${p.level}`;
  byId("prog-perk").textContent = `Perk: ${p.rank.perk} (Viewer Ceiling: ${p.rank.viewer_ceiling})`;
  byId("prog-xp-text").textContent = `${p.level_xp} / ${p.level_xp_next} XP`;
  byId("prog-xp-bar").style.width = pct + "%";
  byId("prog-total-xp").textContent = String(p.xp);
  byId("prog-streams").textContent = String(p.total_streams);
  byId("prog-peak").textContent = String(p.peak_viewers_all_time);
  byId("prog-donos").textContent = `$${Number(p.total_donations_usd).toFixed(2)}`;
  byId("prog-streak").textContent = `${p.challenge_streak} (Best ${p.best_challenge_streak})`;

  const unlocked = new Set(p.unlocked_achievements || []);
  const catalog = p.achievements_catalog || [];
  const achBadge = byId("ach-count-badge");
  if (achBadge) achBadge.textContent = `${unlocked.size} / ${catalog.length} Unlocked`;

  byId("achievements-grid").innerHTML = catalog
    .map(
      (a) => `
      <div class="ach-card ${unlocked.has(a.id) ? "unlocked" : ""}">
        <div class="ach-title">${unlocked.has(a.id) ? "🏆" : "🔒"} ${escapeHtml(a.title)}</div>
        <div class="ach-desc">${escapeHtml(a.desc)}</div>
      </div>`
    )
    .join("");

  const goals = p.session_goals || [];
  byId("goals-list").innerHTML =
    goals
      .map(
        (g) => `
        <div class="goal-row">
          <div>${g.done ? "✅" : "🎯"} ${escapeHtml(g.title)} <small class="goal-xp">(+${escapeHtml(g.xp)} XP)</small></div>
          <div class="goal-progress">${escapeHtml(g.current)}/${escapeHtml(g.target)}</div>
        </div>`
      )
      .join("") || `<div class="empty-state">Go live to activate session goals and earn bonus XP.</div>`;

  const feed = p.activity_feed || [];
  byId("activity-feed").innerHTML =
    feed
      .map(
        (it) => `
        <div class="feed-row">
          <span>${escapeHtml(it.text)}</span>
          <small class="feed-kind">${escapeHtml(it.kind)}</small>
        </div>`
      )
      .join("") || `<div class="empty-state">Go live to start earning XP and see stream moments here.</div>`;
}

function renderRecap(r) {
  if (!r) return;
  const card = byId("recap-card");
  card.classList.remove("hidden");
  byId("recap-grid").innerHTML = `
    <div class="bento-tile"><div class="bento-label">XP Gained</div><div class="bento-value bento-value-accent">+${escapeHtml(r.xp_gained)}</div></div>
    <div class="bento-tile"><div class="bento-label">Peak Viewers</div><div class="bento-value">${escapeHtml(r.peak_viewers)}</div></div>
    <div class="bento-tile"><div class="bento-label">Donations</div><div class="bento-value bento-value-accent">$${Number(r.donations_total || 0).toFixed(2)}</div></div>
    <div class="bento-tile"><div class="bento-label">Top Supporter</div><div class="bento-value" style="font-size:20px;">${r.top_donor ? escapeHtml(r.top_donor) : "—"}</div></div>
    <div class="bento-tile"><div class="bento-label">Challenges</div><div class="bento-value" style="font-size:22px;">${escapeHtml(r.challenges_won)}W / ${escapeHtml(r.challenges_failed)}L</div></div>
    <div class="bento-tile"><div class="bento-label">New Regulars</div><div class="bento-value">${escapeHtml(r.new_regulars)}</div></div>
  `;
}

async function safeReset(resetMemory, resetViewers, resetProgression) {
  const what = [
    resetMemory && "Stream Memory",
    resetViewers && "Community Viewers",
    resetProgression && "Streamer Progression",
  ]
    .filter(Boolean)
    .join(", ");
  if (!confirm(`Reset ${what}? Your API settings and shortcuts will be preserved.`)) return;
  const res = await fetch("/api/data/reset", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({
      confirm: true,
      reset_memory: resetMemory,
      reset_viewers: resetViewers,
      reset_progression: resetProgression,
    }),
  });
  if (res.ok) showSavedToast("Reset complete");
}

async function pollMicLevel() {
  if (micPollInFlight || document.hidden) return;
  micPollInFlight = true;
  try {
    const preview =
      !isStreamLive && (activeTabName === "live" || (activeTabName === "settings" && activeSettingsSubtab === "ai-voice"))
        ? "?preview=1"
        : "";
    const res = await fetch(`/api/audio/level${preview}`);
    if (!res.ok) return;
    const d = await res.json();
    const rms = Number(d.rms || 0);
    const thr = Number(d.threshold || byId("vad_threshold").value || 0.005);
    const pct = Math.min(100, Math.round(rms * 1500)) + "%";
    const statusLabel = d.muted ? "Muted" : d.speaking ? "Speaking" : "Idle";

    if (byId("mic-fill")) byId("mic-fill").style.width = pct;
    if (byId("mic-rms")) byId("mic-rms").textContent = `RMS ${rms.toFixed(4)} / Thr ${thr.toFixed(4)}`;
    if (byId("mic-status")) byId("mic-status").textContent = statusLabel;
    if (byId("live-mic-fill")) byId("live-mic-fill").style.width = pct;
  } catch (_e) {
  } finally {
    micPollInFlight = false;
  }
}

function showDebugTab(tab, btn) {
  document.querySelectorAll(".dbg-tab").forEach((el) => el.classList.add("hidden"));
  const target = byId(`dbg-${tab}`);
  if (target) target.classList.remove("hidden");
  document.querySelectorAll("[data-dbg-tab]").forEach((b) => b.classList.remove("is-active"));
  if (btn) btn.classList.add("is-active");
  if (tab === "state") refreshDebugState();
  if (tab === "memory") refreshDebugMemory();
  if (tab === "viewers") refreshDebugViewers();
}

function applyDebugVisibility(enabled) {
  const panel = byId("debug-panel");
  if (panel) panel.classList.toggle("hidden", !enabled);
  if (metricsTimer) {
    clearInterval(metricsTimer);
    metricsTimer = null;
  }
  if (enabled) {
    pollMetrics();
    metricsTimer = setInterval(pollMetrics, 3000);
  }
}

async function pollMetrics() {
  if (!byId("debug_mode")?.checked) return;
  const res = await fetch("/api/metrics");
  if (res.ok) byId("metrics-out").textContent = JSON.stringify(await res.json(), null, 2);
}

async function refreshDebugState() {
  const res = await fetch("/api/debug/state");
  if (!res.ok) return;
  const data = await res.json();
  const logBox = byId("stt-log-list");
  const sttLog = data.stt_log || [];
  if (!sttLog.length) {
    logBox.innerHTML = `<div class="empty-state">No speech utterances logged yet.</div>`;
  } else {
    logBox.innerHTML = sttLog
      .map(
        (item) => `
        <div class="mem-row">
          <div><b>[${escapeHtml(item.timestamp)}]</b> <code>${escapeHtml(item.mode)}</code> · ${escapeHtml(item.duration_sec)}s · ${escapeHtml(item.latency_ms)}ms — ${item.text ? escapeHtml(item.text) : "<em style='color:var(--muted)'>empty</em>"} ${item.error ? `<span class="text-error">(${escapeHtml(item.error)})</span>` : ""}</div>
        </div>`
      )
      .join("");
  }
  byId("state-out").textContent = JSON.stringify(data, null, 2);
}

async function refreshDebugMemory() {
  const res = await fetch("/api/debug/memory");
  if (!res.ok) return;
  const data = await res.json();
  const box = byId("memory-list");
  if (!data.entries.length) {
    box.innerHTML = `<div class="empty-state">No long-term memories saved yet.</div>`;
    return;
  }
  box.innerHTML = data.entries
    .map(
      (e) => `
      <div class="mem-row">
        <div><b>[Imp ${escapeHtml(e.importance)}]</b> ${escapeHtml(e.summary)} <span style="color:var(--muted)">(${escapeHtml((e.tags || []).join(", "))})</span></div>
        <button type="button" class="btn btn-danger btn-sm" data-del-dbg-mem="${Number(e.index)}">Delete</button>
      </div>`
    )
    .join("");
}

async function addMemory() {
  const summary = byId("new-mem-summary").value.trim();
  if (!summary) return;
  const tags = byId("new-mem-tags")
    .value.split(",")
    .map((s) => s.trim())
    .filter(Boolean);
  await fetch("/api/debug/memory", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ summary, tags, importance: 4 }),
  });
  byId("new-mem-summary").value = "";
  byId("new-mem-tags").value = "";
  refreshDebugMemory();
}

async function deleteMemory(idx) {
  await fetch(`/api/debug/memory/${idx}`, { method: "DELETE" });
  refreshDebugMemory();
}

async function refreshDebugViewers() {
  const res = await fetch("/api/debug/viewers");
  if (res.ok) byId("viewers-out").textContent = JSON.stringify(await res.json(), null, 2);
}

async function toggleDebugMode() {
  await saveSettings();
  applyDebugVisibility(byId("debug_mode").checked);
}

async function saveSettings() {
  const micVal = byId("mic_device").value;
  const promptOverrides = {};
  for (const key of Object.keys(promptDefaults)) {
    const val = byId(`pr-${key}`).value.trim();
    promptOverrides[key] = val === (promptDefaults[key] || "").trim() ? "" : val;
  }
  const patch = {
    streamer_name: byId("streamer_name").value.trim(),
    streamer_bio: byId("streamer_bio").value.trim(),
    prompt_overrides: promptOverrides,
    api_base_url: byId("api_base_url").value.trim(),
    api_key: byId("api_key").value,
    model: byId("model").value.trim(),
    embedding_model: byId("embedding_model").value.trim(),
    api_cooldown_sec: Number(byId("api_cooldown_sec").value || 4.5),
    llm_timeout_sec: Number(byId("llm_timeout_sec").value || 25),
    llm_temperature: Number(byId("llm_temperature").value || 0.85),
    llm_max_tokens: Number(byId("llm_max_tokens").value || 900),
    custom_instructions: byId("custom_instructions").value,
    stt_mode: byId("stt_mode").value,
    local_whisper_model: byId("local_whisper_model").value,
    stt_language: byId("stt_language").value.trim() || "en",
    stt_base_url: byId("stt_base_url").value.trim(),
    stt_api_key: byId("stt_api_key").value,
    stt_model: byId("stt_model").value.trim() || "whisper-1",
    vad_threshold: Number(byId("vad_threshold").value),
    vad_adaptive: byId("vad_adaptive").checked,
    vad_silence_sec: Number(byId("vad_silence_sec").value),
    smart_turn_enabled: byId("smart_turn_enabled").checked,
    tts_enabled: byId("tts_enabled").checked,
    sfx_enabled: byId("sfx_enabled").checked,
    tts_voice: byId("tts_voice").value,
    tts_rate: byId("tts_rate").value.trim() || "+0%",
    tts_pitch: byId("tts_pitch").value.trim() || "+0Hz",
    donation_cooldown_sec: Number(byId("donation_cooldown_sec").value || 20),
    sfx_volume: Number(byId("sfx_volume").value),
    tts_volume: Number(byId("tts_volume").value),
    demo_mode: byId("demo_mode").checked,
    monitor_index: Number(byId("monitor_index").value || 1),
    mic_device: micVal === "" ? null : Number(micVal),
    exclude_overlay_from_capture: byId("exclude_overlay_from_capture").checked,
    system_audio_enabled: byId("system_audio_enabled").checked,
    capture_resolution: byId("capture_resolution").value || "1280x720",
    capture_jpeg_quality: Number(byId("capture_jpeg_quality").value || 72),
    vision_detail: byId("vision_detail").value || "high",
    frame_diff_threshold: Number(byId("frame_diff_threshold").value),
    chat_chaos: Number(byId("chat_chaos").value),
    hype_sensitivity: Number(byId("hype_sensitivity").value),
    chat_language: byId("chat_language").value || "en",
    include_streamers: byId("include_streamers").checked,
    family_friendly: byId("family_friendly").checked,
    has_camera: byId("has_camera").checked,
    privacy_guard_enabled: byId("privacy_guard_enabled").checked,
    privacy_denylist: byId("privacy_denylist")
      .value.split(",")
      .map((s) => s.trim())
      .filter(Boolean),
    debug_mode: byId("debug_mode").checked,
    hotkeys: {
      mic_mute: byId("hk-mic").value.trim().toLowerCase(),
      edit_mode: byId("hk-edit").value.trim().toLowerCase(),
      challenge_win: byId("hk-win").value.trim().toLowerCase(),
      challenge_fail: byId("hk-fail").value.trim().toLowerCase(),
      panic_hide: byId("hk-hide").value.trim().toLowerCase(),
    },
  };
  const res = await fetch("/api/config", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(patch),
  });
  if (res.ok) {
    captureConfigSnapshot();
    showSavedToast("Saved!");
  }
}

async function testConnection() {
  await saveSettings();
  const el = byId("conn-result");
  el.textContent = "Testing...";
  el.className = "card-subtitle";
  const res = await fetch("/api/test-connection", { method: "POST" });
  const data = await res.json();
  el.className = data.ok ? "card-subtitle text-ok" : "card-subtitle text-error";
  el.textContent = data.detail;
}

async function testTTS() {
  await saveSettings();
  await fetch("/api/audio/test-tts", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({}),
  });
}

async function applyStreamContext(category, topic, vibe) {
  const cat = category !== undefined ? category : byId("ctx-category").value.trim();
  const top = topic !== undefined ? topic : byId("ctx-topic").value.trim();
  const vb = vibe !== undefined ? vibe : byId("ctx-vibe").value;
  await fetch("/api/stream/context", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ category: cat, topic: top, vibe: vb }),
  });
  showSavedToast("Topic updated");
}

async function dismissTip() {
  byId("headphones-banner").classList.add("hidden");
  await fetch("/api/config", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ headphones_tip_dismissed: true }),
  });
}

function copyObsUrl() {
  const url = byId("obs-url")?.textContent || `${location.origin}/overlay`;
  navigator.clipboard?.writeText(url);
  showSavedToast("Copied OBS URL");
}

async function startStream() {
  byId("recap-card").classList.add("hidden");
  await saveSettings();
  const res = await fetch("/api/stream/start", { method: "POST" });
  if (res.status === 409) {
    const err = await res.json().catch(() => ({}));
    if (err.code === "stt_model_not_installed") {
      alert(err.detail || `Offline voice model '${err.model}' is not downloaded yet. Download it in Settings first.`);
      jumpToSettings("ai-voice", "local_whisper_model");
      return;
    }
  }
}

async function stopStream() {
  const res = await fetch("/api/stream/stop", { method: "POST" });
  if (res.ok) {
    const d = await res.json();
    if (d.recap) renderRecap(d.recap);
  }
}

async function toggleMicMute() {
  await fetch("/api/stream/mic-mute", { method: "POST" });
}
async function completeChallenge() {
  await fetch("/api/challenge/complete", { method: "POST" });
}
async function failChallenge() {
  await fetch("/api/challenge/fail", { method: "POST" });
}
async function resetContext() {
  await fetch("/api/stream/reset-context", { method: "POST" });
  showSavedToast("Topic reset");
}
async function toggleOverlayEdit() {
  await fetch("/api/overlay/edit-mode", { method: "POST" });
}
async function resetOverlayLayout() {
  await fetch("/api/overlay/layout/reset", { method: "POST" });
  showSavedToast("Layout reset");
}
async function triggerTest(ev) {
  await fetch(`/api/test/${ev}`, { method: "POST" });
}

function startHotkeyCapture(inputId, btn) {
  if (activeHotkeyRecorder) {
    activeHotkeyRecorder.cleanup();
  }
  const input = byId(inputId);
  if (!input) return;
  const origLabel = btn.textContent;
  btn.textContent = "Press keys...";
  btn.classList.add("is-active");

  const onKeyDown = (e) => {
    e.preventDefault();
    e.stopPropagation();
    if (e.key === "Escape") {
      cleanup();
      return;
    }
    if (["Control", "Alt", "Shift", "Meta"].includes(e.key)) return;
    const mods = [];
    if (e.ctrlKey) mods.push("ctrl");
    if (e.altKey) mods.push("alt");
    if (e.shiftKey) mods.push("shift");
    let keyName = e.key.toLowerCase();
    if (keyName === " ") keyName = "space";
    input.value = [...mods, keyName].join("+");
    checkDirty();
    cleanup();
  };

  const cleanup = () => {
    document.removeEventListener("keydown", onKeyDown, true);
    btn.textContent = origLabel;
    btn.classList.remove("is-active");
    activeHotkeyRecorder = null;
  };

  activeHotkeyRecorder = { cleanup };
  document.addEventListener("keydown", onKeyDown, true);
}

function resetDefaultHotkeys() {
  byId("hk-mic").value = "ctrl+alt+m";
  byId("hk-edit").value = "ctrl+alt+e";
  byId("hk-win").value = "ctrl+alt+9";
  byId("hk-fail").value = "ctrl+alt+0";
  byId("hk-hide").value = "ctrl+alt+h";
  checkDirty();
}

function toggleSecretVisibility(inputId, btn) {
  const input = byId(inputId);
  if (!input) return;
  const isPass = input.type === "password";
  input.type = isPass ? "text" : "password";
  btn.textContent = isPass ? "Hide" : "Show";
}

function closePopoverSafe(id) {
  const pop = byId(id);
  if (pop && typeof pop.hidePopover === "function") {
    try {
      pop.hidePopover();
    } catch (_e) {}
  }
}

function connectWS() {
  const proto = location.protocol === "https:" ? "wss:" : "ws:";
  const ws = new WebSocket(`${proto}//${location.host}/ws`);
  const discBanner = byId("ws-disconnect-banner");

  ws.onopen = () => {
    wsReconnectDelay = 2000;
    if (discBanner) discBanner.classList.add("hidden");
  };

  ws.onmessage = (e) => {
    let msg;
    try {
      msg = JSON.parse(e.data);
    } catch (_err) {
      return;
    }
    if (msg.type === "state_update") {
      const p = msg.payload || {};
      updateStreamControlsUI(p.is_live, p.demo_mode);
      byId("kpi-viewers").textContent = String(p.viewers ?? 0);
      byId("kpi-peak").textContent = String(p.peak_viewers ?? p.viewers ?? 0);
      byId("kpi-donos").textContent = `$${Number(p.donations_total ?? 0).toFixed(2)}`;
      const sec = Number(p.session_elapsed_sec || 0);
      byId("kpi-timer").textContent = `${String(Math.floor(sec / 60)).padStart(2, "0")}:${String(sec % 60).padStart(2, "0")}`;
      const hype = Math.max(0, Math.min(100, Number(p.hype ?? 0)));
      byId("kpi-hype-tag").textContent = hype >= 80 ? `${hype}% HYPE TRAIN!` : `${hype}%`;
      const hBar = byId("kpi-hype-bar");
      hBar.style.width = hype + "%";
      hBar.classList.toggle("hype-train", hype >= 80);
      byId("btn-mute").textContent = p.mic_muted ? "Unmute Mic" : "Mute Mic";
      byId("btn-mute").classList.toggle("is-active", Boolean(p.mic_muted));

      if (p.stream_context) {
        byId("context-pill").textContent = `${p.stream_context.category} — ${p.stream_context.topic}`;
        byId("ctx-category").value = p.stream_context.category || "";
        byId("ctx-topic").value = p.stream_context.topic || "";
        byId("ctx-vibe").value = p.stream_context.vibe || "chill";
        if (byId("live-ctx-category")) byId("live-ctx-category").value = p.stream_context.category || "";
        if (byId("live-ctx-topic")) byId("live-ctx-topic").value = p.stream_context.topic || "";
        if (byId("live-ctx-vibe")) byId("live-ctx-vibe").value = p.stream_context.vibe || "chill";
      }
      const chalCard = byId("live-challenge-card");
      if (p.active_challenge) {
        chalCard.classList.remove("hidden");
        byId("chal-title").textContent = `BOUNTY ($${p.active_challenge.reward_usd}): ${p.active_challenge.title}`;
        byId("chal-desc").textContent = p.active_challenge.description || "";
        byId("chal-timer").textContent = `${p.active_challenge.remaining_sec}s`;
      } else {
        chalCard.classList.add("hidden");
      }
    }
    if (msg.type === "overlay_mode") {
      const m = msg.payload || {};
      const editBtn = byId("btn-overlay-edit");
      if (editBtn) editBtn.classList.toggle("is-active", Boolean(m.edit_mode));
    }
    if (msg.type === "progression_update") renderProgression(msg.payload);
    if (msg.type === "stt_download_progress") {
      updateSttDownloadUI(msg.payload);
      if (msg.payload && msg.payload.state === "installed") refreshSttModels();
    }
    if (msg.type === "turn_download_progress") {
      updateTurnDownloadUI(msg.payload);
      if (msg.payload && msg.payload.state === "installed") refreshTurnStatus();
    }
    if (msg.type === "turn_status") {
      applyTurnStatusUI(msg.payload);
    }
    if (msg.type === "stt_status") {
      const st = msg.payload || {};
      const banner = byId("stt-loading-banner");
      const txt = byId("stt-loading-text");
      if (banner) {
        banner.classList.toggle("hidden", st.state !== "loading");
        if (txt && st.model) txt.textContent = `Preparing voice recognition (${st.model})…`;
      }
    }
    if (msg.type === "debug_event") {
      byId("debug-event-out").textContent = JSON.stringify(msg.payload, null, 2);
    }
  };

  ws.onclose = () => {
    if (discBanner) discBanner.classList.remove("hidden");
    const wait = wsReconnectDelay;
    wsReconnectDelay = Math.min(30000, Math.round(wsReconnectDelay * 1.8));
    setTimeout(connectWS, wait);
  };
}

async function refreshMemories() {
  const box = byId("memories-list");
  if (!box) return;
  try {
    const res = await fetch("/api/memories");
    if (!res.ok) return;
    const data = await res.json();
    const entries = Array.isArray(data.entries) ? data.entries : [];
    const countEl = byId("memories-count");
    if (countEl) countEl.textContent = `${entries.length} saved`;
    if (!entries.length) {
      box.innerHTML = `<div class="empty-state">No saved stream memories yet. Moments from your streams will appear here.</div>`;
      return;
    }
    box.innerHTML = entries
      .map(
        (e) => `
        <div class="mem-card">
          <input id="mem-sum-${Number(e.index)}" value="${escapeHtml(e.summary || "")}" />
          <div class="mem-card-controls">
            <input id="mem-kw-${Number(e.index)}" class="mem-kw-input" value="${escapeHtml((e.keywords || []).join(", "))}" placeholder="keywords (comma-separated)" />
            <input id="mem-cd-${Number(e.index)}" class="mem-cd-input" type="number" min="0" max="3600" value="${Number(e.cooldown_sec ?? 180)}" title="Cooldown (sec)" />
            <button type="button" class="btn btn-secondary btn-sm" data-save-mem="${Number(e.index)}">Save</button>
            <button type="button" class="btn btn-danger btn-sm" data-del-mem="${Number(e.index)}">Delete</button>
          </div>
        </div>`
      )
      .join("");
  } catch (_err) {}
}

async function saveMemoryEntry(idx) {
  const summary = (byId(`mem-sum-${idx}`)?.value || "").trim();
  const kwRaw = byId(`mem-kw-${idx}`)?.value || "";
  const keywords = kwRaw
    .split(",")
    .map((s) => s.trim())
    .filter(Boolean);
  const cooldown_sec = Number(byId(`mem-cd-${idx}`)?.value || 180);
  await fetch(`/api/memories/${idx}`, {
    method: "PUT",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ summary, keywords, cooldown_sec }),
  });
  showSavedToast("Memory updated");
  await refreshMemories();
}

async function deleteMemoryEntry(idx) {
  await fetch(`/api/memories/${idx}`, { method: "DELETE" });
  showSavedToast("Memory deleted");
  await refreshMemories();
}

function wireEventListeners() {
  document.querySelectorAll(".nav-tab[data-tab]").forEach((btn) => {
    btn.addEventListener("click", () => switchTab(btn.dataset.tab, btn));
  });
  document.querySelectorAll(".subnav-btn[data-subtab]").forEach((btn) => {
    btn.addEventListener("click", () => switchSettingsSubtab(btn.dataset.subtab, btn));
  });
  document.querySelectorAll("[data-jump-tab]").forEach((btn) => {
    btn.addEventListener("click", () => switchTab(btn.dataset.jumpTab));
  });
  byId("live-readiness-pill")?.addEventListener("click", () => {
    const pill = byId("live-readiness-pill");
    const subtab = pill?.getAttribute("data-action-subtab");
    if (subtab) {
      jumpToSettings(subtab, pill.getAttribute("data-action-focus"));
    }
  });
  document.querySelectorAll("[data-dbg-tab]").forEach((btn) => {
    btn.addEventListener("click", () => showDebugTab(btn.dataset.dbgTab, btn));
  });
  document.querySelectorAll("[data-test-event]").forEach((btn) => {
    btn.addEventListener("click", () => triggerTest(btn.dataset.testEvent));
  });
  document.querySelectorAll("[data-default-prompt]").forEach((btn) => {
    btn.addEventListener("click", (e) => {
      e.preventDefault();
      e.stopPropagation();
      setDefaultPrompt(btn.dataset.defaultPrompt);
    });
  });
  document.querySelectorAll("[data-record-hk]").forEach((btn) => {
    btn.addEventListener("click", () => startHotkeyCapture(btn.dataset.recordHk, btn));
  });

  // Native Popover anchor positioning fallback for browsers without CSS position-area
  const moreMenu = byId("studio-more-menu");
  const moreBtn = byId("btn-studio-more");
  if (moreMenu && moreBtn && typeof CSS !== "undefined" && !CSS.supports("position-area", "bottom")) {
    moreMenu.addEventListener("beforetoggle", (e) => {
      if (e.newState === "open") {
        const rect = moreBtn.getBoundingClientRect();
        moreMenu.style.position = "fixed";
        moreMenu.style.top = `${Math.round(rect.bottom + 8)}px`;
        moreMenu.style.left = `${Math.max(12, Math.round(rect.right - 252))}px`;
      }
    });
  }

  for (const id of TRACKED_INPUT_IDS) {
    const el = byId(id);
    if (!el) continue;
    const evt = el.type === "range" || el.tagName === "INPUT" || el.tagName === "TEXTAREA" ? "input" : "change";
    el.addEventListener(evt, () => {
      if (el.type === "range") updateRangeLabels();
      checkDirty();
    });
    if (evt !== "change") {
      el.addEventListener("change", () => {
        if (el.type === "range") updateRangeLabels();
        checkDirty();
      });
    }
  }

  byId("local_whisper_model")?.addEventListener("change", () => {
    updateSttInstallButtonState(sttModelsCache);
    updateReadinessUI();
  });
  byId("provider_preset")?.addEventListener("change", applyProviderPreset);
  byId("demo_mode")?.addEventListener("change", () => {
    updateReadinessUI();
    saveSettings();
  });
  byId("debug_mode")?.addEventListener("change", toggleDebugMode);

  // Inline Stream Topic Quick-Editor on Live Stage
  byId("btn-edit-topic")?.addEventListener("click", () => {
    byId("live-topic-editor")?.classList.toggle("hidden");
    byId("live-ctx-category")?.focus();
  });
  byId("btn-cancel-live-topic")?.addEventListener("click", () => {
    byId("live-topic-editor")?.classList.add("hidden");
  });
  byId("btn-save-live-topic")?.addEventListener("click", async () => {
    await applyStreamContext(
      byId("live-ctx-category").value.trim(),
      byId("live-ctx-topic").value.trim(),
      byId("live-ctx-vibe").value
    );
    byId("live-topic-editor")?.classList.add("hidden");
  });

  byId("btn-start")?.addEventListener("click", startStream);
  byId("btn-stop")?.addEventListener("click", stopStream);
  byId("btn-mute")?.addEventListener("click", toggleMicMute);
  byId("btn-overlay-edit")?.addEventListener("click", toggleOverlayEdit);
  byId("btn-reset-layout")?.addEventListener("click", () => {
    closePopoverSafe("studio-more-menu");
    resetOverlayLayout();
  });
  byId("btn-reset-context")?.addEventListener("click", () => {
    closePopoverSafe("studio-more-menu");
    resetContext();
  });
  byId("btn-sidebar-obs")?.addEventListener("click", () => {
    closePopoverSafe("studio-more-menu");
    copyObsUrl();
  });
  byId("btn-chal-win")?.addEventListener("click", completeChallenge);
  byId("btn-chal-fail")?.addEventListener("click", failChallenge);
  byId("btn-dismiss-recap")?.addEventListener("click", () => byId("recap-card")?.classList.add("hidden"));

  byId("btn-save-settings")?.addEventListener("click", saveSettings);
  byId("btn-discard-settings")?.addEventListener("click", discardSettings);
  byId("btn-test-conn")?.addEventListener("click", testConnection);
  byId("btn-toggle-apikey")?.addEventListener("click", (e) => toggleSecretVisibility("api_key", e.currentTarget));
  byId("stt-install-btn")?.addEventListener("click", installSelectedSttModel);
  byId("turn-install-btn")?.addEventListener("click", installTurnModel);
  byId("btn-test-tts")?.addEventListener("click", testTTS);
  byId("btn-dismiss-tip")?.addEventListener("click", dismissTip);
  byId("btn-apply-context")?.addEventListener("click", () => applyStreamContext());
  byId("btn-reset-hotkeys")?.addEventListener("click", resetDefaultHotkeys);
  byId("btn-copy-obs")?.addEventListener("click", copyObsUrl);

  byId("btn-reset-mem")?.addEventListener("click", () => safeReset(true, false, false));
  byId("btn-reset-persona")?.addEventListener("click", () => safeReset(true, true, false));
  byId("btn-reset-full")?.addEventListener("click", () => safeReset(true, true, true));

  byId("btn-reset-prompts")?.addEventListener("click", resetAllPrompts);
  byId("btn-save-prompts")?.addEventListener("click", saveSettings);
  byId("btn-refresh-memories")?.addEventListener("click", refreshMemories);
  byId("btn-refresh-dbg-state")?.addEventListener("click", refreshDebugState);
  byId("btn-add-dbg-mem")?.addEventListener("click", addMemory);
  byId("btn-refresh-dbg-mem")?.addEventListener("click", refreshDebugMemory);
  byId("btn-refresh-dbg-viewers")?.addEventListener("click", refreshDebugViewers);

  byId("memories-list")?.addEventListener("click", (e) => {
    const saveBtn = e.target.closest("[data-save-mem]");
    if (saveBtn) saveMemoryEntry(Number(saveBtn.dataset.saveMem));
    const delBtn = e.target.closest("[data-del-mem]");
    if (delBtn) deleteMemoryEntry(Number(delBtn.dataset.delMem));
  });
  byId("memory-list")?.addEventListener("click", (e) => {
    const delBtn = e.target.closest("[data-del-dbg-mem]");
    if (delBtn) deleteMemory(Number(delBtn.dataset.delDbgMem));
  });

  document.addEventListener("keydown", (e) => {
    if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "s") {
      const dirtyBar = byId("dirty-bar");
      if (dirtyBar && !dirtyBar.classList.contains("hidden")) {
        e.preventDefault();
        saveSettings();
      }
    }
  });
}

window.addEventListener("DOMContentLoaded", () => {
  wireEventListeners();
  loadAll();
  connectWS();
  setInterval(pollMicLevel, 400);
});
