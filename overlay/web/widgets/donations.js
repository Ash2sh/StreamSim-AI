(() => {
  window.OverlayWidgets.register("donation_show", (p) => {
    const slot = document.getElementById("donation-slot");
    if (!slot) return;
    const esc = window.OverlayWidgets.escapeHtml;
    const tier = esc(p.tier || "tier1");
    const amount = Number(p.amount || 0).toFixed(2);
    const gifUrl = esc(p.gif_url || "/assets/gifs/tier1_clap.webp");

    slot.className = `donation-slot ${tier}`;
    slot.innerHTML = `
      <img class="donation-gif" src="${gifUrl}" alt="donation" />
      <div class="donation-title">${esc(p.user || "Anonymous")} donated $${amount}!</div>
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
