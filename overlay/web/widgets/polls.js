(() => {
  window.OverlayWidgets.register("poll_update", (p) => {
    const slot = document.getElementById("poll-slot");
    if (!slot) return;
    if (!p || !Array.isArray(p.options) || p.options.length === 0) {
      slot.classList.add("hidden");
      slot.innerHTML = "";
      return;
    }

    const esc = window.OverlayWidgets.escapeHtml;
    const pcts = Array.isArray(p.percentages) ? p.percentages : [];
    const votes = Array.isArray(p.votes) ? p.votes : [];
    const ended = Boolean(p.ended);
    const winnerIdx = typeof p.winner_index === "number" ? p.winner_index : -1;
    const statusText = ended
      ? `FINAL • ${Number(p.total_votes || 0)} votes`
      : `POLL • ${Number(p.remaining_sec || 0)}s`;

    const optionsHtml = p.options
      .map((opt, idx) => {
        const pct = Math.max(0, Math.min(100, Number(pcts[idx] ?? 0)));
        const count = Number(votes[idx] ?? 0);
        const isWinner = ended && idx === winnerIdx;
        const scale = (pct / 100).toFixed(2);
        return `
          <div class="poll-option${isWinner ? " is-winner" : ""}">
            <div class="poll-bar-fill" style="transform: scaleX(${scale});"></div>
            <div class="poll-option-row">
              <span class="poll-option-label">${idx + 1}. ${esc(opt)}</span>
              <span class="poll-option-pct">${pct}% (${count})</span>
            </div>
          </div>
        `;
      })
      .join("");

    slot.innerHTML = `
      <div class="poll-card${ended ? " is-ended" : ""}">
        <div class="poll-head">
          <span class="poll-badge">${esc(statusText)}</span>
        </div>
        <div class="poll-question">${esc(p.question || "Poll")}</div>
        <div class="poll-options">${optionsHtml}</div>
      </div>
    `;
    slot.classList.remove("hidden");
  });

  window.OverlayWidgets.register("poll_clear", () => {
    const slot = document.getElementById("poll-slot");
    if (!slot) return;
    slot.classList.add("hidden");
    slot.innerHTML = "";
  });
})();
