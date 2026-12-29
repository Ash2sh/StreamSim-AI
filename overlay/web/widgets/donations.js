(() => {
  window.OverlayWidgets.register("donation_show", (p) => {
    const slot = document.getElementById("donation-slot");
    if (!slot) return;
    const esc = window.OverlayWidgets.escapeHtml;
    const tier = esc(p.tier || "tier1");
    const amount = Number(p.amount || 0).toFixed(0);
    const gifUrl = esc(p.gif_url || "/assets/gifs/tier1_clap.webp");
    const user = esc(p.user || "Anonymous").toUpperCase();

    slot.className = `donation-slot ${tier}`;
    slot.innerHTML = `
      <img class="donation-gif" src="${gifUrl}" alt="donation" />
      <div class="donation-title">${user} - $${amount}</div>
      <div class="donation-text">${esc(p.text || "")}</div>
    `;
  });

  window.OverlayWidgets.register("donation_hide", () => {
    const slot = document.getElementById("donation-slot");
    if (slot) {
      slot.classList.add("hidden");
      slot.innerHTML = "";
    }
  });
})();
