// MarketWatch sidebar: scrip search over every Niyam INR contract and a saved watchlist.

Object.assign(NiyamPortal, {
  contracts: {},
  prefs: null,
  usdInr: null,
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

  async savePreferences(changes) {
    const before = this.prefs;
    this.prefs = { ...this.prefs, ...changes };
    this.renderMarketWatch();
    try {
      this.prefs = await this.apiFetch("/api/preferences", {
        method: "PATCH",
        body: JSON.stringify(changes),
      });
    } catch (err) {
      this.prefs = before;
      NiyamUI.toast(err.message, "error");
    }
    this.renderMarketWatch();
  },

  watchlist() {
    return this.prefs ? this.prefs.watchlist : ["BTCINR", "ETHINR", "SOLINR", "BNBINR"];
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
    return q ? this.searchContracts(q) : this.watchlist();
  },

  async refreshMarketWatch() {
    if (this._watchlistBusy) return;
    this._watchlistBusy = true;
    try {
      const symbols = new Set(["BTCINR", "ETHINR", ...this.watchlist(), ...this.visibleSymbols()]);
      if (this.chartSymbol) symbols.add(this.chartSymbol);
      const res = await this.apiFetch(`/api/market/watchlist?symbols=${[...symbols].join(",")}`);
      this.usdInr = res.usd_inr;
      Object.assign(this.watchlistData, res.tickers);
      for (const [id, sym] of [["hdrBtcPrice", "BTCINR"], ["hdrEthPrice", "ETHINR"]]) {
        const el = document.getElementById(id);
        const t = this.watchlistData[sym];
        if (el && t) {
          el.textContent = "₹" + this.fmtPrice(t.markPrice, sym);
          el.className = `kite-index-val num ${t.priceChangePercent >= 0 ? "text-green" : "text-red"}`;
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
    const up = t.priceChangePercent >= 0;
    const usd = this.fmtUsd(t.markPrice);
    return `
      <div class="num mw-ltp ${up ? "text-green" : "text-red"}">₹${this.fmtPrice(t.markPrice, sym)}</div>
      <div class="num mw-sub">${up ? "+" : ""}${t.priceChangePercent.toFixed(2)}%${usd ? ` · ${usd}` : ""}</div>`;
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
        </div>
        <div class="mw-price-col">${this.renderPrice(sym)}</div>
        <div class="mw-actions">
          <button type="button" class="mw-act-btn mw-act-buy" data-act="buy" aria-label="Buy ${sym}">B</button>
          <button type="button" class="mw-act-btn mw-act-sell" data-act="sell" aria-label="Sell ${sym}">S</button>
          <button type="button" class="mw-act-btn mw-act-chart" data-act="chart" aria-label="Chart ${sym}">Chart</button>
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
        const cls = t && t.priceChangePercent < 0 ? "text-red" : "text-green";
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
