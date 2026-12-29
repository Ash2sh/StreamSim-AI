(() => {
  const MAX_CHAT_NODES = 40;
  const VALID_BADGES = new Set(["mod", "vip", "sub", "prime", "founder"]);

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

    const badgesHtml = (msg.badges || [])
      .filter((b) => VALID_BADGES.has(b))
      .slice(0, 3)
      .map((b) => `<img class="chat-badge" src="/assets/badges/${esc(b)}.svg" alt="${esc(b)}" />`)
      .join("");

    const color = esc(msg.color || "#9147FF");
    const user = esc(msg.user || "Viewer");
    const bodyHtml = renderTextWithEmotes(msg.text || "");

    row.innerHTML = `${badgesHtml}<span class="chat-user" style="color:${color}">${user}:</span><span class="chat-text">${bodyHtml}</span>`;
    feed.appendChild(row);

    while (feed.children.length > MAX_CHAT_NODES) {
      feed.removeChild(feed.firstElementChild);
    }
  });
})();
