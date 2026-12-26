// Candlestick chart with timeframes and indicators. Indicators are for viewing only:
// the bot always uses its own fixed EMA 9/21 and RSI 14 rules.

const Indicators = {
  sma(values, n) {
    const out = Array(values.length).fill(null);
    let sum = 0;
    values.forEach((v, i) => {
      sum += v;
      if (i >= n) sum -= values[i - n];
      if (i >= n - 1) out[i] = sum / n;
    });
    return out;
  },

  // Seeded with the simple average, the same way the bot computes its EMA.
  ema(values, n) {
    const out = Array(values.length).fill(null);
    const first = values.findIndex((v) => v !== null);
    if (first < 0 || values.length - first < n) return out;
    let prev = values.slice(first, first + n).reduce((a, b) => a + b, 0) / n;
    out[first + n - 1] = prev;
    for (let i = first + n; i < values.length; i++) {
      prev = (values[i] - prev) * (2 / (n + 1)) + prev;
      out[i] = prev;
    }
    return out;
  },

  bollinger(values, n, mult) {
    const mid = this.sma(values, n);
    const dev = mid.map((m, i) => {
      if (m === null) return null;
      const window = values.slice(i - n + 1, i + 1);
      return Math.sqrt(window.reduce((a, v) => a + (v - m) ** 2, 0) / n);
    });
    return {
      mid,
      upper: mid.map((m, i) => (m === null ? null : m + mult * dev[i])),
      lower: mid.map((m, i) => (m === null ? null : m - mult * dev[i])),
    };
  },

  // Wilder's RSI, as shown on most charting sites.
  rsi(values, n) {
    const out = Array(values.length).fill(null);
    if (values.length <= n) return out;
    let gain = 0;
    let loss = 0;
    const value = () => (gain + loss === 0 ? 50 : (100 * gain) / (gain + loss));
    for (let i = 1; i < values.length; i++) {
      const d = values[i] - values[i - 1];
      if (i <= n) {
        gain += Math.max(d, 0) / n;
        loss += Math.max(-d, 0) / n;
      } else {
        gain = (gain * (n - 1) + Math.max(d, 0)) / n;
        loss = (loss * (n - 1) + Math.max(-d, 0)) / n;
      }
      if (i >= n) out[i] = value();
    }
    return out;
  },

  macd(values, fast, slow, signal) {
    const f = this.ema(values, fast);
    const s = this.ema(values, slow);
    const line = values.map((_, i) => (f[i] === null || s[i] === null ? null : f[i] - s[i]));
    const sig = this.ema(line, signal);
    return { line, signal: sig, hist: line.map((v, i) => (v === null || sig[i] === null ? null : v - sig[i])) };
  },

  // Average true range (Wilder): how far price usually moves in one candle.
  atr(candles, n) {
    const out = new Array(candles.length).fill(null);
    let avg = 0;
    for (let i = 1; i < candles.length; i++) {
      const { high, low } = candles[i];
      const prev = candles[i - 1].close;
      const range = Math.max(high - low, Math.abs(high - prev), Math.abs(low - prev));
      avg = i <= n ? avg + range / n : (avg * (n - 1) + range) / n;
      if (i >= n) out[i] = avg;
    }
    return out;
  },

  // Rolling volume-weighted average price over the last n candles.
  vwap(candles, n) {
    let pv = 0;
    let vol = 0;
    const tp = (c) => ((c.high + c.low + c.close) / 3) * c.volume;
    return candles.map((c, i) => {
      pv += tp(c);
      vol += c.volume;
      if (i >= n) {
        pv -= tp(candles[i - n]);
        vol -= candles[i - n].volume;
      }
      return i >= n - 1 && vol > 0 ? pv / vol : null;
    });
  },
};

globalThis.Indicators = Indicators;

window.PriceChart = {
  IST_OFFSET: 19800, // the chart library draws UTC, so times are shifted to IST
  BUCKET: { "1m": 60, "5m": 300, "15m": 900, "1h": 3600, "4h": 14400, "1d": 86400 },
  DEFS: {
    ema1: { name: "EMA (fast)", labels: ["Period"], color: "#4184F3" },
    ema2: { name: "EMA (slow)", labels: ["Period"], color: "#E64A19" },
    sma: { name: "SMA", labels: ["Period"], color: "#8E24AA" },
    vwap: { name: "VWAP (rolling)", labels: ["Candles"], color: "#00897B" },
    bb: { name: "Bollinger Bands", labels: ["Period", "Width"], color: "#78909C" },
    rsi: { name: "RSI", labels: ["Period"], color: "#7B1FA2", panel: true },
    macd: { name: "MACD", labels: ["Fast", "Slow", "Signal"], color: "#1565C0", panel: true },
  },
  chart: null,
  candles: [],
  key: null, // symbol + interval currently drawn
  symbol: null,
  interval: "1m",
  levels: { key: "", lines: [] }, // entry, liquidation and alert prices
  lines: {}, // series id -> {series, values, label, color}
  customErrors: [],

  init(el) {
    if (!el || typeof LightweightCharts === "undefined") return false;
    this.el = el;
    this.chart = LightweightCharts.createChart(el, {
      autoSize: true,
      layout: { background: { color: "#FFFFFF" }, textColor: "#666666", fontFamily: "Inter, sans-serif" },
      grid: { vertLines: { color: "#F5F5F5" }, horzLines: { color: "#F5F5F5" } },
      rightPriceScale: { borderColor: "#EEEEEE" },
      timeScale: { borderColor: "#EEEEEE", timeVisible: true, secondsVisible: false },
      crosshair: { mode: LightweightCharts.CrosshairMode.Normal },
      localization: { locale: "en-IN" },
    });
    this.candleSeries = this.chart.addCandlestickSeries({
      upColor: "#4CAF50",
      downColor: "#DF514C",
      borderVisible: false,
      wickUpColor: "#4CAF50",
      wickDownColor: "#DF514C",
    });
    this.chart.subscribeCrosshairMove((p) => this.renderLegend(p.time === undefined ? null : p.logical));
    return true;
  },

  price(v) {
    return NiyamPortal.fmtPrice(v, this.symbol);
  },

  setCandles(symbol, interval, rows) {
    if (!this.chart || !rows.length) return;
    const key = `${symbol}:${interval}`;
    const same = key === this.key;
    const scale = this.chart.timeScale();
    const position = scale.scrollPosition();
    const lastTime = this.candles.length ? this.candles[this.candles.length - 1].time : 0;
    this.symbol = symbol;
    this.interval = interval;
    this.key = key;
    this.candles = rows.map((c) => ({ ...c, time: c.time + this.IST_OFFSET }));

    const contract = NiyamPortal.contractOf(symbol);
    const precision = contract ? contract.price_precision : 2;
    this.candleSeries.applyOptions({
      priceFormat: { type: "custom", minMove: 10 ** -precision, formatter: (v) => this.price(v) },
    });
    this.candleSeries.setData(this.candles);
    this.drawIndicators();
    if (!same) {
      this.resetView();
    } else {
      // Stay where the user left the chart; follow new candles only at the live edge.
      const added = this.candles.filter((c) => c.time > lastTime).length;
      scale.scrollToPosition(position < 0 ? position - added : position, false);
    }
  },

  // Newest candles with the price scale fitted to them.
  resetView() {
    if (!this.candles.length) return;
    this.candleSeries.priceScale().applyOptions({ autoScale: true });
    const n = this.candles.length;
    this.chart.timeScale().setVisibleLogicalRange({ from: n - 90, to: n + 4 });
  },

  // Below 1 zooms in, above 1 zooms out. The right edge stays in place.
  zoom(factor) {
    const scale = this.chart && this.chart.timeScale();
    const range = scale && scale.getVisibleLogicalRange();
    if (!range) return;
    const width = Math.min(Math.max((range.to - range.from) * factor, 10), this.candles.length + 20);
    scale.setVisibleLogicalRange({ from: range.to - width, to: range.to });
  },

  // Horizontal lines at the given prices: [{ price, color, title }].
  setLevels(levels) {
    const key = JSON.stringify(levels);
    if (!this.chart || key === this.levels.key) return;
    this.levels.lines.forEach((line) => this.candleSeries.removePriceLine(line));
    this.levels = {
      key,
      lines: levels.map((l) =>
        this.candleSeries.createPriceLine({ ...l, lineWidth: 1, lineStyle: 2, axisLabelVisible: true })
      ),
    };
  },

  // Moves the newest candle with the live price between full refreshes.
  tick(symbol, price) {
    const last = this.candles[this.candles.length - 1];
    if (!last || symbol !== this.symbol || !(price > 0)) return;
    const bucket = this.BUCKET[this.interval];
    const start = last.time - this.IST_OFFSET;
    const now = Date.now() / 1000;
    if (now < start || now >= start + bucket) return;
    last.close = price;
    last.high = Math.max(last.high, price);
    last.low = Math.min(last.low, price);
    this.candleSeries.update(last);
  },

  settings() {
    return NiyamPortal.prefs.chart.indicators;
  },

  customSettings() {
    const custom = NiyamPortal.prefs && NiyamPortal.prefs.chart && NiyamPortal.prefs.chart.custom;
    return Array.isArray(custom) ? custom : [];
  },

  closedCandleCount() {
    const n = this.candles.length;
    if (!n) return 0;
    const bucket = this.BUCKET[this.interval] || 60;
    const lastStart = this.candles[n - 1].time - this.IST_OFFSET;
    return Date.now() / 1000 < lastStart + bucket ? n - 1 : n;
  },

  addLine(id, label, color, values, options = {}) {
    const { histogram, ...rest } = options;
    let item = this.lines[id];
    if (!item) {
      const base = { priceLineVisible: false, lastValueVisible: false, crosshairMarkerVisible: false, ...rest };
      item = this.lines[id] = {
        series: histogram
          ? this.chart.addHistogramSeries(base)
          : this.chart.addLineSeries({ color, lineWidth: 2, ...base }),
      };
    } else if (!histogram && item.color !== color) {
      item.series.applyOptions({ color });
    }
    Object.assign(item, { label, color, values, used: true });
    item.series.setData(
      this.candles.flatMap((c, i) => {
        if (values[i] === null) return [];
        const point = { time: c.time, value: values[i] };
        if (histogram) point.color = values[i] >= 0 ? "#A5D6A7" : "#EF9A9A";
        return [point];
      })
    );
    return item;
  },

  drawIndicators() {
    if (!this.chart || !this.candles.length || !NiyamPortal.prefs) return;
    const scale = this.chart.timeScale();
    const savedRange = scale.getVisibleLogicalRange();
    const cfg = this.settings();
    const close = this.candles.map((c) => c.close);
    const on = (id) => cfg[id] && cfg[id].on;
    const color = (id) => this.DEFS[id].color;
    Object.values(this.lines).forEach((l) => (l.used = false));

    for (const id of ["ema1", "ema2"]) {
      if (on(id)) this.addLine(id, `EMA ${cfg[id].params[0]}`, color(id), Indicators.ema(close, cfg[id].params[0]));
    }
    if (on("sma")) this.addLine("sma", `SMA ${cfg.sma.params[0]}`, color("sma"), Indicators.sma(close, cfg.sma.params[0]));
    if (on("vwap")) {
      this.addLine("vwap", `VWAP ${cfg.vwap.params[0]}`, color("vwap"), Indicators.vwap(this.candles, cfg.vwap.params[0]));
    }
    if (on("bb")) {
      const [n, width] = cfg.bb.params;
      const b = Indicators.bollinger(close, n, width);
      this.addLine("bbU", `BB upper ${n}, ${width}`, color("bb"), b.upper, { lineWidth: 1 });
      this.addLine("bbM", "BB middle", color("bb"), b.mid, { lineWidth: 1, lineStyle: 2 });
      this.addLine("bbL", "BB lower", color("bb"), b.lower, { lineWidth: 1 });
    }

    // RSI, MACD and custom separate panels share the lower strips while candles keep >= 45% height.
    const panels = ["rsi", "macd"].filter(on);
    if (on("rsi")) {
      const isNew = !this.lines.rsi;
      const item = this.addLine("rsi", `RSI ${cfg.rsi.params[0]}`, color("rsi"), Indicators.rsi(close, cfg.rsi.params[0]), {
        priceScaleId: "rsi",
        autoscaleInfoProvider: () => ({ priceRange: { minValue: 0, maxValue: 100 } }),
      });
      item.format = (v) => v.toFixed(1);
      if (isNew) {
        for (const level of [30, 70]) {
          item.series.createPriceLine({ price: level, color: "#BDBDBD", lineWidth: 1, lineStyle: 2, axisLabelVisible: false });
        }
      }
    }
    if (on("macd")) {
      const [fast, slow, signal] = cfg.macd.params;
      const m = Indicators.macd(close, fast, slow, signal);
      const scaleOpts = { priceScaleId: "macd" };
      this.addLine("macdH", "Histogram", "#78909C", m.hist, { ...scaleOpts, histogram: true });
      this.addLine("macdL", `MACD ${fast}, ${slow}, ${signal}`, color("macd"), m.line, { ...scaleOpts, lineWidth: 1 });
      this.addLine("macdS", "Signal", "#E65100", m.signal, { ...scaleOpts, lineWidth: 1 });
    }

    const customList = this.customSettings();
    const closedCount = this.closedCandleCount();
    const markers = [];
    this.customErrors = [];

    for (const c of customList) {
      if (!c || !c.on) continue;
      if (typeof Formula === "undefined") {
        this.customErrors.push({ name: c.name || "Custom", error: "Formula engine not loaded." });
        continue;
      }
      const res = Formula.evaluate(c.formula, this.candles, { indicators: Indicators });
      if (!res.ok) {
        this.customErrors.push({ name: c.name || "Custom", error: res.error || "Invalid formula." });
        continue;
      }
      const safeColor = /^#[0-9A-Fa-f]{6}$/.test(c.color || "") ? c.color : "#4184F3";
      const isPanel = c.place === "panel";
      const scaleId = isPanel ? `custom_${c.id}` : "right";
      const seriesKey = `custom_${c.id}_${isPanel ? "panel" : "price"}`;
      const item = this.addLine(seriesKey, c.name, safeColor, res.values, {
        priceScaleId: scaleId,
        lineWidth: 2,
      });
      item.format = isPanel ? (v) => NiyamPortal.fmtPrice(v, null) : (v) => this.price(v);
      if (isPanel) panels.push(scaleId);

      if ((c.buy && c.buy.trim()) || (c.sell && c.sell.trim())) {
        try {
          const arrows = Formula.computeArrows(c.buy, c.sell, this.candles, {
            indicators: Indicators,
            closedCount,
          });
          for (const a of arrows) {
            markers.push({
              time: a.time,
              position: a.side === "buy" ? "belowBar" : "aboveBar",
              color: a.side === "buy" ? "#2E7D32" : "#D32F2F",
              shape: a.side === "buy" ? "arrowUp" : "arrowDown",
            });
          }
        } catch (err) {
          this.customErrors.push({
            name: `${c.name} arrows`,
            error: err && err.message ? err.message : "Invalid arrow rule.",
          });
        }
      }
    }

    const strip = panels.length ? Math.min(0.2, 0.44 / panels.length) : 0;
    this.candleSeries.priceScale().applyOptions({
      scaleMargins: { top: 0.08, bottom: panels.length ? panels.length * strip + 0.03 : 0.08 },
    });
    panels.forEach((id, i) => {
      const below = (panels.length - 1 - i) * strip;
      const gap = Math.min(0.03, strip * 0.2);
      this.chart.priceScale(id).applyOptions({ scaleMargins: { top: 1 - below - strip + gap, bottom: below + 0.01 } });
    });

    for (const [id, item] of Object.entries(this.lines)) {
      if (!item.used) {
        this.chart.removeSeries(item.series);
        delete this.lines[id];
      }
    }
    markers.sort((a, b) => a.time - b.time || (a.position === b.position ? 0 : a.position === "belowBar" ? -1 : 1));
    this.candleSeries.setMarkers(markers);
    if (savedRange) scale.setVisibleLogicalRange(savedRange);
    this.renderLegend(null);
  },

  renderLegend(index) {
    const el = document.getElementById("chartLegend");
    if (!el || !this.candles.length) return;
    const i = index === null || !this.candles[index] ? this.candles.length - 1 : index;
    const c = this.candles[i];
    const parts = [
      `<span>O ${this.price(c.open)} · H ${this.price(c.high)} · L ${this.price(c.low)} · C ${this.price(c.close)}</span>`,
    ];
    for (const item of Object.values(this.lines)) {
      const v = item.values[i];
      const text =
        v === null || v === undefined || !Number.isFinite(v)
          ? "--"
          : (item.format || ((x) => this.price(x)))(v);
      const label = NiyamPortal.escapeHtml(item.label);
      const color = /^#[0-9A-Fa-f]{6}$/.test(item.color || "") ? item.color : "#4184F3";
      parts.push(`<span style="color:${color}">${label}: ${NiyamPortal.redNegatives(text)}</span>`);
    }
    for (const err of this.customErrors || []) {
      const name = NiyamPortal.escapeHtml(err.name);
      const msg = NiyamPortal.escapeHtml(err.error);
      parts.push(`<span class="text-red">${name}: ${msg}</span>`);
    }
    el.innerHTML = parts.join("");
  },

  _CUSTOM_EXAMPLES: [
    {
      label: "EMA difference",
      name: "EMA difference",
      formula: "ema(close,9) - ema(close,21)",
      place: "panel",
      buy: "crossover(ema(close,9), ema(close,21))",
      sell: "crossunder(ema(close,9), ema(close,21))",
      color: "#1565C0",
    },
    {
      label: "20-candle high",
      name: "20-candle high",
      formula: "highest(high,20)",
      place: "price",
      buy: "",
      sell: "",
      color: "#00897B",
    },
    {
      label: "Smoothed RSI",
      name: "Smoothed RSI",
      formula: "sma(rsi(close,14),5)",
      place: "panel",
      buy: "",
      sell: "",
      color: "#8E24AA",
    },
  ],

  _renderCustomRows(list, esc) {
    if (!list.length) {
      return '<p class="ind-empty">No custom indicators yet.</p>';
    }
    return list
      .map((c) => {
        const id = esc(c.id);
        const safeColor = /^#[0-9A-Fa-f]{6}$/.test(c.color || "") ? c.color : "#1565C0";
        return `
          <div class="ind-row ind-custom-row" data-custom-id="${id}">
            <label class="ind-name">
              <input type="checkbox" data-custom-on="${id}" ${c.on ? "checked" : ""} />
              <span class="ind-dot" style="background:${safeColor}"></span>
              <span class="ind-label-text">${esc(c.name)}</span>
              <span class="ind-place-tag">${c.place === "panel" ? "Panel" : "Price"}</span>
            </label>
            <div class="ind-custom-btns">
              <button type="button" class="btn btn-outline btn-sm" data-custom-edit="${id}">Edit</button>
              <button type="button" class="btn btn-outline btn-sm ind-del-btn" data-custom-del="${id}">Delete</button>
            </div>
          </div>`;
      })
      .join("");
  },

  openIndicatorMenu() {
    if (!NiyamPortal.prefs || document.getElementById("indicatorDialog")) return;
    const esc = (s) => NiyamPortal.escapeHtml(s);
    const cfg = this.settings();
    let draftCustom = this.customSettings().map((c) => ({ ...c }));
    let editingId = null;

    const dlg = document.createElement("dialog");
    dlg.id = "indicatorDialog";
    dlg.className = "kite-dialog kite-dialog-ind";
    dlg.setAttribute("aria-labelledby", "indTitle");
    dlg.innerHTML = `
      <form method="dialog" id="indMainForm">
        <div class="kd-body">
          <h3 id="indTitle" class="kd-title">Chart indicators</h3>
          <p class="kd-text">For your view only. The bot does not use this. Arrows are not advice.</p>

          <div data-view="list">
            <div class="ind-subhead">Built-in indicators</div>
            <div class="ind-list">
              ${Object.entries(this.DEFS)
                .map(
                  ([id, d]) => `
                <div class="ind-row">
                  <label class="ind-name">
                    <input type="checkbox" data-ind="${id}" ${cfg[id].on ? "checked" : ""} />
                    <span class="ind-dot" style="background:${d.color}"></span>${d.name}
                  </label>
                  <div class="ind-params">
                    ${d.labels
                      .map(
                        (label, i) => `<label>${label}
                          <input type="number" class="form-control num" data-param="${id}" min="1" max="${label === "Width" ? 10 : 300}"
                                 step="${label === "Width" ? 0.1 : 1}" value="${cfg[id].params[i]}" required /></label>`
                      )
                      .join("")}
                  </div>
                </div>`
                )
                .join("")}
            </div>

            <div class="ind-custom-sec">
              <div class="ind-custom-head">
                <span class="ind-subhead" style="margin:0;">My indicators <span class="text-muted num" data-role="custom-count">(${draftCustom.length}/5)</span></span>
                <button type="button" class="btn btn-outline btn-sm" data-act="add-custom" ${draftCustom.length >= 5 ? "disabled" : ""}>Add my indicator</button>
              </div>
              <p class="ind-limit-note" data-role="limit-note" ${draftCustom.length >= 5 ? "" : "hidden"}>Maximum 5 indicators reached. Delete one to add another.</p>
              <div class="ind-custom-list" data-role="custom-list">${this._renderCustomRows(draftCustom, esc)}</div>
            </div>
          </div>

          <div data-view="form" hidden>
            <div class="ind-subhead" data-role="form-heading">New indicator</div>
            <div class="ind-examples">
              <span class="ind-ex-lbl">Examples:</span>
              ${this._CUSTOM_EXAMPLES.map((ex, idx) => `<button type="button" class="btn btn-outline btn-sm ind-ex-btn" data-ex="${idx}">${esc(ex.label)}</button>`).join("")}
            </div>
            <div class="ind-form-grid">
              <div class="form-group">
                <label class="form-label" for="ciName">Name</label>
                <input id="ciName" type="text" class="form-control" maxlength="30" placeholder="e.g. EMA diff" autocomplete="off" />
                <div class="field-hint" data-hint="name"></div>
              </div>
              <div class="ind-row-2">
                <div class="form-group">
                  <label class="form-label">Show on</label>
                  <div class="seg-toggle" data-role="place-toggle">
                    <button type="button" class="seg-btn active" data-place="price" aria-pressed="true">Price chart</button>
                    <button type="button" class="seg-btn" data-place="panel" aria-pressed="false">Separate panel</button>
                  </div>
                </div>
                <div class="form-group">
                  <label class="form-label" for="ciColor">Colour</label>
                  <div class="ind-color-wrap">
                    <input id="ciColor" type="color" class="ind-color-input" value="#1565C0" />
                    <span class="num text-muted" data-role="color-hex">#1565C0</span>
                  </div>
                </div>
              </div>
              <div class="form-group">
                <label class="form-label" for="ciFormula">Formula</label>
                <input id="ciFormula" type="text" class="form-control ind-mono" maxlength="300" spellcheck="false" autocomplete="off" placeholder="e.g. ema(close,9) - ema(close,21)" />
                <div class="field-hint" data-hint="formula" role="status" aria-live="polite"></div>
              </div>
              <div class="form-group">
                <label class="form-label" for="ciBuy">Buy arrow when (optional)</label>
                <input id="ciBuy" type="text" class="form-control ind-mono" maxlength="300" spellcheck="false" autocomplete="off" placeholder="e.g. crossover(ema(close,9), ema(close,21))" />
                <div class="field-hint" data-hint="buy" role="status" aria-live="polite"></div>
              </div>
              <div class="form-group">
                <label class="form-label" for="ciSell">Sell arrow when (optional)</label>
                <input id="ciSell" type="text" class="form-control ind-mono" maxlength="300" spellcheck="false" autocomplete="off" placeholder="e.g. crossunder(ema(close,9), ema(close,21))" />
                <div class="field-hint" data-hint="sell" role="status" aria-live="polite"></div>
              </div>
            </div>
            <div class="ind-ref">
              <div><strong>Names:</strong> open, high, low, close, volume, hl2, hlc3</div>
              <div><strong>Functions:</strong> sma(x,n), ema(x,n), rsi(x,n), atr(n), vwap(n), highest(x,n), lowest(x,n), stdev(x,n), change(x,n), prev(x,n), abs(x), min(a,b), max(a,b), crossover(a,b), crossunder(a,b)</div>
              <div><strong>Operators:</strong> + - * / &gt; &lt; &gt;= &lt;= == != and or not (period n: 1–300)</div>
            </div>
          </div>
        </div>

        <div class="kd-actions" data-actions="list">
          <button type="button" class="btn btn-outline" data-act="cancel">Cancel</button>
          <button type="submit" class="btn btn-primary">Apply</button>
        </div>
        <div class="kd-actions" data-actions="form" hidden>
          <button type="button" class="btn btn-outline" data-act="form-back">Back</button>
          <button type="button" class="btn btn-primary" data-act="form-save" disabled>Save indicator</button>
        </div>
      </form>`;

    const viewList = dlg.querySelector('[data-view="list"]');
    const viewForm = dlg.querySelector('[data-view="form"]');
    const actsList = dlg.querySelector('[data-actions="list"]');
    const actsForm = dlg.querySelector('[data-actions="form"]');
    const listBox = dlg.querySelector('[data-role="custom-list"]');
    const addBtn = dlg.querySelector('[data-act="add-custom"]');
    const limitNote = dlg.querySelector('[data-role="limit-note"]');
    const countEl = dlg.querySelector('[data-role="custom-count"]');

    const nameIn = dlg.querySelector("#ciName");
    const formulaIn = dlg.querySelector("#ciFormula");
    const buyIn = dlg.querySelector("#ciBuy");
    const sellIn = dlg.querySelector("#ciSell");
    const colorIn = dlg.querySelector("#ciColor");
    const colorHex = dlg.querySelector('[data-role="color-hex"]');
    const saveBtn = dlg.querySelector('[data-act="form-save"]');
    const formHeading = dlg.querySelector('[data-role="form-heading"]');
    const hintName = dlg.querySelector('[data-hint="name"]');
    const hintFormula = dlg.querySelector('[data-hint="formula"]');
    const hintBuy = dlg.querySelector('[data-hint="buy"]');
    const hintSell = dlg.querySelector('[data-hint="sell"]');
    let currentPlace = "price";

    const setPlace = (p) => {
      currentPlace = p === "panel" ? "panel" : "price";
      dlg.querySelectorAll("[data-place]").forEach((b) => {
        const active = b.dataset.place === currentPlace;
        b.classList.toggle("active", active);
        b.setAttribute("aria-pressed", String(active));
      });
    };

    const syncDraftCheckboxes = () => {
      draftCustom.forEach((c) => {
        const cb = dlg.querySelector(`[data-custom-on="${CSS.escape(c.id)}"]`);
        if (cb) c.on = cb.checked;
      });
    };

    const renderListState = () => {
      const atLimit = draftCustom.length >= 5;
      addBtn.disabled = atLimit;
      limitNote.hidden = !atLimit;
      countEl.textContent = `(${draftCustom.length}/5)`;
      listBox.innerHTML = this._renderCustomRows(draftCustom, esc);
    };

    const showFormView = (show) => {
      viewList.hidden = show;
      actsList.hidden = show;
      viewForm.hidden = !show;
      actsForm.hidden = !show;
    };

    const checkForm = () => {
      const nameVal = nameIn.value.trim();
      const nameOk = nameVal.length >= 1 && nameVal.length <= 30;
      hintName.innerHTML = nameVal.length === 0 ? '<span class="text-muted">1 to 30 characters</span>' : "";

      const fExpr = formulaIn.value.trim();
      let formulaOk = false;
      if (!fExpr) {
        hintFormula.innerHTML = '<span class="text-muted">Enter a formula using close, high, ema, rsi, etc.</span>';
      } else if (typeof Formula === "undefined") {
        hintFormula.innerHTML = '<span class="text-red">Formula engine is not loaded.</span>';
      } else {
        const res = Formula.evaluate(fExpr, this.candles, { indicators: Indicators });
        if (!res.ok) {
          hintFormula.innerHTML = `<span class="text-red">${esc(res.error)}</span>`;
        } else {
          formulaOk = true;
          if (!this.candles.length) {
            hintFormula.innerHTML = '<span class="ind-ok">Works. Waiting for chart candles.</span>';
          } else if (res.latest === null || res.latest === undefined || !Number.isFinite(res.latest)) {
            hintFormula.innerHTML = '<span class="ind-ok">Works. Latest value: --</span>';
          } else {
            const valText =
              currentPlace === "price" ? this.price(res.latest) : NiyamPortal.fmtPrice(res.latest, null);
            hintFormula.innerHTML = `<span class="ind-ok">Works. Latest value: ${NiyamPortal.redNegatives(valText)}</span>`;
          }
        }
      }

      const checkCond = (expr, hintEl) => {
        const trimmed = expr.trim();
        if (!trimmed) {
          hintEl.innerHTML = "";
          return true;
        }
        if (typeof Formula === "undefined") {
          hintEl.innerHTML = '<span class="text-red">Formula engine is not loaded.</span>';
          return false;
        }
        const res = Formula.evaluate(trimmed, this.candles, { indicators: Indicators, asCondition: true });
        if (!res.ok) {
          hintEl.innerHTML = `<span class="text-red">${esc(res.error)}</span>`;
          return false;
        }
        if (this.candles.length) {
          const cnt = Formula.computeArrows(trimmed, "", this.candles, {
            indicators: Indicators,
            closedCount: this.closedCandleCount(),
          }).length;
          hintEl.innerHTML = `<span class="ind-ok">Works (${cnt} closed-candle arrow${cnt === 1 ? "" : "s"}).</span>`;
        } else {
          hintEl.innerHTML = '<span class="ind-ok">Valid condition.</span>';
        }
        return true;
      };

      const buyOk = checkCond(buyIn.value, hintBuy);
      const sellOk = checkCond(sellIn.value, hintSell);
      saveBtn.disabled = !(nameOk && formulaOk && buyOk && sellOk);
      return nameOk && formulaOk && buyOk && sellOk;
    };

    const openSubForm = (item) => {
      syncDraftCheckboxes();
      editingId = item ? item.id : null;
      formHeading.textContent = item ? "Edit indicator" : "New indicator";
      nameIn.value = item ? item.name : "";
      formulaIn.value = item ? item.formula : "";
      buyIn.value = item ? item.buy || "" : "";
      sellIn.value = item ? item.sell || "" : "";
      const palette = ["#1565C0", "#00897B", "#8E24AA", "#E65100", "#2E7D32"];
      const col = item && /^#[0-9A-Fa-f]{6}$/.test(item.color || "")
        ? item.color
        : palette[draftCustom.length % palette.length];
      colorIn.value = col;
      colorHex.textContent = col.toUpperCase();
      setPlace(item ? item.place : "price");
      showFormView(true);
      checkForm();
      nameIn.focus();
    };

    const genId = () => {
      const used = new Set(draftCustom.map((x) => x.id));
      let id = "";
      while (!id || used.has(id)) {
        id = ("ind" + Date.now().toString(36) + Math.random().toString(36).slice(2, 8))
          .replace(/[^a-z0-9]/g, "")
          .slice(0, 14);
      }
      return id;
    };

    const persistCustom = async (nextList) => {
      const ok = await NiyamPortal.savePreferences({
        chart: { ...NiyamPortal.prefs.chart, custom: nextList },
      });
      if (ok) {
        draftCustom = this.customSettings().map((c) => ({ ...c }));
        renderListState();
        this.drawIndicators();
      }
      return ok;
    };

    dlg.querySelector('[data-act="cancel"]').addEventListener("click", () => dlg.close());
    addBtn.addEventListener("click", () => {
      if (draftCustom.length >= 5) return;
      openSubForm(null);
    });
    dlg.querySelector('[data-act="form-back"]').addEventListener("click", () => showFormView(false));

    dlg.querySelector('[data-role="place-toggle"]').addEventListener("click", (e) => {
      const btn = e.target.closest("[data-place]");
      if (btn) {
        setPlace(btn.dataset.place);
        checkForm();
      }
    });

    colorIn.addEventListener("input", () => {
      colorHex.textContent = colorIn.value.toUpperCase();
    });

    [nameIn, formulaIn, buyIn, sellIn].forEach((el) => el.addEventListener("input", checkForm));

    viewForm.addEventListener("click", (e) => {
      const exBtn = e.target.closest("[data-ex]");
      if (!exBtn) return;
      const ex = this._CUSTOM_EXAMPLES[Number(exBtn.dataset.ex)];
      if (!ex) return;
      nameIn.value = ex.name;
      formulaIn.value = ex.formula;
      buyIn.value = ex.buy;
      sellIn.value = ex.sell;
      colorIn.value = ex.color;
      colorHex.textContent = ex.color.toUpperCase();
      setPlace(ex.place);
      checkForm();
    });

    listBox.addEventListener("click", async (e) => {
      const editBtn = e.target.closest("[data-custom-edit]");
      if (editBtn) {
        const item = draftCustom.find((x) => x.id === editBtn.dataset.customEdit);
        if (item) openSubForm(item);
        return;
      }
      const delBtn = e.target.closest("[data-custom-del]");
      if (delBtn) {
        syncDraftCheckboxes();
        const item = draftCustom.find((x) => x.id === delBtn.dataset.customDel);
        if (!item) return;
        const confirmed = await NiyamUI.confirm({
          title: "Delete indicator?",
          message: `Remove "${item.name}" from My indicators?`,
          confirmText: "Delete",
          cancelText: "Cancel",
          danger: true,
        });
        if (!confirmed) return;
        const nextList = draftCustom.filter((x) => x.id !== item.id);
        await persistCustom(nextList);
      }
    });

    saveBtn.addEventListener("click", async () => {
      if (!checkForm()) return;
      if (!editingId && draftCustom.length >= 5) return;
      saveBtn.disabled = true;
      const existing = editingId ? draftCustom.find((x) => x.id === editingId) : null;
      const nextItem = {
        id: editingId || genId(),
        name: nameIn.value.trim(),
        formula: formulaIn.value.trim(),
        buy: buyIn.value.trim(),
        sell: sellIn.value.trim(),
        color: /^#[0-9A-Fa-f]{6}$/.test(colorIn.value) ? colorIn.value : "#1565C0",
        place: currentPlace,
        on: existing ? Boolean(existing.on) : true,
      };
      const nextList = editingId
        ? draftCustom.map((x) => (x.id === editingId ? nextItem : x))
        : [...draftCustom, nextItem];
      const ok = await persistCustom(nextList);
      if (ok) {
        showFormView(false);
      } else {
        checkForm();
      }
    });

    dlg.querySelector("form").addEventListener("submit", async (e) => {
      e.preventDefault();
      if (!viewForm.hidden) {
        saveBtn.click();
        return;
      }
      syncDraftCheckboxes();
      const indicators = {};
      for (const id of Object.keys(this.DEFS)) {
        indicators[id] = {
          on: dlg.querySelector(`[data-ind="${id}"]`).checked,
          params: [...dlg.querySelectorAll(`[data-param="${id}"]`)].map((x) => Number(x.value)),
        };
      }
      dlg.close();
      const saved = NiyamPortal.savePreferences({
        chart: { ...NiyamPortal.prefs.chart, indicators, custom: draftCustom },
      });
      this.drawIndicators();
      await saved;
      this.drawIndicators(); // redraw in case saving failed and the old choice came back
    });
    dlg.addEventListener("close", () => dlg.remove());
    document.body.appendChild(dlg);
    dlg.showModal();
  },
};
