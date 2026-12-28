// Global portal state: accounts, formatting, header layout, WebSocket and assistant.

window.NiyamPortal = {
  accounts: [],
  activeAccountId: parseInt(localStorage.getItem("niyam_active_account_id") || "0", 10) || null,
  chartSymbol: null,
  watchlistData: {},
  ws: null,
  _wsFailures: 0,

  // PIN page that returns to the current screen after unlocking.
  pinUrl() {
    return `/login?step=pin&next=${encodeURIComponent(location.pathname + location.search)}`;
  },

  async apiFetch(url, options = {}) {
    const send = () =>
      fetch(url, {
        headers: { "Content-Type": "application/json", ...(options.headers || {}) },
        ...options,
      });
    let res;
    if (!options.method || options.method === "GET") {
      // Reading is safe to repeat, so a short hiccup gets one more try. Orders are never repeated.
      res = await send().catch(() => null);
      if (!res || [500, 503, 504].includes(res.status)) {
        await new Promise((done) => setTimeout(done, 600));
        res = await send();
      }
    } else {
      res = await send();
    }
    if (res.status === 401) {
      window.location.href = "/login?step=login";
      throw new Error("Unauthorized");
    }
    if (res.status === 423) {
      window.location.href = this.pinUrl();
      throw new Error("PIN Locked");
    }
    const contentType = res.headers.get("content-type") || "";
    const data = contentType.includes("application/json") ? await res.json() : await res.text();
    if (!res.ok) {
      let msg = data && data.detail;
      if (Array.isArray(msg)) msg = msg.map((d) => d.msg).join(". ");
      if (!msg) msg = `The server did not respond properly (error ${res.status}). Try again shortly.`;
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
    const n = this.round(val);
    const abs = Math.abs(n).toLocaleString("en-IN", {
      minimumFractionDigits: 2,
      maximumFractionDigits: 2,
    });
    return `${n < 0 ? "-" : signed && n > 0 ? "+" : ""}₹${abs}`;
  },

  // ---- Below zero is always red. Use these instead of writing colour rules in pages. ----

  // Rounds as displayed, so a tiny loss never shows as "-₹0.00".
  round(val, digits = 2) {
    return Number(Number(val || 0).toFixed(digits)) || 0;
  },

  // Class for a profit or loss: red below zero, green above, neutral at zero or unknown.
  tone(val, digits = 2) {
    const n = this.round(val, digits);
    return n < 0 ? "text-red" : n > 0 ? "text-green" : "";
  },

  // "+0.25%", "-1.21%", "0.00%", or "--" while the value is unknown.
  fmtPct(val, digits = 2, signed = true) {
    if (val === null || val === undefined) return "--";
    const n = this.round(val, digits);
    return `${signed && n > 0 ? "+" : ""}${n.toFixed(digits)}%`;
  },

  // Position quantity as brokers show it: a short (sell) position is negative.
  fmtQty(quantity, side) {
    return side === "SHORT" ? `-${quantity}` : `${quantity}`;
  },

  // Escaped HTML in which every negative number is red.
  redNegatives(text) {
    return this.escapeHtml(text).replace(
      /(^|[\s(:=·≈])(-[₹$]?\d[\d,]*(?:\.\d+)?%?)/g,
      '$1<span class="text-red">$2</span>'
    );
  },

  // Chart.js: red axis labels below zero, and the same money format as the pages.
  moneyTicks: {
    color: (c) => (c.tick && c.tick.value < 0 ? "#D32F2F" : "#9B9B9B"),
    font: { size: 11 },
    callback: (v) => `${v < 0 ? "-" : ""}₹${Math.abs(v).toLocaleString("en-IN", { maximumFractionDigits: 2 })}`,
  },

  // Chart.js tooltip: a red line for a negative amount on the dark tooltip background.
  moneyTooltip: {
    label: (item) => `${item.dataset.label}: ${NiyamPortal.fmtInr(item.parsed.y, true)}`,
    labelTextColor: (item) => (item.parsed.y < 0 ? "#FF8A80" : "#FFFFFF"),
  },

  // Adds "Before fees" to a net profit tooltip. A negative one goes in the label block, which
  // is red then: profit before fees is never below the net, so the net is negative too.
  grossTooltip(rows) {
    const line = (r) => `Before fees: ${this.fmtInr(r.gross_pnl, true)}`;
    return {
      ...this.moneyTooltip,
      afterLabel: (item) => (rows[item.dataIndex]?.gross_pnl < 0 ? line(rows[item.dataIndex]) : ""),
      footer: ([item]) => {
        const r = rows[item.dataIndex];
        if (!r) return "";
        return [...(r.gross_pnl < 0 ? [] : [line(r)]), `Fees: ${this.fmtInr(r.fees)}`];
      },
    };
  },

  // "≈ $49,450.12" for an INR amount, or "" while the live rate is unknown.
  fmtUsd(inr) {
    if (!this.usdInr) return "";
    const usd = Number(inr || 0) / this.usdInr;
    if (usd < 0) return this.fmtUsd(-inr).replace("$", "-$");
    const digits = Math.abs(usd) >= 1 ? 2 : 5;
    return "≈ $" + usd.toLocaleString("en-US", { minimumFractionDigits: 2, maximumFractionDigits: digits });
  },

  // Indian digit grouping, with the decimals Niyam uses for that contract.
  fmtPrice(val, symbol = null) {
    const n = Number(val || 0);
    const contract = symbol ? this.contractOf(symbol) : null;
    const digits = contract ? contract.price_precision : Math.abs(n) < 10 ? 4 : 2;
    return n.toLocaleString("en-IN", {
      minimumFractionDigits: Math.min(digits, contract ? digits : 2),
      maximumFractionDigits: digits,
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
      modePill.textContent = `${active.mode === "demo" ? "DEMO" : isDry ? "DRY-RUN" : "LIVE"} · ${isRun ? "RUNNING" : "IDLE"}`;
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
                <div style="font-weight:600; font-size:12px;" class="num">${this.redNegatives(this.fmtInr(a.cached_balance_usdt))}</div>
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
    localStorage.setItem("niyam_locked_at", String(Date.now())); // locks other tabs too
    window.location.href = this.pinUrl();
  },

  async logoutNow() {
    await fetch("/api/auth/logout", { method: "POST" });
    localStorage.removeItem("niyam_active_account_id");
    localStorage.setItem("niyam_session_changed", String(Date.now()));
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
      log.innerHTML += `<div style="margin-bottom:12px;"><div style="background:#FFFFFF; border:1px solid #EEEEEE; padding:9px 11px; border-radius:3px; font-size:12px; white-space:pre-line;" class="num">${this.redNegatives(res.reply)}</div></div>`;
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

  NiyamPortal.bindMarketWatch();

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
        NiyamPortal.loadPreferencesOrRetry(),
        NiyamPortal.loadContracts(),
      ]);
      NiyamPortal.refreshMarketWatch();
      NiyamPortal.refreshOpenPositions();
      setInterval(() => {
        if (!document.hidden) NiyamPortal.refreshOpenPositions();
      }, 15000);
      for (const name of ["niyam:ordersChanged", "niyam:accountChanged", "niyam:botTick"]) {
        window.addEventListener(name, () => NiyamPortal.refreshOpenPositions());
      }
      setInterval(() => {
        // Price alerts keep a hidden tab polling.
        const alerts = NiyamPortal.prefs && NiyamPortal.prefs.alerts.length;
        if (!document.hidden || alerts) NiyamPortal.refreshMarketWatch();
      }, 3000);
      NiyamPortal.connectWebSocket();
      window.dispatchEvent(new CustomEvent("niyam:ready"));
    } catch (err) {
      NiyamUI.toast(`The page could not load: ${err.message} Refresh to try again.`, "error");
    }
  }
});
