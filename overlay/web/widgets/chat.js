(() => {
  const MAX_CHAT_NODES = 40;
  const MAX_TRACKED_USERS = 200;
  const VALID_BADGES = new Set(["mod", "vip", "sub", "prime", "founder"]);
  const HEX_COLOR_RE = /^#[0-9a-fA-F]{3,8}$/;
  const MENTION_RE = /^([(\["']*)(@[A-Za-z0-9_]{2,32})([.,!?:;)\]"']*)$/;
  const userColors = new Map();

  function sanitizeColor(color) {
    const raw = String(color || "").trim();
    return HEX_COLOR_RE.test(raw) ? raw : "#9147FF";
  }

  function rememberUserColor(username, color) {
    const key = String(username || "").trim().toLowerCase();
    if (!key) return;
    if (userColors.has(key)) {
      userColors.delete(key);
    } else if (userColors.size >= MAX_TRACKED_USERS) {
      const oldest = userColors.keys().next().value;
      if (oldest !== undefined) userColors.delete(oldest);
    }
    userColors.set(key, sanitizeColor(color));
  }

  function renderTextWithEmotes(text) {
    const emotes = window.OverlayWidgets.getEmotes();
    const esc = window.OverlayWidgets.escapeHtml;
    const tokens = String(text || "").split(/(\s+)/);
    return tokens
      .map((tok) => {
        if (Object.prototype.hasOwnProperty.call(emotes, tok)) {
          const url = esc(emotes[tok]);
          return `<img class="chat-emote" src="${url}" alt="${esc(tok)}" title="${esc(tok)}" />`;
        }
        const m = MENTION_RE.exec(tok);
        if (m) {
          const [, prefix, mention, suffix] = m;
          const knownColor = userColors.get(mention.slice(1).toLowerCase());
          const styleAttr = knownColor ? ` style="color:${esc(knownColor)}"` : "";
          return `${esc(prefix)}<span class="chat-mention"${styleAttr}>${esc(mention)}</span>${esc(suffix)}`;
        }
        return esc(tok);
      })
      .join("");
  }

  window.OverlayWidgets.register("chat_message", (msg) => {
    const feed = document.getElementById("chat-feed");
    if (!feed) return;

    const esc = window.OverlayWidgets.escapeHtml;
    const row = document.createElement("div");
    row.className = `chat-line${msg.is_echo ? " is-echo" : ""}`;
    if (msg.msg_id) row.dataset.msgId = String(msg.msg_id);

    const badgesHtml = (msg.badges || [])
      .filter((b) => VALID_BADGES.has(b))
      .slice(0, 3)
      .map((b) => `<img class="chat-badge" src="/assets/badges/${esc(b)}.svg" alt="${esc(b)}" />`)
      .join("");

    const safeColor = sanitizeColor(msg.color);
    rememberUserColor(msg.user, safeColor);
    const color = esc(safeColor);
    const user = esc(msg.user || "Viewer");
    const bodyHtml = renderTextWithEmotes(msg.text || "");

    row.innerHTML = `${badgesHtml}<span class="chat-user" style="color:${color}">${user}:</span><span class="chat-text">${bodyHtml}</span>`;
    feed.appendChild(row);

    while (feed.children.length > MAX_CHAT_NODES) {
      feed.removeChild(feed.firstElementChild);
    }
  });

  window.OverlayWidgets.register("chat_delete", (payload) => {
    const feed = document.getElementById("chat-feed");
    const msgId = payload && payload.msg_id ? String(payload.msg_id) : "";
    if (!feed || !msgId) return;
    const row = feed.querySelector(`[data-msg-id="${msgId.replace(/"/g, "")}"]`);
    if (!row) return;
    const textEl = row.querySelector(".chat-text");
    if (textEl) {
      textEl.innerHTML = '<span class="chat-deleted">&lt;message deleted&gt;</span>';
    }
  });
})();
