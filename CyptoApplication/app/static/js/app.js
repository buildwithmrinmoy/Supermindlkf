// Global Portal State: Multi-Account Switcher, Kite MarketWatch Sidebar, PIN Lock, WebSocket & Assistant

window.NiyamPortal = {
  accounts: [],
  activeAccountId: parseInt(localStorage.getItem("niyam_active_account_id") || "0", 10) || null,
  watchlistSymbols: ["BTCINR", "ETHINR", "SOLINR", "BNBINR"],
  watchlistData: {},
  ws: null,
  _wsFailures: 0,
  _watchlistBusy: false,

  async apiFetch(url, options = {}) {
    const res = await fetch(url, {
      headers: { "Content-Type": "application/json", ...(options.headers || {}) },
      ...options,
    });
    if (res.status === 401) {
      window.location.href = "/login?step=login";
      throw new Error("Unauthorized");
    }
    if (res.status === 423) {
      window.location.href = "/login?step=pin";
      throw new Error("PIN Locked");
    }
    const contentType = res.headers.get("content-type") || "";
    const data = contentType.includes("application/json") ? await res.json() : await res.text();
    if (!res.ok) {
      const msg = (data && data.detail) || "Request failed";
      if (
        (data && data.error_type === "IP_NOT_WHITELISTED") ||
        (typeof msg === "string" && msg.toLowerCase().includes("not whitelisted"))
      ) {
        this.showIpWhitelistBanner();
      }
      throw new Error(msg);
    }
    return data;
  },

  showIpWhitelistBanner() {
    const el = document.getElementById("ipWhitelistBanner");
    if (el) el.style.display = "flex";
  },

  hideIpWhitelistBanner() {
    const el = document.getElementById("ipWhitelistBanner");
    if (el) el.style.display = "none";
  },

  fmtInr(val, signed = false) {
    const n = Number(val || 0);
    const abs = Math.abs(n).toLocaleString("en-IN", {
      minimumFractionDigits: 2,
      maximumFractionDigits: 2,
    });
    if (signed) {
      return (n >= 0 ? "+₹" : "-₹") + abs;
    }
    return (n < 0 ? "-₹" : "₹") + abs;
  },

  fmtUsd(val, signed = false) {
    return this.fmtInr(val, signed);
  },

  fmtPrice(val) {
    const n = Number(val || 0);
    return n.toLocaleString("en-IN", {
      minimumFractionDigits: n >= 100 ? 2 : 2,
      maximumFractionDigits: n < 10 ? 4 : 2,
    });
  },

  async loadAccounts() {
    const data = await this.apiFetch("/api/accounts");
    this.accounts = data.accounts || [];
    if (this.accounts.length > 0) {
      const exists = this.accounts.some((a) => a.id === this.activeAccountId);
      if (!exists) {
        this.activeAccountId = this.accounts[0].id;
        localStorage.setItem("niyam_active_account_id", String(this.activeAccountId));
      }
    }
    this.renderAccountSwitcher();
    this.renderMarketWatch();
    return this.accounts;
  },

  getActiveAccount() {
    return this.accounts.find((a) => a.id === this.activeAccountId) || this.accounts[0] || null;
  },

  selectAccount(accountId) {
    this.activeAccountId = Number(accountId);
    localStorage.setItem("niyam_active_account_id", String(this.activeAccountId));
    this.renderAccountSwitcher();
    this.renderMarketWatch();
    const dd = document.getElementById("accountDropdown");
    if (dd) dd.classList.remove("open");
    window.dispatchEvent(
      new CustomEvent("niyam:accountChanged", { detail: { accountId: this.activeAccountId } })
    );
  },

  renderAccountSwitcher() {
    const active = this.getActiveAccount();
    const labelEl = document.getElementById("navActiveLabel");
    const keyEl = document.getElementById("navActiveKey");
    const avatarEl = document.getElementById("navAvatarCode");
    const modePill = document.getElementById("navModePill");
    const listEl = document.getElementById("accountDropdownList");
    const fleetStatusEl = document.getElementById("mwFleetStatus");

    if (active && labelEl && keyEl && modePill) {
      labelEl.textContent = active.label;
      keyEl.textContent = active.api_key_masked;
      if (avatarEl) {
        avatarEl.textContent = `A${active.id}`;
      }
      const isDry = active.bot_config ? active.bot_config.dry_run : true;
      const isRun = active.bot_config ? active.bot_config.bot_enabled : false;
      modePill.className = isDry ? "pill pill-neutral" : "pill pill-blue";
      modePill.textContent = `${isDry ? "DRY-RUN" : "LIVE"} · ${isRun ? "RUNNING" : "IDLE"}`;
      if (typeof this.layoutHeader === "function") this.layoutHeader();
    }

    if (fleetStatusEl) {
      const activeRun = active && active.bot_config && active.bot_config.bot_enabled;
      fleetStatusEl.textContent = active ? `Bot: ${activeRun ? "RUNNING" : "IDLE"}` : "No account";
    }

    if (listEl) {
      listEl.innerHTML = this.accounts
        .map((a) => {
          const selected = a.id === (active && active.id);
          const isRun = a.bot_config && a.bot_config.bot_enabled;
          const isDry = a.bot_config ? a.bot_config.dry_run : true;
          return `
            <div class="account-option ${selected ? "selected" : ""}" onclick="NiyamPortal.selectAccount(${a.id})">
              <div>
                <div style="font-weight:600; font-size:12px;">${this.escapeHtml(a.label)}</div>
                <div style="font-size:11px; color:#9B9B9B;" class="num">${this.escapeHtml(a.api_key_masked)} · ${a.bot_config.symbol}</div>
              </div>
              <div style="text-align:right;">
                <div style="font-weight:600; font-size:12px;" class="num">${this.fmtUsd(a.cached_balance_usdt)}</div>
                <span class="pill ${isRun ? "pill-green" : "pill-neutral"}" style="font-size:10px; padding:2px 6px;">
                  ${isDry ? "DRY" : "LIVE"} · ${isRun ? "ON" : "OFF"}
                </span>
              </div>
            </div>
          `;
        })
        .join("");
    }
  },

  async refreshMarketWatch() {
    if (this._watchlistBusy) return;
    this._watchlistBusy = true;
    try {
      const res = await this.apiFetch("/api/market/watchlist");
      const tickers = (res && res.tickers) || {};
      Object.values(tickers).forEach((t) => {
        if (t && t.symbol) {
          this.watchlistData[t.symbol] = t;
        }
      });
      const btc = this.watchlistData["BTCINR"];
      const eth = this.watchlistData["ETHINR"];
      const hdrBtc = document.getElementById("hdrBtcPrice");
      const hdrEth = document.getElementById("hdrEthPrice");
      if (btc && hdrBtc) hdrBtc.textContent = "₹" + this.fmtPrice(btc.markPrice);
      if (eth && hdrEth) hdrEth.textContent = "₹" + this.fmtPrice(eth.markPrice);
      this.renderMarketWatch();
      window.dispatchEvent(new CustomEvent("niyam:marketTick", { detail: tickers }));
    } catch (_) {
    } finally {
      this._watchlistBusy = false;
    }
  },

  renderMarketWatch() {
    const listEl = document.getElementById("mwList");
    const mobileBar = document.getElementById("mobileTickerBar");
    const searchEl = document.getElementById("mwSearchInput");
    const q = (searchEl ? searchEl.value : "").trim().toUpperCase();
    const active = this.getActiveAccount();
    const activeSym = active && active.bot_config ? active.bot_config.symbol : "BTCINR";

    if (mobileBar) {
      mobileBar.innerHTML = this.watchlistSymbols
        .map((sym) => {
          const t = this.watchlistData[sym];
          const mark = t ? Number(t.markPrice || 0) : 0;
          const deltaPct = t && t.priceChangePercent !== undefined ? Number(t.priceChangePercent) : 0;
          const isUp = deltaPct >= 0;
          return `
            <div class="mobile-tick-chip ${sym === activeSym ? "active" : ""}" onclick="NiyamPortal.onMarketWatchSelect('${sym}')">
              <span style="font-weight:600;">${sym.replace("INR", "")}</span>
              <span class="num ${isUp ? "text-green" : "text-red"}" style="font-weight:600;">${mark > 0 ? "₹" + this.fmtPrice(mark) : "--"}</span>
            </div>
          `;
        })
        .join("");
    }

    if (!listEl) return;

    const filtered = this.watchlistSymbols.filter((s) => !q || s.includes(q));
    listEl.innerHTML = filtered
      .map((sym) => {
        const t = this.watchlistData[sym];
        const mark = t ? Number(t.markPrice || 0) : 0;
        const deltaPct =
          t && t.priceChangePercent !== undefined
            ? Number(t.priceChangePercent)
            : (() => {
                const high = t ? Number(t.highPrice || mark) : mark;
                const low = t ? Number(t.lowPrice || mark) : mark;
                const mid = (high + low) / 2.0;
                return mid > 0 ? ((mark - mid) / mid) * 100.0 : 0.0;
              })();
        const isUp = deltaPct >= 0;
        const isActive = sym === activeSym;
        return `
          <div class="mw-row ${isActive ? "active-sym" : ""}" onclick="NiyamPortal.onMarketWatchSelect('${sym}')">
            <div>
              <div class="mw-sym-name ${isActive ? "text-blue" : ""}">${sym}</div>
              <div class="mw-sym-exch">NIYAM INR</div>
            </div>
            <div class="mw-price-col" style="text-align:right;">
              <div class="num ${isUp ? "text-green" : "text-red"}" style="font-weight:600; font-size:12px;">
                ${mark > 0 ? "₹" + this.fmtPrice(mark) : "--"}
              </div>
              <div class="num" style="font-size:10px; color:#9B9B9B;">
                ${isUp ? "+" : ""}${deltaPct.toFixed(2)}%
              </div>
            </div>
            <div class="mw-actions" onclick="event.stopPropagation()">
              <button type="button" class="mw-act-btn mw-act-buy" title="Quick Buy Long" onclick="NiyamPortal.quickWatchOrder('${sym}', 'LONG')">B</button>
              <button type="button" class="mw-act-btn mw-act-sell" title="Quick Sell Short" onclick="NiyamPortal.quickWatchOrder('${sym}', 'SHORT')">S</button>
              <button type="button" class="mw-act-btn mw-act-chart" title="Load Chart" onclick="NiyamPortal.onMarketWatchSelect('${sym}')">Chart</button>
            </div>
          </div>
        `;
      })
      .join("");
  },

  onMarketWatchSelect(symbol) {
    const symSel = document.getElementById("cfgSymbol");
    if (symSel) {
      symSel.value = symbol;
      window.dispatchEvent(new CustomEvent("niyam:symbolSelected", { detail: { symbol } }));
    } else {
      window.location.href = "/";
    }
  },

  async quickWatchOrder(symbol, side) {
    const active = this.getActiveAccount();
    if (!active) return;
    const qty = active.bot_config ? active.bot_config.order_quantity : 0.01;
    const lev = active.bot_config ? active.bot_config.leverage : 5;
    if (!confirm(`Submit ${side} order for ${qty} ${symbol} (${lev}x) on ${active.label}?`)) return;
    try {
      await this.apiFetch("/api/bot/manual-order", {
        method: "POST",
        body: JSON.stringify({ account_id: active.id, symbol, side, quantity: qty, leverage: lev }),
      });
      window.dispatchEvent(new CustomEvent("niyam:accountChanged", { detail: { accountId: active.id } }));
    } catch (err) {
      alert(err.message);
    }
  },

  escapeHtml(str) {
    return String(str || "")
      .replaceAll("&", "&amp;")
      .replaceAll("<", "&lt;")
      .replaceAll(">", "&gt;")
      .replaceAll('"', "&quot;");
  },

  connectWebSocket() {
    if (this._wsFailures >= 2) return;
    const proto = window.location.protocol === "https:" ? "wss" : "ws";
    try {
      const ws = new WebSocket(`${proto}://${window.location.host}/ws`);
      ws.onopen = () => {
        this._wsFailures = 0;
      };
      ws.onmessage = (evt) => {
        try {
          const msg = JSON.parse(evt.data);
          if (msg.type === "bot_tick") {
            window.dispatchEvent(new CustomEvent("niyam:botTick", { detail: msg }));
          }
        } catch (_) {}
      };
      ws.onerror = () => {
        this._wsFailures += 1;
      };
      ws.onclose = () => {
        this._wsFailures += 1;
        if (this._wsFailures < 2) {
          setTimeout(() => this.connectWebSocket(), 3000);
        }
      };
      this.ws = ws;
    } catch (_) {
      this._wsFailures = 2;
    }
  },

  async lockNow() {
    await this.apiFetch("/api/auth/lock", { method: "POST" });
    window.location.href = "/login?step=pin";
  },

  async logoutNow() {
    await fetch("/api/auth/logout", { method: "POST" });
    localStorage.removeItem("niyam_active_account_id");
    window.location.href = "/login?step=login";
  },

  layoutHeader() {
    const headerMain = document.getElementById("kiteHeaderMain");
    const primaryNav = document.getElementById("primaryNav");
    const headerActions = document.getElementById("headerActions");
    const moreNav = document.getElementById("moreNavSection");
    const moreActions = document.getElementById("moreActionSection");
    const moreDivider = document.getElementById("moreDivider");
    if (!headerMain || !primaryNav || !headerActions || !moreNav || !moreActions) return;

    // 1. Restore dynamic nav links & action buttons back to top bar in original order
    const allNav = Array.from(document.querySelectorAll("[data-nav-item]")).sort(
      (a, b) => Number(a.dataset.order) - Number(b.dataset.order)
    );
    allNav.forEach((el) => primaryNav.appendChild(el));

    const allActions = Array.from(document.querySelectorAll("[data-action-item]")).sort(
      (a, b) => Number(a.dataset.order) - Number(b.dataset.order)
    );
    allActions.forEach((el) => headerActions.appendChild(el));

    if (moreDivider) moreDivider.style.display = "none";

    const overflows = () => {
      const leftEl = document.getElementById("kiteHeaderLeft");
      if (!leftEl) return false;
      if (headerMain.scrollWidth > headerMain.clientWidth + 1) return true;
      if (leftEl.scrollWidth > leftEl.clientWidth + 1) return true;
      return false;
    };

    // 2. Move any overflowing items into the More dropdown (My Account & Trade History always stay inside More)
    let guard = 20;
    while (overflows() && guard-- > 0) {
      if (headerActions.lastElementChild) {
        moreActions.prepend(headerActions.lastElementChild);
      } else if (primaryNav.lastElementChild) {
        moreNav.prepend(primaryNav.lastElementChild);
      } else {
        break;
      }
    }

    if (moreDivider) {
      moreDivider.style.display = moreActions.children.length > 0 ? "block" : "none";
    }
  },

  toggleAssistant() {
    const drawer = document.getElementById("assistantDrawer");
    if (drawer) drawer.classList.toggle("open");
  },

  async sendAssistantQuery(presetText = null) {
    const input = document.getElementById("assistantInput");
    const log = document.getElementById("assistantLog");
    const q = presetText || (input ? input.value.trim() : "");
    if (!q || !log) return;
    if (input && !presetText) input.value = "";

    log.innerHTML += `<div style="margin-bottom:10px; text-align:right;"><span style="display:inline-block; background:#ECF3FE; color:#1967D2; padding:7px 11px; border-radius:3px; font-size:12px;">${this.escapeHtml(q)}</span></div>`;
    try {
      const res = await this.apiFetch("/api/assistant/query", {
        method: "POST",
        body: JSON.stringify({ account_id: this.activeAccountId, query: q }),
      });
      log.innerHTML += `<div style="margin-bottom:12px;"><div style="background:#FFFFFF; border:1px solid #EEEEEE; padding:9px 11px; border-radius:3px; font-size:12px; white-space:pre-line;" class="num">${this.escapeHtml(res.reply)}</div></div>`;
    } catch (err) {
      log.innerHTML += `<div style="margin-bottom:12px; color:#DF514C; font-size:12px;">${this.escapeHtml(err.message)}</div>`;
    }
    log.scrollTop = log.scrollHeight;
  },
};

document.addEventListener("DOMContentLoaded", async () => {
  const trigger = document.getElementById("accountTrigger");
  const dd = document.getElementById("accountDropdown");
  if (trigger && dd) {
    trigger.addEventListener("click", (e) => {
      e.stopPropagation();
      dd.classList.toggle("open");
    });
    document.addEventListener("click", () => dd.classList.remove("open"));
    dd.addEventListener("click", (e) => e.stopPropagation());
  }

  const mwSearch = document.getElementById("mwSearchInput");
  if (mwSearch) {
    mwSearch.addEventListener("input", () => NiyamPortal.renderMarketWatch());
  }

  const moreBtn = document.getElementById("moreMenuBtn");
  const moreDd = document.getElementById("moreMenuDropdown");
  if (moreBtn && moreDd) {
    moreBtn.addEventListener("click", (e) => {
      e.stopPropagation();
      const isOpen = moreDd.classList.toggle("open");
      moreBtn.setAttribute("aria-expanded", isOpen ? "true" : "false");
    });
    document.addEventListener("click", () => {
      moreDd.classList.remove("open");
      moreBtn.setAttribute("aria-expanded", "false");
    });
    moreDd.addEventListener("click", (e) => {
      if (e.target.closest("button") || e.target.closest("a")) {
        moreDd.classList.remove("open");
        moreBtn.setAttribute("aria-expanded", "false");
      }
    });
  }

  NiyamPortal.layoutHeader();
  window.addEventListener("resize", () => NiyamPortal.layoutHeader());
  const headerMainEl = document.getElementById("kiteHeaderMain");
  if (headerMainEl && typeof ResizeObserver !== "undefined") {
    new ResizeObserver(() => NiyamPortal.layoutHeader()).observe(headerMainEl);
  }

  if (document.getElementById("navActiveLabel")) {
    try {
      await Promise.all([
        NiyamPortal.loadAccounts(),
        NiyamPortal.refreshMarketWatch(),
      ]);
      setInterval(() => NiyamPortal.refreshMarketWatch(), 1500);
      NiyamPortal.connectWebSocket();
      window.dispatchEvent(new CustomEvent("niyam:ready"));
    } catch (_) {}
  }
});
