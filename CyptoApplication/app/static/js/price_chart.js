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

    // RSI and MACD share the chart area, each in its own strip below the candles.
    const panels = ["rsi", "macd"].filter(on);
    const strip = 0.2;
    this.candleSeries.priceScale().applyOptions({
      scaleMargins: { top: 0.08, bottom: panels.length ? panels.length * strip + 0.03 : 0.08 },
    });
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
      const scale = { priceScaleId: "macd" };
      this.addLine("macdH", "Histogram", "#78909C", m.hist, { ...scale, histogram: true });
      this.addLine("macdL", `MACD ${fast}, ${slow}, ${signal}`, color("macd"), m.line, { ...scale, lineWidth: 1 });
      this.addLine("macdS", "Signal", "#E65100", m.signal, { ...scale, lineWidth: 1 });
    }
    panels.forEach((id, i) => {
      const below = (panels.length - 1 - i) * strip;
      this.chart.priceScale(id).applyOptions({ scaleMargins: { top: 1 - below - strip + 0.03, bottom: below + 0.01 } });
    });

    for (const [id, item] of Object.entries(this.lines)) {
      if (!item.used) {
        this.chart.removeSeries(item.series);
        delete this.lines[id];
      }
    }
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
      const text = v === null || v === undefined ? "--" : (item.format || ((x) => this.price(x)))(v);
      parts.push(`<span style="color:${item.color}">${item.label}: ${NiyamPortal.redNegatives(text)}</span>`);
    }
    el.innerHTML = parts.join("");
  },

  openIndicatorMenu() {
    if (!NiyamPortal.prefs || document.getElementById("indicatorDialog")) return;
    const cfg = this.settings();
    const dlg = document.createElement("dialog");
    dlg.id = "indicatorDialog";
    dlg.className = "kite-dialog";
    dlg.setAttribute("aria-labelledby", "indTitle");
    dlg.innerHTML = `
      <form method="dialog">
        <div class="kd-body">
          <h3 id="indTitle" class="kd-title">Chart indicators</h3>
          <p class="kd-text">For your view only. The bot's own strategy does not change.</p>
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
        </div>
        <div class="kd-actions">
          <button type="button" class="btn btn-outline" data-act="cancel">Cancel</button>
          <button type="submit" class="btn btn-primary">Apply</button>
        </div>
      </form>`;
    dlg.querySelector('[data-act="cancel"]').addEventListener("click", () => dlg.close());
    dlg.querySelector("form").addEventListener("submit", async (e) => {
      e.preventDefault();
      const indicators = {};
      for (const id of Object.keys(this.DEFS)) {
        indicators[id] = {
          on: dlg.querySelector(`[data-ind="${id}"]`).checked,
          params: [...dlg.querySelectorAll(`[data-param="${id}"]`)].map((x) => Number(x.value)),
        };
      }
      dlg.close();
      const saved = NiyamPortal.savePreferences({ chart: { ...NiyamPortal.prefs.chart, indicators } });
      this.drawIndicators();
      await saved;
      this.drawIndicators(); // redraw in case saving failed and the old choice came back
    });
    dlg.addEventListener("close", () => dlg.remove());
    document.body.appendChild(dlg);
    dlg.showModal();
  },
};
