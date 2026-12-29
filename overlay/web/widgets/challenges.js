(() => {
  window.OverlayWidgets.register("challenge_update", (p) => {
    const slot = document.getElementById("challenge-slot");
    if (!slot) return;
    const esc = window.OverlayWidgets.escapeHtml;

    if (!p.status || p.status === "none") {
      slot.classList.add("hidden");
      slot.innerHTML = "";
      return;
    }

    slot.classList.remove("hidden");
    const reward = Number(p.reward_usd || 0).toFixed(0);
    let badge = `${Number(p.remaining_sec || 0)}s`;
    if (p.status === "completed") badge = "COMPLETED!";
    if (p.status === "failed") badge = "FAILED";

    slot.innerHTML = `
      <div class="challenge-header">
        <span>BOUNTY ($${reward}): ${esc(p.title || "Challenge")}</span>
        <span>${esc(badge)}</span>
      </div>
      <div>${esc(p.description || "")}</div>
    `;
  });
})();
