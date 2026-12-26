// MarketWatch sidebar: scrip search over every Niyam INR contract and a saved watchlist.

Object.assign(NiyamPortal, {
  contracts: {},
  prefs: null,
  usdInr: null,
  openPositions: {}, // symbol -> signed quantity of the active account
  mwCursor: -1,
  _watchlistBusy: false,

  contractOf(symbol) {
    return this.contracts[symbol] || null;
  },

  async loadContracts() {
    try {
      const res = await this.apiFetch("/api/market/contracts");
      this.contracts = Object.fromEntries(res.contracts.map((c) => [c.symbol, c]));
      window.dispatchEvent(new CustomEvent("niyam:contracts"));
    } catch (_) {
      setTimeout(() => this.loadContracts(), 30000);
    }
    this.renderMarketWatch();
  },

  async loadPreferences() {
    this.prefs = await this.apiFetch("/api/preferences");
  },

  // Saved settings are optional: prices, chart and orders must work without them.
  async loadPreferencesOrRetry(firstTry = true) {
    try {
      await this.loadPreferences();
      if (!firstTry) {
        this.renderMarketWatch();
        this.renderMwSettings();
        window.dispatchEvent(new CustomEvent("niyam:prefsLoaded"));
      }
    } catch (_) {
      if (firstTry) NiyamUI.toast("Your saved settings did not load. Using the defaults for now.", "error");
      setTimeout(() => this.loadPreferencesOrRetry(false), 15000);
    }
  },

  async savePreferences(changes) {
    // Saving now would replace the stored settings with defaults.
    if (!this.prefs) {
      NiyamUI.toast("Your saved settings have not loaded yet. Try again in a moment.", "error");
      return;
    }
    const before = this.prefs;
    this.prefs = { ...this.prefs, ...changes };
    this.renderMarketWatch();
    let ok = true;
    try {
      this.prefs = await this.apiFetch("/api/preferences", {
        method: "PATCH",
        body: JSON.stringify(changes),
      });
      localStorage.setItem("niyam_prefs_saved", String(Date.now())); // other tabs reload
    } catch (err) {
      this.prefs = before;
      ok = false;
      NiyamUI.toast(err.message, "error");
    }
    this.renderMarketWatch();
    return ok;
  },

  watchlist() {
    return this.prefs ? this.prefs.watchlist : ["BTCINR", "ETHINR", "SOLINR", "BNBINR"];
  },

  mwSettings() {
    return this.prefs
      ? this.prefs.market_watch
      : {
          sort: "name",
          descending: false,
          change_basis: "24h",
          change_format: "both",
          show_direction: true,
          show_usd: true,
          show_atp: true,
          atp_basis: "rolling",
        };
  },

  setMwSetting(key, value) {
    if (!this.prefs) {
      this.savePreferences({}); // explains why nothing changed
      this.renderMwSettings();
      return;
    }
    this.savePreferences({ market_watch: { ...this.prefs.market_watch, [key]: value } }).then(() => this.renderMwSettings());
    this.renderMwSettings();
    this.refreshMarketWatch();
    if (key === "show_positions") this.refreshOpenPositions();
  },

  // Price difference in rupees and percent, or null while the reference price is unknown.
  changeOf(symbol) {
    const t = this.watchlistData[symbol];
    if (!t) return null;
    if (this.mwSettings().change_basis === "day") {
      if (!t.dayOpen) return null;
      const abs = t.markPrice - t.dayOpen;
      return { abs, pct: (abs / t.dayOpen) * 100 };
    }
    const abs = t.priceChange ?? t.markPrice - t.markPrice / (1 + t.priceChangePercent / 100);
    return { abs, pct: t.priceChangePercent };
  },

  changeTone(change) {
    return change.abs < 0 ? "text-red" : change.abs > 0 ? "text-green" : "";
  },

  changeText(symbol, change) {
    const sign = change.abs > 0 ? "+" : change.abs < 0 ? "-" : "";
    const abs = sign + this.fmtPrice(Math.abs(change.abs), symbol);
    const pct = this.fmtPct(change.pct);
    return { percent: pct, absolute: abs, both: `${abs} (${pct})` }[this.mwSettings().change_format];
  },

  sortedWatchlist() {
    const { sort, descending } = this.mwSettings();
    const value = (s) => {
      const t = this.watchlistData[s];
      if (sort === "change") return (this.changeOf(s) || {}).pct;
      return t && (sort === "price" ? t.markPrice : t.volume);
    };
    const list = [...this.watchlist()];
    list.sort((a, b) => {
      if (sort === "name") return descending ? b.localeCompare(a) : a.localeCompare(b);
      const x = value(a);
      const y = value(b);
      // Scrips without a value yet always stay at the bottom.
      if (x == null || y == null) return (x == null) - (y == null) || a.localeCompare(b);
      return (descending ? y - x : x - y) || a.localeCompare(b);
    });
    return list;
  },

  async refreshOpenPositions() {
    if (!this.prefs || !this.mwSettings().show_positions || !this.activeAccountId) return;
    try {
      const res = await this.apiFetch(`/api/positions/open?account_id=${this.activeAccountId}`);
      this.openPositions = {};
      for (const p of res.positions) {
        const qty = p.side === "LONG" ? p.quantity : -p.quantity;
        const total = (this.openPositions[p.symbol] || 0) + qty;
        this.openPositions[p.symbol] = Number(total.toFixed(8)); // no 0.30000000000000004
      }
      this.renderMarketWatch();
    } catch (_) {}
  },

  toggleMwSettings() {
    const panel = document.getElementById("mwSettings");
    panel.hidden = !panel.hidden;
    document.getElementById("mwSettingsBtn").setAttribute("aria-expanded", String(!panel.hidden));
    this.renderMwSettings();
  },

  renderMwSettings() {
    const panel = document.getElementById("mwSettings");
    if (!panel || panel.hidden) return;
    const s = this.mwSettings();
    const focusId = panel.contains(document.activeElement) ? document.activeElement.id : null;
    const radios = (key, title, options) => `
      <fieldset class="mws-group"><legend>${title}</legend>
        ${options
          .map(
            ([value, label]) => `<label><input type="radio" id="mws-${key}-${value}" name="mws-${key}" data-key="${key}"
              value="${value}" ${s[key] === value ? "checked" : ""} /> ${label}</label>`
          )
          .join("")}
      </fieldset>`;
    const checks = [
      ["show_direction", "Price direction"],
      ["show_usd", "Price in $"],
      ["show_atp", "Volume-weighted ATP (Teji / Mandi)"],
      ["show_positions", "Open positions"],
      ["show_alerts", "Alerts"],
    ];
    const sorts = [["name", "A-Z"], ["change", "%"], ["price", "LTP"], ["volume", "Volume"]];
    panel.innerHTML = `
      <div class="mws-head"><strong>Settings</strong>
        <button type="button" class="btn btn-outline btn-sm" id="mws-close" data-close>Close</button></div>
      <fieldset class="mws-group"><legend>Sort by</legend>
        <div class="seg-toggle mws-seg">
          ${sorts
            .map(
              ([v, label]) => `<button type="button" id="mws-sort-${v}" class="seg-btn ${s.sort === v ? "active" : ""}"
                data-sort="${v}" aria-pressed="${s.sort === v}">${label}${s.sort === v ? (s.descending ? " ↓" : " ↑") : ""}</button>`
            )
            .join("")}
        </div>
      </fieldset>
      ${radios("change_basis", "Price change from", [["24h", "24 hours ago"], ["day", "Day open (5:30 AM IST)"]])}
      ${radios("change_format", "Show change as", [["percent", "Percentage"], ["absolute", "Price"], ["both", "Both"]])}
      ${radios("atp_basis", "ATP window (with volume)", [["rolling", "Live last 1 hour"], ["clock", "This hour (12–1, 1–2… IST)"]])}
      <fieldset class="mws-group"><legend>Show</legend>
        ${checks
          .map(
            ([key, label]) => `<label><input type="checkbox" id="mws-${key}" data-key="${key}" ${s[key] ? "checked" : ""} /> ${label}</label>`
          )
          .join("")}
      </fieldset>`;
    const again = focusId && document.getElementById(focusId);
    if (again) again.focus({ preventScroll: true });
  },

  toggleWatch(symbol) {
    const list = this.watchlist();
    if (list.includes(symbol)) {
      this.savePreferences({ watchlist: list.filter((s) => s !== symbol) });
    } else if (list.length >= 30) {
      NiyamUI.toast("Your watchlist can hold 30 scrips. Remove one first.", "error");
    } else {
      this.savePreferences({ watchlist: [...list, symbol] });
    }
  },

  searchText() {
    const el = document.getElementById("mwSearchInput");
    return (el ? el.value : "").trim().toUpperCase();
  },

  // Symbols that start with the text come first, then names, then partial matches.
  searchContracts(q) {
    const rank = (c) => {
      const name = c.name.toUpperCase();
      if (c.base_asset === q || c.symbol === q) return 0;
      if (c.symbol.startsWith(q)) return 1;
      if (name.startsWith(q)) return 2;
      if (c.symbol.includes(q) || name.includes(q)) return 3;
      return 9;
    };
    return Object.values(this.contracts)
      .map((c) => [rank(c), c.symbol])
      .filter(([r]) => r < 9)
      .sort((a, b) => a[0] - b[0] || a[1].localeCompare(b[1]))
      .slice(0, 40)
      .map(([, s]) => s);
  },

  visibleSymbols() {
    const q = this.searchText();
    return q ? this.searchContracts(q) : this.sortedWatchlist();
  },

  async refreshMarketWatch() {
    if (this._watchlistBusy) return;
    this._watchlistBusy = true;
    try {
      const symbols = new Set(["BTCINR", "ETHINR", ...this.watchlist(), ...this.visibleSymbols()]);
      if (this.chartSymbol) symbols.add(this.chartSymbol);
      if (this.prefs) this.prefs.alerts.forEach((a) => symbols.add(a.symbol));
      const set = this.mwSettings();
      // ATP and day open cost extra exchange calls, so ask only for rows that show them.
      const extras =
        set.show_atp || set.change_basis === "day" ? this.visibleSymbols().slice(0, this.searchText() ? 8 : 30) : [];
      const res = await this.apiFetch(
        `/api/market/watchlist?symbols=${[...symbols].join(",")}&extras=${extras.join(",")}`
      );
      this.usdInr = res.usd_inr;
      Object.assign(this.watchlistData, res.tickers);
      for (const [id, sym] of [["hdrBtcPrice", "BTCINR"], ["hdrEthPrice", "ETHINR"]]) {
        const el = document.getElementById(id);
        const t = this.watchlistData[sym];
        if (el && t) {
          el.textContent = "₹" + this.fmtPrice(t.markPrice, sym);
          const change = this.changeOf(sym);
          el.className = `kite-index-val num ${change ? this.changeTone(change) : ""}`;
        }
      }
      this.renderMarketWatch();
      window.dispatchEvent(new CustomEvent("niyam:marketTick", { detail: res.tickers }));
    } catch (_) {
    } finally {
      this._watchlistBusy = false;
    }
  },

  renderMarketWatch() {
    this.renderMobileTicker();
    const listEl = document.getElementById("mwList");
    if (!listEl) return;
    const q = this.searchText();
    const symbols = this.visibleSymbols();
    this.mwCursor = q ? Math.min(Math.max(this.mwCursor, 0), symbols.length - 1) : -1;

    if (!symbols.length) {
      let text = "Your watchlist is empty. Search above to add scrips.";
      if (q) {
        text = Object.keys(this.contracts).length
          ? `No scrip matches "${q}" on Niyam INR.`
          : "The scrip list has not loaded yet. Retrying…";
      }
      listEl.innerHTML = `<div class="mw-empty">${this.escapeHtml(text)}</div>`;
      return;
    }
    // Redrawing under the pointer would drop a click or keyboard focus.
    const focused = document.activeElement;
    const focusKey =
      focused && listEl.contains(focused)
        ? [focused.dataset.act, focused.closest("[data-sym]").dataset.sym]
        : null;
    listEl.innerHTML = symbols.map((s, i) => this.renderRow(s, i, Boolean(q))).join("");
    if (focusKey) {
      const again = listEl.querySelector(`[data-sym="${focusKey[1]}"] [data-act="${focusKey[0]}"]`);
      if (again) again.focus({ preventScroll: true });
    }
    const search = document.getElementById("mwSearchInput");
    if (this.mwCursor >= 0) search.setAttribute("aria-activedescendant", `mwRow${this.mwCursor}`);
    else search.removeAttribute("aria-activedescendant");
  },

  renderPrice(sym) {
    const t = this.watchlistData[sym];
    if (!t) return `<div class="num mw-ltp">--</div>`;
    const set = this.mwSettings();
    const change = this.changeOf(sym);
    const cls = change ? this.changeTone(change) : "";
    const arrow = set.show_direction && change && change.abs ? (change.abs > 0 ? " ▲" : " ▼") : "";
    return `
      <div class="num mw-ltp ${cls}">₹${this.fmtPrice(t.markPrice, sym)}<span class="mw-arrow">${arrow}</span></div>
      ${set.show_usd ? `<div class="num mw-sub">${this.fmtUsd(t.markPrice) || "$ --"}</div>` : ""}
      <div class="num mw-sub ${cls}">${change ? this.changeText(sym, change) : "--"}</div>`;
  },

  // Second line block under the scrip name: ATP, open position and alerts.
  renderNotes(sym) {
    const set = this.mwSettings();
    const t = this.watchlistData[sym] || {};
    const notes = [];
    if (set.show_atp) {
      const clock = set.atp_basis === "clock";
      const atp = clock ? t.atpHour : t.atp1h;
      const prefix = clock ? "Hour ATP" : "1h ATP";
      const windowDesc = clock
        ? "current IST clock hour (12–1, 1–2…)"
        : "last 60 minutes (live rolling 1h)";
      const title = `Volume-weighted average price (VWAP) over the ${windowDesc}. Blue Teji: LTP above ATP. Red Mandi: LTP below ATP.`;
      let stateCls = "";
      let stateTag = "";
      if (atp && t.markPrice) {
        if (t.markPrice > atp) {
          stateCls = "atp-teji";
          stateTag = " · <strong>Teji</strong>";
        } else if (t.markPrice < atp) {
          stateCls = "atp-mandi";
          stateTag = " · <strong>Mandi</strong>";
        }
      }
      notes.push(
        `<div class="num mw-sub ${stateCls}" title="${title}">${prefix} ${atp ? "₹" + this.fmtPrice(atp, sym) : "--"}${stateTag}</div>`
      );
    }
    const qty = this.openPositions[sym];
    if (set.show_positions && qty) {
      notes.push(`<div class="num mw-sub ${qty > 0 ? "text-blue" : "text-red"}" title="Open position. Minus means short (sell)">Qty ${qty}</div>`);
    }
    const alerts = PriceAlerts.forSymbol(sym).length;
    if (set.show_alerts && alerts) notes.push(`<div class="mw-sub">${alerts} alert${alerts > 1 ? "s" : ""} set</div>`);
    return notes.join("");
  },

  renderRow(sym, index, isSearch) {
    const c = this.contractOf(sym);
    const watched = this.watchlist().includes(sym);
    const active = sym === this.currentSymbol();
    const watchLabel = watched ? `Remove ${sym} from watchlist` : `Add ${sym} to watchlist`;
    return `
      <div id="mwRow${index}" data-sym="${sym}" role="option" aria-selected="${active}"
           class="mw-row ${active ? "active-sym" : ""} ${index === this.mwCursor ? "mw-cursor" : ""}">
        <div class="mw-name-col">
          <div class="mw-sym-name ${active ? "text-blue" : ""}">${sym}</div>
          <div class="mw-sym-exch">${this.escapeHtml(c ? c.name : "Niyam INR")}</div>
          ${this.renderNotes(sym)}
        </div>
        <div class="mw-price-col">${this.renderPrice(sym)}</div>
        <div class="mw-actions">
          <button type="button" class="mw-act-btn mw-act-buy" data-act="buy" aria-label="Buy ${sym}">B</button>
          <button type="button" class="mw-act-btn mw-act-sell" data-act="sell" aria-label="Sell ${sym}">S</button>
          <button type="button" class="mw-act-btn mw-act-chart" data-act="chart" aria-label="Chart ${sym}">Chart</button>
          <button type="button" class="mw-act-btn mw-act-chart" data-act="alert" aria-label="Set price alert for ${sym}">Alert</button>
          <button type="button" class="mw-act-btn mw-act-chart" data-act="watch" aria-label="${watchLabel}" title="${watchLabel}">${watched ? "✕" : "+"}</button>
        </div>
        ${isSearch ? `<span class="mw-flag">${watched ? "✓ Added" : ""}</span>` : ""}
      </div>`;
  },

  renderMobileTicker() {
    const bar = document.getElementById("mobileTickerList");
    if (!bar) return;
    bar.innerHTML = this.watchlist()
      .map((sym) => {
        const t = this.watchlistData[sym];
        const change = this.changeOf(sym);
        const cls = change ? this.changeTone(change) : "";
        return `<button type="button" class="mobile-tick-chip ${sym === this.currentSymbol() ? "active" : ""}" data-sym="${sym}">
          <span style="font-weight:600;">${sym.replace(/INR$/, "")}</span>
          <span class="num ${cls}" style="font-weight:600;">${t ? "₹" + this.fmtPrice(t.markPrice, sym) : "--"}</span>
        </button>`;
      })
      .join("");
  },

  currentSymbol() {
    const active = this.getActiveAccount();
    return this.chartSymbol || (active && active.bot_config ? active.bot_config.symbol : "BTCINR");
  },

  selectSymbol(symbol) {
    this.toggleMarketWatch(false);
    if (!document.getElementById("cfgSymbol")) {
      window.location.href = `/?symbol=${symbol}`;
      return;
    }
    this.chartSymbol = symbol;
    window.dispatchEvent(new CustomEvent("niyam:symbolSelected", { detail: { symbol } }));
    this.renderMarketWatch();
  },

  toggleMarketWatch(open) {
    const el = document.getElementById("marketWatch");
    if (!el) return;
    el.classList.toggle("open", open);
    if (open) document.getElementById("mwSearchInput").focus();
  },

  rowAction(act, symbol) {
    if (act === "buy" || act === "sell") {
      OrderWindow.open({ symbol, side: act === "buy" ? "LONG" : "SHORT" });
    } else if (act === "alert") {
      PriceAlerts.open(symbol);
    } else if (act === "watch") {
      this.toggleWatch(symbol);
    } else {
      this.selectSymbol(symbol);
    }
  },

  bindMarketWatch() {
    const listEl = document.getElementById("mwList");
    const search = document.getElementById("mwSearchInput");
    if (!listEl || !search) return;

    listEl.addEventListener("click", (e) => {
      const row = e.target.closest("[data-sym]");
      if (!row) return;
      const btn = e.target.closest("[data-act]");
      this.rowAction(btn ? btn.dataset.act : "chart", row.dataset.sym);
    });
    const panel = document.getElementById("mwSettings");
    panel.addEventListener("change", (e) => {
      const { key } = e.target.dataset;
      if (key) this.setMwSetting(key, e.target.type === "checkbox" ? e.target.checked : e.target.value);
    });
    panel.addEventListener("click", (e) => {
      const btn = e.target.closest("button");
      if (!btn) return;
      if (btn.dataset.sort && this.prefs) {
        const s = this.mwSettings();
        // Names start A to Z, numbers start with the largest. A second press flips the order.
        const descending = s.sort === btn.dataset.sort ? !s.descending : btn.dataset.sort !== "name";
        this.prefs.market_watch = { ...s, descending };
        this.setMwSetting("sort", btn.dataset.sort);
      } else if (btn.dataset.close !== undefined) {
        this.toggleMwSettings();
      }
    });
    panel.addEventListener("keydown", (e) => {
      if (e.key === "Escape") {
        this.toggleMwSettings();
        document.getElementById("mwSettingsBtn").focus();
      }
    });
    window.addEventListener("storage", async (e) => {
      if (e.key !== "niyam_prefs_saved" || !this.prefs) return;
      await this.loadPreferences().catch(() => {});
      this.renderMarketWatch();
      this.renderMwSettings();
    });

    const mobile = document.getElementById("mobileTickerList");
    if (mobile) {
      mobile.addEventListener("click", (e) => {
        const chip = e.target.closest("[data-sym]");
        if (chip) this.selectSymbol(chip.dataset.sym);
      });
    }

    let timer = null;
    search.addEventListener("input", () => {
      this.mwCursor = 0;
      this.renderMarketWatch();
      clearTimeout(timer);
      timer = setTimeout(() => this.refreshMarketWatch(), 250);
    });
    search.addEventListener("keydown", (e) => {
      const symbols = this.visibleSymbols();
      if (e.key === "Escape") {
        if (search.value) {
          search.value = "";
          this.renderMarketWatch();
        } else {
          this.toggleMarketWatch(false);
        }
      } else if (!this.searchText() || !symbols.length) {
        return;
      } else if (e.key === "ArrowDown" || e.key === "ArrowUp") {
        e.preventDefault();
        const step = e.key === "ArrowDown" ? 1 : -1;
        this.mwCursor = (this.mwCursor + step + symbols.length) % symbols.length;
        this.renderMarketWatch();
        document.getElementById(`mwRow${this.mwCursor}`).scrollIntoView({ block: "nearest" });
      } else if (e.key === "Enter") {
        e.preventDefault();
        const symbol = symbols[Math.max(this.mwCursor, 0)];
        search.value = "";
        this.selectSymbol(symbol);
      }
    });
  },
});
