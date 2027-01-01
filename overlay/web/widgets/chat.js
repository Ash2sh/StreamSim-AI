(() => {
  const MAX_CHAT_NODES = 40;
  const MAX_TRACKED_USERS = 200;
  const VALID_BADGES = new Set(["mod", "vip", "sub", "prime", "founder"]);
  const VALID_PAINTS = new Set(["sunset", "cyber", "aurora", "gold", "neon"]);
  const HEX_COLOR_RE = /^#[0-9a-fA-F]{3,8}$/;
  const MENTION_RE = /^([(\["']*)(@[A-Za-z0-9_]{2,32})([.,!?:;)\]"']*)$/;
  const LEADING_MENTION_RE = /^@([A-Za-z0-9_]{2,32})\b/;
  const userColors = new Map();
  const recentMessages = new Map();
  let cachedEmotesRef = null;
  let cachedLowerEmotes = new Map();

  function getLowerEmotesMap(emotes) {
    if (emotes === cachedEmotesRef) return cachedLowerEmotes;
    const nextMap = new Map();
    for (const key of Object.keys(emotes)) {
      if (key.length >= 4) {
        nextMap.set(key.toLowerCase(), key);
      }
    }
    cachedEmotesRef = emotes;
    cachedLowerEmotes = nextMap;
    return nextMap;
  }

  function sanitizeColor(color) {
    const raw = String(color || "").trim();
    return HEX_COLOR_RE.test(raw) ? raw : "#9147FF";
  }

  function rememberUser(username, color, text) {
    const key = String(username || "").trim().toLowerCase();
    if (!key) return;
    if (userColors.has(key)) {
      userColors.delete(key);
    } else if (userColors.size >= MAX_TRACKED_USERS) {
      const oldest = userColors.keys().next().value;
      if (oldest !== undefined) userColors.delete(oldest);
    }
    userColors.set(key, sanitizeColor(color));

    if (recentMessages.has(key)) {
      recentMessages.delete(key);
    } else if (recentMessages.size >= MAX_TRACKED_USERS) {
      const oldestMsg = recentMessages.keys().next().value;
      if (oldestMsg !== undefined) recentMessages.delete(oldestMsg);
    }
    recentMessages.set(key, { user: String(username || "").trim(), text: String(text || "") });
  }

  function renderTextWithEmotes(text) {
    const emotes = window.OverlayWidgets.getEmotes();
    const lowerEmotes = getLowerEmotesMap(emotes);
    function resolveEmoteKey(tok) {
      if (Object.prototype.hasOwnProperty.call(emotes, tok)) return tok;
      if (tok.length >= 4 && tok !== tok.toLowerCase()) {
        const canon = lowerEmotes.get(tok.toLowerCase());
        if (canon && Object.prototype.hasOwnProperty.call(emotes, canon)) return canon;
      }
      return null;
    }

    const zwSet =
      typeof window.OverlayWidgets.getZeroWidthEmotes === "function"
        ? window.OverlayWidgets.getZeroWidthEmotes()
        : new Set();
    const esc = window.OverlayWidgets.escapeHtml;
    const tokens = String(text || "").split(/(\s+)/);

    const out = [];
    for (let i = 0; i < tokens.length; i++) {
      const tok = tokens[i];
      const baseKey = resolveEmoteKey(tok);
      if (baseKey) {
        const url = esc(emotes[baseKey]);
        const baseImg = `<img class="chat-emote" src="${url}" alt="${esc(baseKey)}" title="${esc(baseKey)}" />`;
        const zwOverlays = [];
        let lookahead = i + 1;
        while (lookahead + 1 < tokens.length && /^\s+$/.test(tokens[lookahead])) {
          const nextKey = resolveEmoteKey(tokens[lookahead + 1]);
          if (nextKey && zwSet.has(nextKey)) {
            const zwUrl = esc(emotes[nextKey]);
            zwOverlays.push(
              `<img class="chat-emote chat-emote-zw" src="${zwUrl}" alt="${esc(nextKey)}" title="${esc(nextKey)}" />`
            );
            lookahead += 2;
          } else {
            break;
          }
        }
        if (zwOverlays.length > 0) {
          i = lookahead - 1;
          out.push(`<span class="chat-emote-stack">${baseImg}${zwOverlays.join("")}</span>`);
        } else {
          out.push(baseImg);
        }
        continue;
      }
      const m = MENTION_RE.exec(tok);
      if (m) {
        const [, prefix, mention, suffix] = m;
        const knownColor = userColors.get(mention.slice(1).toLowerCase());
        const styleAttr = knownColor ? ` style="color:${esc(knownColor)}"` : "";
        out.push(`${esc(prefix)}<span class="chat-mention"${styleAttr}>${esc(mention)}</span>${esc(suffix)}`);
        continue;
      }
      out.push(esc(tok));
    }
    return out.join("");
  }

  window.OverlayWidgets.register("chat_message", (msg) => {
    const feed = document.getElementById("chat-feed");
    if (!feed) return;

    const esc = window.OverlayWidgets.escapeHtml;
    const rawText = String(msg.text || "");
    const isAction = rawText.startsWith("/me ") && rawText.length > 4;
    const displayText = isAction ? rawText.slice(4) : rawText;

    const row = document.createElement("div");
    row.className = `chat-line${msg.is_echo ? " is-echo" : ""}${isAction ? " is-action" : ""}`;
    if (msg.msg_id) row.dataset.msgId = String(msg.msg_id);

    const badgesHtml = (msg.badges || [])
      .filter((b) => VALID_BADGES.has(b))
      .slice(0, 3)
      .map((b) => `<img class="chat-badge" src="/assets/badges/${esc(b)}.svg" alt="${esc(b)}" />`)
      .join("");

    const safeColor = sanitizeColor(msg.color);
    const paint = VALID_PAINTS.has(msg.name_paint) ? ` paint-${msg.name_paint}` : "";
    const color = esc(safeColor);
    const userName = String(msg.user || "Viewer");
    const userEsc = esc(userName);

    let replyHdrHtml = "";
    if (!isAction && !msg.is_echo) {
      const lm = LEADING_MENTION_RE.exec(displayText.trim());
      if (lm) {
        const targetKey = lm[1].toLowerCase();
        const prev = recentMessages.get(targetKey);
        if (prev && targetKey !== userName.trim().toLowerCase()) {
          const snippet = prev.text.length > 44 ? `${prev.text.slice(0, 41)}...` : prev.text;
          replyHdrHtml = `<div class="chat-reply-hdr">Replying to @${esc(prev.user)}: ${esc(snippet)}</div>`;
        }
      }
    }

    rememberUser(userName, safeColor, displayText);
    const bodyHtml = renderTextWithEmotes(displayText);
    const userHtml = `<span class="chat-user${paint}" style="color:${color}">${userEsc}${isAction ? "" : ":"}</span>`;
    const textStyle = isAction ? ` style="color:${color}"` : "";

    row.innerHTML = `${replyHdrHtml}<div class="chat-main">${badgesHtml}${userHtml}<span class="chat-text"${textStyle}>${bodyHtml}</span></div>`;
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
