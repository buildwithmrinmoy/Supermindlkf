// Full-screen chart: the same chart, plus what is needed to decide on a trade and act on it.

window.ChartFull = {
  POLL_MS: 5000,
  PANEL_KEY: "niyam_chart_panel_hidden",
  TIMEFRAMES: ["5m", "15m", "1h", "4h"],
  active: false,
  symbol: null,
  interval: null,
  data: null, // /api/market/decision for this.symbol
  dataError: false,
  positions: null, // open positions of the active account, null until loaded
  inerted: [],
  timer: null,

  init({ symbol, interval, summary }) {
    this.current = { symbol, interval, summary };
    this.card = document.getElementById("chartCard");
    this.el = (id) => document.getElementById(id);

    this.el("cfOpen").addEventListener("click", () => this.enter());
    this.el("cfExit").addEventListener("click", () => this.exit());
    this.el("cfPanelBtn").addEventListener("click", () => {
      const hidden = !this.card.classList.contains("cf-no-panel");
      localStorage.setItem(this.PANEL_KEY, hidden ? "1" : "");
      this.showPanel(!hidden);
    });
    this.el("cfAlert").addEventListener("click", () => PriceAlerts.open(this.current.symbol()));
    this.el("cfReset").addEventListener("click", () => PriceChart.resetView());
    this.el("cfZoomIn").addEventListener("click", () => PriceChart.zoom(0.7));
    this.el("cfZoomOut").addEventListener("click", () => PriceChart.zoom(1.4));
    this.el("cfSymbol").addEventListener("change", (e) => NiyamPortal.selectSymbol(e.target.value));
    this.card.querySelectorAll("[data-trade]").forEach((b) =>
      b.addEventListener("click", () => OrderWindow.open({ symbol: this.current.symbol(), side: b.dataset.trade }))
    );
    this.el("cfPosition").addEventListener("click", (e) => {
      const btn = e.target.closest("[data-close-trade]");
      if (btn) this.exitTrade(Number(btn.dataset.closeTrade), btn);
    });

    document.addEventListener("keydown", (e) => {
      if (e.ctrlKey || e.metaKey || e.altKey || e.repeat || document.querySelector("dialog[open]")) return;
      if (e.key === "Escape" && this.active) this.exit();
      else if (e.key.toLowerCase() === "f" && !e.target.closest("input, select, textarea")) {
        e.preventDefault();
        if (this.active) this.exit();
        else this.enter();
      }
    });
    document.addEventListener("fullscreenchange", () => {
      // Esc leaves the browser's full screen first. Keep the view while an order window is open.
      if (!document.fullscreenElement && this.active && !document.querySelector("dialog[open]")) this.exit();
    });
    window.addEventListener("popstate", () => this.active && this.exit(true)); // phone back button
    for (const name of ["niyam:ordersChanged", "niyam:accountChanged"]) {
      window.addEventListener(name, () => {
        if (!this.active) return;
        if (name === "niyam:accountChanged") this.positions = null;
        this.load();
      });
    }
    for (const name of ["niyam:marketTick", "niyam:candles", "niyam:contracts"]) {
      window.addEventListener(name, () => this.active && this.render());
    }
    window.addEventListener("niyam:symbolSelected", () => this.active && this.load());
  },

  enter() {
    if (this.active) return;
    this.active = true;
    document.body.classList.add("chart-full");
    this.setInert(true);
    this.showPanel(!localStorage.getItem(this.PANEL_KEY));
    history.pushState({ chartFull: true }, "");
    // The overlay already fills the page. Real full screen is a bonus where it is supported.
    const root = document.documentElement;
    if (root.requestFullscreen) root.requestFullscreen().catch(() => {});
    this.positions = null;
    this.data = null;
    this.load();
    this.timer = setInterval(() => !document.hidden && this.load(), this.POLL_MS);
    this.el("cfExit").focus({ preventScroll: true });
  },

  exit(fromBackButton = false) {
    if (!this.active) return;
    this.active = false;
    clearInterval(this.timer);
    document.body.classList.remove("chart-full");
    this.setInert(false);
    PriceChart.setLevels([]);
    if (document.fullscreenElement) document.exitFullscreen().catch(() => {});
    if (!fromBackButton) history.back();
    this.el("cfOpen").focus({ preventScroll: true });
    this.card.scrollIntoView({ block: "nearest" });
  },

  showPanel(visible) {
    this.card.classList.toggle("cf-no-panel", !visible);
    this.el("cfPanelBtn").textContent = visible ? "Hide panel" : "Show panel";
    this.el("cfPanelBtn").setAttribute("aria-expanded", String(visible));
  },

  // Keyboard and screen readers must not reach the page behind the chart.
  setInert(on) {
    if (!on) {
      this.inerted.forEach((el) => (el.inert = false));
      this.inerted = [];
      return;
    }
    for (let node = this.card; node !== document.body; node = node.parentElement) {
      for (const el of node.parentElement.children) {
        if (el === node || el.inert || el.matches("script, dialog, .toast-box, .idle-warning")) continue;
        el.inert = true;
        this.inerted.push(el);
      }
    }
  },

  async load() {
    const symbol = this.current.symbol();
    const accountId = NiyamPortal.activeAccountId;
    if (symbol !== this.symbol) {
      this.symbol = symbol;
      this.data = null;
      this.dataError = false;
    }
    this.render();
    const stillHere = () => this.active && symbol === this.current.symbol();
    await Promise.all([
      NiyamPortal.apiFetch(`/api/market/decision/${symbol}`)
        .then((data) => {
          if (!stillHere()) return;
          this.data = data;
          this.dataError = false;
        })
        .catch(() => {
          // Old values must not look live, so they are cleared.
          if (!stillHere()) return;
          this.data = null;
          this.dataError = true;
        }),
      accountId &&
        NiyamPortal.apiFetch(`/api/positions/open?account_id=${accountId}`)
          .then((res) => {
            if (accountId === NiyamPortal.activeAccountId) this.positions = res.positions;
          })
          .catch(() => {
            if (accountId === NiyamPortal.activeAccountId) this.positions = null;
          }),
    ]);
    if (stillHere()) this.render();
  },

  async exitTrade(tradeId, btn) {
    const p = (this.positions || []).find((x) => x.trade_id === tradeId);
    if (!p) return;
    btn.disabled = true;
    await NiyamPortal.exitPosition(p);
    btn.disabled = false;
  },

  render() {
    if (!this.active) return;
    this.renderHeader();
    this.renderPosition();
    this.renderSignal();
    this.renderReadings();
    this.renderAccount();
    this.renderLevels();
  },

  put(id, html) {
    // Rewriting unchanged markup would drop focus and a half-finished click.
    const el = this.el(id);
    if (el._html === html) return;
    el._html = html;
    const focused = el.contains(document.activeElement) ? document.activeElement.dataset.closeTrade : null;
    el.innerHTML = html;
    if (focused) el.querySelector(`[data-close-trade="${focused}"]`)?.focus();
  },

  row(label, value, note = "") {
    return `<div class="cf-row"><span class="cf-label">${label}</span>
      <span class="cf-value num">${value}${note ? `<small>${note}</small>` : ""}</span></div>`;
  },

  // "₹9,620 Cr", "₹45.2 L"
  bigInr(v) {
    if (!v) return "--";
    const [size, unit] = v >= 1e7 ? [1e7, " Cr"] : v >= 1e5 ? [1e5, " L"] : [1, ""];
    return `₹${(v / size).toLocaleString("en-IN", { maximumFractionDigits: v / size >= 100 ? 0 : 1 })}${unit}`;
  },

  tick() {
    return NiyamPortal.watchlistData[this.current.symbol()] || null;
  },

  // Today's range including the price on screen, so the price can never be outside it.
  range() {
    const t = this.tick();
    if (!this.data || !this.data.high_24h || !this.data.low_24h) return null;
    const now = t ? t.markPrice : null;
    return {
      now,
      high: Math.max(this.data.high_24h, now || 0),
      low: now ? Math.min(this.data.low_24h, now) : this.data.low_24h,
    };
  },

  renderHeader() {
    const symbol = this.current.symbol();
    const P = NiyamPortal;
    const price = (v) => (v ? `₹${P.fmtPrice(v, symbol)}` : "--");

    const watched = [...new Set([symbol, ...(P.prefs ? P.prefs.watchlist : [])])];
    const others = Object.keys(P.contracts).filter((s) => !watched.includes(s)).sort();
    const options = (list) => list.map((s) => `<option value="${s}">${s}</option>`).join("");
    const html = `<optgroup label="Market Watch">${options(watched)}</optgroup>
      ${others.length ? `<optgroup label="All scrips">${options(others)}</optgroup>` : ""}`;
    const select = this.el("cfSymbol");
    if (select._html !== html && document.activeElement !== select) {
      select._html = html;
      select.innerHTML = html;
    }
    if (document.activeElement !== select || select.value === "") select.value = symbol;

    const t = this.tick();
    const r = this.range();
    const volume = this.bigInr(t && t.volume);
    const change = t ? P.fmtPct(t.priceChangePercent) : "--";
    const stats = [
      ["24h change", `<span class="${t ? P.tone(t.priceChangePercent) : ""}">${change}</span>`],
      ["24h high", price(r && r.high)],
      ["24h low", price(r && r.low)],
      ["24h volume", volume],
      ["Funding", P.redNegatives(t && t.fundingRate !== null && t.fundingRate !== undefined ? P.fmtPct(t.fundingRate * 100, 4, false) : "--")],
    ];
    this.put("cfStats", stats.map(([k, v]) => `<div><small>${k}</small><strong class="num">${v}</strong></div>`).join(""));

    const acct = P.getActiveAccount();
    const mode = this.el("cfMode");
    const dry = acct ? acct.bot_config.dry_run : null;
    mode.hidden = dry === null;
    mode.className = `pill ${dry ? "pill-neutral" : "pill-live"}`;
    mode.textContent = dry ? "DRY-RUN · no real money" : "LIVE · real money";
  },

  renderPosition() {
    const symbol = this.current.symbol();
    const P = NiyamPortal;
    if (this.positions === null) return this.put("cfPosition", `<p class="cf-note">Loading your position</p>`);
    const mine = this.positions.filter((p) => p.symbol === symbol);
    if (!mine.length) {
      const n = this.positions.length;
      return this.put(
        "cfPosition",
        `<p class="cf-note">No open position on ${symbol}.${n ? ` ${n} open on other scrips.` : ""}</p>`
      );
    }
    const price = (v) => (v ? `₹${P.fmtPrice(v, symbol)}` : "--");
    const money = (v) => (v === null ? "--" : `<span class="${P.tone(v)}">${P.fmtInr(v, true)}</span>`);
    this.put(
      "cfPosition",
      mine
        .map(
          (p) => `<div class="cf-pos">
        <div class="cf-pos-head">
          <span class="pill ${p.side === "LONG" ? "pill-green" : "pill-red"}">${p.side === "LONG" ? "BUY / LONG" : "SELL / SHORT"}</span>
          <span class="pill ${p.is_dry_run ? "pill-neutral" : "pill-live"}">${p.is_dry_run ? "DRY-RUN" : "LIVE"}</span>
        </div>
        <div class="cf-pnl num">${money(p.pnl_unrealized)}
          <small class="${P.tone(p.roe_pct)}">${P.fmtPct(p.roe_pct)}</small></div>
        ${this.row("After fees (est.)", money(p.pnl_net_est))}
        ${this.row("Quantity", `${P.redNegatives(P.fmtQty(p.quantity, p.side))} · ${p.leverage}x`)}
        ${this.row("Entry price", price(p.entry_price))}
        ${this.row("Liquidation (est.)", price(p.liquidation_price_est))}
        <button type="button" class="btn btn-kite btn-block" data-close-trade="${p.trade_id}">Exit position</button>
      </div>`
        )
        .join("")
    );
  },

  renderSignal() {
    const symbol = this.current.symbol();
    const summary = this.current.summary();
    const botSymbol = summary && summary.active_account.symbol;
    // The bot's own scrip uses the bot's own reading, so this and the dashboard card agree.
    const s = botSymbol === symbol ? summary.stage1 : this.data && this.data.signal;
    if (!s) {
      return this.put("cfSignal", `<p class="cf-note">${this.dataError ? "Live data did not load. Trying again." : "Loading the score"}</p>`);
    }
    const [text, tone] = { LONG: ["BUY", "cf-buy"], SHORT: ["SELL", "cf-sell"], HOLD: ["HOLD", ""] }[s.decision];
    const dots = (n) => Array.from({ length: s.explained.max }, (_, i) => `<i class="${i < n ? "on" : ""}"></i>`).join("");
    this.put(
      "cfSignal",
      `<div class="cf-signal ${tone}"><strong>${text}</strong>
        <div class="num">
          <div>Buy ${s.scores.long} of ${s.explained.max} <span class="score-dots" aria-hidden="true">${dots(s.scores.long)}</span></div>
          <div>Sell ${s.scores.short} of ${s.explained.max} <span class="score-dots" aria-hidden="true">${dots(s.scores.short)}</span></div>
        </div></div>
      <p class="cf-note">${NiyamPortal.escapeHtml(s.explained.reason_text)}</p>
      ${botSymbol && botSymbol !== symbol ? `<p class="cf-note">The bot itself trades only ${botSymbol}.</p>` : ""}`
    );
  },

  // Readings of the candles on screen. Null while the chart still shows something else.
  readings() {
    const symbol = this.current.symbol();
    if (PriceChart.key !== `${symbol}:${this.current.interval()}`) return null;
    const c = PriceChart.candles;
    const last = (values) => (values.length ? values[values.length - 1] : null);
    const close = c.map((x) => x.close);
    const fast = last(Indicators.ema(close, 9));
    const slow = last(Indicators.ema(close, 21));
    const closed = c.slice(-21, -1); // the newest candle is still filling up
    const before = closed.slice(0, -1);
    const usual = before.reduce((sum, x) => sum + x.volume, 0) / (before.length || 1);
    return {
      price: last(close),
      rsi: last(Indicators.rsi(close, 14)),
      spread: fast === null || slow === null ? null : ((fast - slow) / slow) * 100,
      hist: last(Indicators.macd(close, 12, 26, 9).hist),
      atr: last(Indicators.atr(c, 14)),
      volume: closed.length === 20 && usual > 0 ? closed[19].volume / usual : null,
    };
  },

  renderReadings() {
    const P = NiyamPortal;
    const symbol = this.current.symbol();
    this.el("cfInterval").textContent = this.current.interval();
    const trends = (this.data && this.data.trends) || {};
    const chip = { LONG: ["Up", "pill-green"], SHORT: ["Down", "pill-red"], FLAT: ["Flat", "pill-neutral"] };
    this.put(
      "cfTrends",
      this.TIMEFRAMES.map((i) => {
        const [text, cls] = chip[trends[i]] || ["--", "pill-neutral"];
        return `<div><small>${i}</small><span class="pill ${cls}">${text}</span></div>`;
      }).join("")
    );

    const m = this.readings() || {};
    const has = (v) => v !== null && v !== undefined;
    const t = this.tick();
    const atp = this.data && this.data.atp_1h;
    const gap = t && atp ? (t.markPrice / atp - 1) * 100 : null;
    const atpState =
      t && atp
        ? t.markPrice > atp
          ? '<span class="atp-teji">Teji</span> · '
          : t.markPrice < atp
          ? '<span class="atp-mandi">Mandi</span> · '
          : ""
        : "";
    const spread = has(m.spread) ? P.round(m.spread, 2) : null;
    this.put(
      "cfReadings",
      [
        this.row(
          "EMA 9 vs 21",
          P.redNegatives(P.fmtPct(m.spread)),
          !has(spread) ? "" : spread > 0.15 ? "Rising" : spread < -0.15 ? "Falling" : "Flat"
        ),
        this.row("RSI 14", has(m.rsi) ? m.rsi.toFixed(1) : "--", !has(m.rsi) ? "" : m.rsi > 70 ? "Overbought" : m.rsi < 30 ? "Oversold" : "Normal"),
        this.row("MACD", has(m.hist) ? (m.hist > 0 ? "Above signal" : m.hist < 0 ? "Below signal" : "At signal") : "--"),
        this.row("Usual candle move", has(m.atr) && m.price ? `₹${P.fmtPrice(m.atr, symbol)}` : "--", has(m.atr) && m.price ? P.fmtPct((m.atr / m.price) * 100, 2, false) : ""),
        this.row("Volume, last candle", has(m.volume) ? `${m.volume.toFixed(1)}x usual` : "--"),
        this.row("Price vs 1h average", P.redNegatives(P.fmtPct(gap)), !has(gap) ? "" : `${atpState}Avg ₹${P.fmtPrice(atp, symbol)}`),
      ].join("")
    );

    const r = this.range();
    const place = r && r.now && r.high > r.low ? ((r.now - r.low) / (r.high - r.low)) * 100 : null;
    this.put(
      "cfRange",
      `<div class="cf-label">Place in 24h range <strong class="num">${place === null ? "--" : `${Math.round(place)}%`}</strong></div>
      <div class="cf-track">${place === null ? "" : `<i style="left:${place.toFixed(1)}%"></i>`}</div>
      <div class="cf-ends num"><span>${r ? `₹${P.fmtPrice(r.low, symbol)}` : "--"}</span><span>${r ? `₹${P.fmtPrice(r.high, symbol)}` : "--"}</span></div>`
    );
  },

  renderAccount() {
    const summary = this.current.summary();
    const a = summary && summary.active_account;
    const P = NiyamPortal;
    const known = a && a.id === P.activeAccountId;
    this.put(
      "cfAccount",
      this.row("Margin available", known ? P.redNegatives(P.fmtInr(a.free_margin)) : "--") +
        this.row("Margin used", known ? P.fmtInr(a.allocated_margin) : "--")
    );
  },

  renderLevels() {
    const symbol = this.current.symbol();
    if (PriceChart.symbol !== symbol) return PriceChart.setLevels([]);
    const levels = [];
    for (const p of (this.positions || []).filter((x) => x.symbol === symbol)) {
      levels.push({ price: p.entry_price, color: "#4184F3", title: p.side === "LONG" ? "Buy entry" : "Sell entry" });
      if (p.liquidation_price_est) levels.push({ price: p.liquidation_price_est, color: "#D32F2F", title: "Liquidation (est.)" });
    }
    for (const a of PriceAlerts.forSymbol(symbol)) levels.push({ price: a.price, color: "#F57C00", title: "Alert" });
    PriceChart.setLevels(levels);
  },
};
