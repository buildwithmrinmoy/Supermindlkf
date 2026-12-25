// Dashboard Charts (Zerodha Kite Colorway): Candlesticks (#4CAF50 / #DF514C), EMA 9 (#4184F3), EMA 21 (#FF5722)

window.DashboardCharts = {
  lwChart: null,
  candleSeries: null,
  ema9Series: null,
  ema21Series: null,
  allocChart: null,
  pnlPreviewChart: null,

  initPriceChart(containerId) {
    const el = document.getElementById(containerId);
    if (!el || typeof LightweightCharts === "undefined") return;
    el.innerHTML = "";
    this.lwChart = LightweightCharts.createChart(el, {
      height: 310,
      layout: { background: { color: "#FFFFFF" }, textColor: "#9B9B9B", fontFamily: "Inter, sans-serif" },
      grid: { vertLines: { color: "#F5F5F5" }, horzLines: { color: "#F5F5F5" } },
      rightPriceScale: { borderColor: "#EEEEEE" },
      timeScale: { borderColor: "#EEEEEE", timeVisible: true },
    });
    this.candleSeries = this.lwChart.addCandlestickSeries({
      upColor: "#4CAF50",
      downColor: "#DF514C",
      borderUpColor: "#4CAF50",
      borderDownColor: "#DF514C",
      wickUpColor: "#4CAF50",
      wickDownColor: "#DF514C",
    });
    this.ema9Series = this.lwChart.addLineSeries({
      color: "#4184F3",
      lineWidth: 1.5,
      title: "EMA 9",
    });
    this.ema21Series = this.lwChart.addLineSeries({
      color: "#FF5722",
      lineWidth: 1.5,
      lineStyle: 2,
      title: "EMA 21",
    });
  },

  updatePriceChart(klinesPayload, showEma = true) {
    if (!this.candleSeries || !klinesPayload) return;
    this.candleSeries.setData(klinesPayload.candles || []);
    if (showEma) {
      this.ema9Series.setData(klinesPayload.ema_9 || []);
      this.ema21Series.setData(klinesPayload.ema_21 || []);
    } else {
      this.ema9Series.setData([]);
      this.ema21Series.setData([]);
    }
    this.lwChart.timeScale().fitContent();
  },

  renderAllocationDonut(canvasId, slices) {
    const ctx = document.getElementById(canvasId);
    if (!ctx || typeof Chart === "undefined") return;
    if (this.allocChart) this.allocChart.destroy();
    const palette = ["#4184F3", "#FF5722", "#4CAF50", "#9B9B9B", "#FFB74D"];
    this.allocChart = new Chart(ctx, {
      type: "doughnut",
      data: {
        labels: slices.map((s) => s.label),
        datasets: [
          {
            data: slices.map((s) => s.value),
            backgroundColor: slices.map((_, i) => palette[i % palette.length]),
            borderWidth: 1,
            borderColor: "#FFFFFF",
          },
        ],
      },
      options: {
        responsive: true,
        maintainAspectRatio: false,
        cutout: "68%",
        plugins: {
          legend: { position: "bottom", labels: { boxWidth: 10, color: "#444444", font: { size: 11 } } },
        },
      },
    });
  },

  render7DayPnlBar(canvasId, dailyBars) {
    const ctx = document.getElementById(canvasId);
    if (!ctx || typeof Chart === "undefined") return;
    if (this.pnlPreviewChart) this.pnlPreviewChart.destroy();
    const labels = dailyBars.map((d) => d.date.slice(5));
    const vals = dailyBars.map((d) => d.net_pnl);
    const colors = vals.map((v) => (v >= 0 ? "#4CAF50" : "#DF514C"));

    this.pnlPreviewChart = new Chart(ctx, {
      type: "bar",
      data: {
        labels: labels.length ? labels : ["No Trades"],
        datasets: [
          {
            label: "Net PnL (₹)",
            data: vals.length ? vals : [0],
            backgroundColor: colors.length ? colors : ["#EEEEEE"],
            borderRadius: 2,
            maxBarThickness: 28,
          },
        ],
      },
      options: {
        responsive: true,
        maintainAspectRatio: false,
        plugins: {
          legend: { display: false },
          tooltip: {
            callbacks: {
              label: (item) => {
                const row = dailyBars[item.dataIndex];
                if (!row) return "₹0.00";
                return `Net: ₹${row.net_pnl.toFixed(2)} (Gross ₹${row.gross_pnl.toFixed(2)}, Fees ₹${row.fees.toFixed(2)})`;
              },
            },
          },
        },
        scales: {
          x: { grid: { display: false }, ticks: { color: "#9B9B9B", font: { size: 11 } } },
          y: {
            grid: { color: "#F0F0F0" },
            ticks: { color: "#9B9B9B", font: { size: 11 } },
          },
        },
      },
    });
  },
};
