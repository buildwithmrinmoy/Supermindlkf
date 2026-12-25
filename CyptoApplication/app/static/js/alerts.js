// Price alerts. They are checked against live prices while the portal is open in any tab.

window.PriceAlerts = {
  forSymbol(symbol) {
    return (NiyamPortal.prefs ? NiyamPortal.prefs.alerts : []).filter((a) => a.symbol === symbol);
  },

  describe(a) {
    return `${a.symbol} ${a.direction === "above" ? "rises to" : "falls to"} ₹${NiyamPortal.fmtPrice(a.price, a.symbol)}`;
  },

  check(tickers) {
    if (!NiyamPortal.prefs) return;
    const hit = NiyamPortal.prefs.alerts.filter((a) => {
      const t = tickers[a.symbol];
      return t && (a.direction === "above" ? t.markPrice >= a.price : t.markPrice <= a.price);
    });
    if (!hit.length) return;
    const ids = new Set(hit.map((a) => a.id));
    for (const a of hit) {
      // Each alert is announced once, even with several tabs open.
      const key = `niyam_alert_${a.id}`;
      if (localStorage.getItem(key)) continue;
      localStorage.setItem(key, "1");
      setTimeout(() => localStorage.removeItem(key), 60000);
      const text = `Price alert: ${this.describe(a)}`;
      NiyamUI.toast(text, "alert");
      if (window.Notification && Notification.permission === "granted") {
        try {
          new Notification("SuperMind LKF", { body: text, tag: a.id });
        } catch (_) {} // some mobile browsers only allow this from a service worker
      }
    }
    NiyamPortal.savePreferences({ alerts: NiyamPortal.prefs.alerts.filter((a) => !ids.has(a.id)) });
  },

  open(symbol) {
    if (!NiyamPortal.prefs) return;
    const dlg = document.createElement("dialog");
    dlg.className = "kite-dialog kite-dialog-sm";
    dlg.setAttribute("aria-labelledby", "alertTitle");
    dlg.innerHTML = `
      <form method="dialog">
        <div class="kd-body">
          <h3 id="alertTitle" class="kd-title">Price alert · ${symbol}</h3>
          <p class="kd-text">Now <span class="num" id="alertNow"></span>. Alerts work while the portal is open.</p>
          <label class="form-group" style="display:block; margin-top:14px;">
            <span class="form-label">Alert me at (₹)</span>
            <input id="alertPrice" type="number" step="any" min="0" class="form-control num" required />
          </label>
          <ul class="alert-list"></ul>
        </div>
        <div class="kd-actions">
          <button type="button" class="btn btn-outline" data-act="close">Close</button>
          <button type="submit" class="btn btn-primary">Add alert</button>
        </div>
      </form>`;
    const now = () => (NiyamPortal.watchlistData[symbol] || {}).markPrice;
    const list = () => {
      dlg.querySelector(".alert-list").innerHTML = this.forSymbol(symbol)
        .map((a) => `<li><span class="num">${this.describe(a)}</span>
          <button type="button" class="btn btn-outline btn-sm" data-remove="${a.id}">Remove</button></li>`)
        .join("");
    };
    dlg.querySelector("#alertNow").textContent = now() ? "₹" + NiyamPortal.fmtPrice(now(), symbol) : "--";
    list();
    dlg.addEventListener("click", async (e) => {
      if (e.target.dataset.act === "close") dlg.close();
      if (e.target.dataset.remove) {
        await NiyamPortal.savePreferences({
          alerts: NiyamPortal.prefs.alerts.filter((a) => a.id !== e.target.dataset.remove),
        });
        list();
      }
    });
    dlg.querySelector("form").addEventListener("submit", async (e) => {
      e.preventDefault();
      const input = dlg.querySelector("#alertPrice");
      const price = Number(input.value);
      if (!now()) return NiyamUI.toast("No live price yet. Try again in a moment.", "error");
      if (NiyamPortal.prefs.alerts.length >= 30) return NiyamUI.toast("You can keep 30 alerts at a time.", "error");
      if (window.Notification && Notification.permission === "default") Notification.requestPermission();
      const id = Math.random().toString(36).slice(2, 12).padEnd(8, "0");
      const direction = price >= now() ? "above" : "below";
      await NiyamPortal.savePreferences({
        alerts: [...NiyamPortal.prefs.alerts, { id, symbol, direction, price }],
      });
      input.value = "";
      list();
    });
    dlg.addEventListener("close", () => dlg.remove());
    document.body.appendChild(dlg);
    dlg.showModal();
  },
};

window.addEventListener("niyam:marketTick", (e) => PriceAlerts.check(e.detail));
