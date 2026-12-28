// Order confirmation window used by every Buy / Sell button. The server does all the maths.

window.OrderWindow = {
  dlg: null,
  state: null,
  seq: 0,
  timers: [],

  // Smallest quantity Niyam accepts at this price, rounded up to the contract step.
  minQuantity(contract, price) {
    if (!contract || !price) return null;
    const need = Math.max(contract.min_qty, (contract.min_notional * 1.01) / price);
    const digits = this.digits(contract);
    return Number((Math.ceil(need / contract.qty_step - 1e-9) * contract.qty_step).toFixed(digits));
  },

  digits(contract) {
    return contract ? Math.max(0, Math.round(-Math.log10(contract.qty_step))) : 3;
  },

  open({ symbol, side, quantity, leverage }) {
    const acct = NiyamPortal.getActiveAccount();
    if (!acct) {
      NiyamUI.toast("Set up your Niyam account first, in My Account.", "error");
      return;
    }
    if (this.dlg) return;
    const cfg = acct.bot_config;
    const contract = NiyamPortal.contractOf(symbol);
    const tick = NiyamPortal.watchlistData[symbol];
    const qty =
      quantity ||
      (cfg.symbol === symbol ? cfg.order_quantity : this.minQuantity(contract, tick && tick.markPrice)) ||
      (contract ? contract.min_qty : 0.001);
    const maxLev = contract ? contract.max_leverage : 25;
    this.state = {
      acct,
      symbol,
      side,
      quantity: qty,
      leverage: Math.min(leverage || cfg.leverage, maxLev),
      maxLev,
      preview: null,
      busy: false,
      failed: false,
    };
    this.build(contract);
    this.dlg.showModal();
    this.refresh();
    this.timers = [setInterval(() => this.refresh(), 4000)];
  },

  build(contract) {
    const s = this.state;
    const dlg = document.createElement("dialog");
    dlg.className = "kite-dialog order-window";
    dlg.setAttribute("aria-labelledby", "owTitle");
    dlg.innerHTML = `
      <form method="dialog" novalidate>
        <header class="ow-head">
          <div>
            <h3 id="owTitle"><span id="owSide"></span> ${s.symbol}</h3>
            <div class="ow-name">${NiyamPortal.escapeHtml(contract ? contract.name : "")} · Market order</div>
          </div>
          <div class="ow-price">
            <div id="owPrice" class="num">--</div>
            <div id="owUsd" class="num ow-usd"></div>
          </div>
        </header>
        <div class="kd-body">
          <div class="ow-row-top">
            <div class="seg-toggle ow-sides">
              <button type="button" class="seg-btn" data-side="LONG">Buy / Long</button>
              <button type="button" class="seg-btn" data-side="SHORT">Sell / Short</button>
            </div>
            <span id="owMode" class="pill"></span>
          </div>
          <div class="ow-fields">
            <label class="form-group">
              <span class="form-label">Quantity (${NiyamPortal.escapeHtml(contract ? contract.base_asset : "")})</span>
              <input id="owQty" type="number" inputmode="decimal" class="form-control num"
                     min="${contract ? contract.min_qty : 0}" step="${contract ? contract.qty_step : "any"}" />
            </label>
            <label class="form-group">
              <span class="form-label"><span>Leverage</span><span>max ${s.maxLev}x</span></span>
              <input id="owLev" type="number" inputmode="numeric" class="form-control num" min="1" max="${s.maxLev}" step="1" />
            </label>
          </div>
          <input id="owLevRange" type="range" min="1" max="${s.maxLev}" aria-label="Leverage" class="ow-range" />
          <dl id="owSummary" class="ow-summary num"></dl>
          <div id="owWarn" class="ow-warn" hidden></div>
          <div id="owError" class="ow-error" role="alert"></div>
        </div>
        <div class="kd-actions">
          <button type="button" class="btn btn-outline" id="owCancel">Cancel</button>
          <button type="submit" class="btn" id="owSubmit" disabled>Checking…</button>
        </div>
      </form>`;
    document.body.appendChild(dlg);
    this.dlg = dlg;
    const el = (id) => dlg.querySelector(`#${id}`);
    el("owQty").value = s.quantity;
    el("owLev").value = el("owLevRange").value = s.leverage;

    let debounce = null;
    const changed = () => {
      s.quantity = parseFloat(el("owQty").value);
      s.leverage = parseInt(el("owLev").value, 10);
      s.preview = null;
      s.failed = false;
      this.render();
      clearTimeout(debounce);
      debounce = setTimeout(() => this.refresh(), 250);
    };
    el("owQty").addEventListener("input", changed);
    el("owLev").addEventListener("input", () => {
      el("owLevRange").value = el("owLev").value || 1;
      changed();
    });
    el("owLevRange").addEventListener("input", () => {
      el("owLev").value = el("owLevRange").value;
      changed();
    });
    dlg.querySelectorAll("[data-side]").forEach((b) =>
      b.addEventListener("click", () => {
        s.side = b.dataset.side;
        changed();
      })
    );
    el("owCancel").addEventListener("click", () => dlg.close());
    dlg.addEventListener("cancel", (e) => {
      if (s.busy) e.preventDefault(); // an order is on its way: keep the result visible
    });
    dlg.querySelector("form").addEventListener("submit", (e) => {
      e.preventDefault();
      this.submit();
    });
    dlg.addEventListener("close", () => {
      clearTimeout(debounce);
      this.timers.forEach(clearInterval);
      this.seq += 1;
      dlg.remove();
      this.dlg = this.state = null;
    });
    this.render();
    el("owQty").focus();
    el("owQty").select();
  },

  payload() {
    const s = this.state;
    return {
      account_id: s.acct.id,
      symbol: s.symbol,
      side: s.side,
      quantity: s.quantity,
      leverage: s.leverage,
    };
  },

  async refresh() {
    const s = this.state;
    if (!s || s.busy || s.failed) return;
    if (!(s.quantity > 0) || !(s.leverage >= 1)) {
      this.setError("Enter a quantity and leverage above zero.");
      return;
    }
    const seq = ++this.seq;
    try {
      const preview = await NiyamPortal.apiFetch("/api/bot/order-preview", {
        method: "POST",
        body: JSON.stringify(this.payload()),
      });
      if (seq !== this.seq || s.busy) return;
      s.preview = preview;
      this.render();
      this.setError(preview.problem || "");
    } catch (err) {
      if (seq !== this.seq) return;
      s.preview = null;
      this.render();
      this.setError(err.message);
    }
  },

  setError(text) {
    if (this.dlg) this.dlg.querySelector("#owError").textContent = text;
  },

  render() {
    const s = this.state;
    const p = s.preview;
    const el = (id) => this.dlg.querySelector(`#${id}`);
    const buy = s.side === "LONG";
    const dry = p ? p.is_dry_run : s.acct.bot_config.dry_run;
    const inr = (v) => NiyamPortal.fmtInr(v);
    this.dlg.classList.toggle("ow-buy", buy);
    this.dlg.classList.toggle("ow-sell", !buy);
    el("owSide").textContent = buy ? "Buy" : "Sell";
    this.dlg.querySelectorAll("[data-side]").forEach((b) => {
      b.classList.toggle("active", b.dataset.side === s.side);
      b.setAttribute("aria-pressed", String(b.dataset.side === s.side));
    });
    el("owMode").className = `pill ${dry ? "pill-neutral" : "pill-live"}`;
    el("owMode").textContent = s.acct.mode === "demo" ? "DEMO · virtual funds" : dry ? "DRY-RUN · no real money" : "LIVE · real money";

    const tick = NiyamPortal.watchlistData[s.symbol];
    const price = p ? p.mark_price : tick && tick.markPrice;
    if (price) {
      el("owPrice").textContent = "₹" + NiyamPortal.fmtPrice(price, s.symbol);
      el("owUsd").textContent = NiyamPortal.fmtUsd(price);
    }
    const rows = [
      ["Order value", p && inr(p.notional)],
      ["Margin needed", p && inr(p.margin)],
      ["Fees, open + close (est.)", p && `${inr(p.round_trip_fee)} · ${p.round_trip_fee_pct_of_margin}% of margin`],
      ["Free balance", p && inr(p.available)],
      ["Free after this order", p && inr(p.available_after)],
      [
        "Liquidation price (est.)",
        p && (p.liquidation_price_est ? "₹" + NiyamPortal.fmtPrice(p.liquidation_price_est, s.symbol) : "Not available"),
      ],
    ];
    el("owSummary").innerHTML = rows
      .map(([k, v]) => `<div><dt>${k}</dt><dd>${v ? NiyamPortal.redNegatives(v) : "--"}</dd></div>`)
      .join("");

    const warn = el("owWarn");
    warn.hidden = !(s.leverage > 10);
    if (!warn.hidden) {
      const move = p && p.liquidation_price_est
        ? (Math.abs(p.liquidation_price_est - p.mark_price) / p.mark_price) * 100
        : 100 / s.leverage;
      warn.textContent = `High risk: at ${s.leverage}x, a move of about ${move.toFixed(1)}% against you can wipe out this margin.`;
    }
    const btn = el("owSubmit");
    btn.className = `btn ${buy ? "btn-primary" : "btn-kite"}`;
    btn.disabled = s.busy || (!s.failed && (!p || Boolean(p.problem)));
    btn.textContent = s.busy
      ? "Placing…"
      : s.failed
        ? "Check again"
        : !p
        ? "Checking…"
        : `Place ${dry ? "dry-run" : "LIVE"} ${buy ? "buy" : "sell"}`;
    el("owCancel").disabled = s.busy;
  },

  async submit() {
    const s = this.state;
    if (s.failed) {
      s.failed = false;
      this.setError("");
      this.render();
      this.refresh();
      return;
    }
    if (s.busy || !s.preview || s.preview.problem) return;
    s.busy = true;
    this.seq += 1;
    this.setError("");
    this.render();
    try {
      const res = await NiyamPortal.apiFetch("/api/bot/manual-order", {
        method: "POST",
        body: JSON.stringify({ ...this.payload(), expect_dry_run: s.preview.is_dry_run }),
      });
      this.dlg.close();
      NiyamUI.toast(
        `${res.is_dry_run ? "Dry-run" : "Live"} ${res.side === "LONG" ? "buy" : "sell"} opened: ` +
          `${res.quantity} ${res.symbol} at ₹${NiyamPortal.fmtPrice(res.entry_price, res.symbol)}`,
        "success"
      );
      window.dispatchEvent(new CustomEvent("niyam:ordersChanged"));
    } catch (err) {
      s.busy = false;
      s.preview = null;
      s.failed = true; // keep the message; a fresh check is needed before another attempt
      this.render();
      this.setError(err.message);
    }
  },
};

// Asks first, then closes one open position. Used by the Positions page and the full-screen chart.
NiyamPortal.exitPosition = async function (p) {
  const ok = await NiyamUI.confirm({
    title: `Exit ${p.symbol} ${p.side}?`,
    message: `This closes ${p.quantity} ${p.symbol} at the market price. ${p.is_dry_run ? "Dry-run: no real money." : "LIVE: this is a real order."}`,
    confirmText: p.is_dry_run ? "Exit dry-run position" : "Exit LIVE position",
    danger: true,
  });
  if (!ok) return;
  try {
    await NiyamPortal.apiFetch("/api/positions/close", {
      method: "POST",
      body: JSON.stringify({ account_id: p.account_id, trade_id: p.trade_id }),
    });
    NiyamUI.toast(`${p.symbol} closed.`, "success");
  } catch (err) {
    NiyamUI.toast(err.message, "error");
  }
  window.dispatchEvent(new CustomEvent("niyam:ordersChanged"));
};
