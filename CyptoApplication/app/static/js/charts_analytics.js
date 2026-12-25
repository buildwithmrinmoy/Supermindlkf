// Analytics Dashboard Charts (Zerodha Console Colorway): 4 Bar Graphs + Equity Curve + Exit Donut

window.AnalyticsCharts = {
  instances: {},

  destroy(id) {
    if (this.instances[id]) {
      this.instances[id].destroy();
      delete this.instances[id];
    }
  },

  renderAll(data) {
    this.renderDailyNetPnlBar("chartDailyNetPnl", data.daily_pnl_bars || []);
    this.renderGrossVsFeesBar("chartGrossVsFees", data.daily_pnl_bars || []);
    this.renderAccountComparisonBar("chartAccountComparison", data.account_comparison_bars || []);
    this.renderDecisionDistBar("chartDecisionDist", data.decision_distribution || []);
    this.renderEquityCurve("chartEquityCurve", data.equity_curve || []);
    this.renderExitDonut("chartExitDonut", data.exit_mode_breakdown || {});
  },

  // Bar Graph 1: Daily / Weekly Net PnL Bar Graph (#4CAF50 profit, #DF514C loss)
  renderDailyNetPnlBar(canvasId, rows) {
    this.destroy(canvasId);
    const ctx = document.getElementById(canvasId);
    if (!ctx) return;
    this.instances[canvasId] = new Chart(ctx, {
      type: "bar",
      data: {
        labels: rows.map((r) => r.date),
        datasets: [
          {
            label: "Net PnL ($)",
            data: rows.map((r) => r.net_pnl),
            backgroundColor: rows.map((r) => (r.net_pnl >= 0 ? "#4CAF50" : "#DF514C")),
            borderRadius: 2,
            maxBarThickness: 34,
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
              afterLabel: (item) => {
                const r = rows[item.dataIndex];
                return [
                  `Trades: ${r.trades} (${r.wins}W / ${r.losses}L)`,
                  `Gross PnL: $${r.gross_pnl.toFixed(2)}`,
                  `Total Fees: $${r.fees.toFixed(2)}`,
                ];
              },
            },
          },
        },
        scales: {
          x: { grid: { display: false }, ticks: { color: "#9B9B9B", font: { size: 11 } } },
          y: {
            grid: { color: (c) => (c.tick && c.tick.value === 0 ? "#444444" : "#F0F0F0") },
            ticks: { color: "#9B9B9B", font: { size: 11 } },
          },
        },
      },
    });
  },

  // Bar Graph 2: Gross PnL vs Total Fees Grouped Bar Graph
  renderGrossVsFeesBar(canvasId, rows) {
    this.destroy(canvasId);
    const ctx = document.getElementById(canvasId);
    if (!ctx) return;
    this.instances[canvasId] = new Chart(ctx, {
      type: "bar",
      data: {
        labels: rows.map((r) => r.date),
        datasets: [
          {
            label: "Gross PnL ($)",
            data: rows.map((r) => r.gross_pnl),
            backgroundColor: "#4184F3",
            borderRadius: 2,
            maxBarThickness: 22,
          },
          {
            label: "Fees Paid ($)",
            data: rows.map((r) => r.fees),
            backgroundColor: "#FF5722",
            borderRadius: 2,
            maxBarThickness: 22,
          },
        ],
      },
      options: {
        responsive: true,
        maintainAspectRatio: false,
        plugins: {
          legend: { position: "top", align: "end", labels: { boxWidth: 10, color: "#444444", font: { size: 11 } } },
        },
        scales: {
          x: { grid: { display: false }, ticks: { color: "#9B9B9B", font: { size: 11 } } },
          y: { grid: { color: "#F0F0F0" }, ticks: { color: "#9B9B9B", font: { size: 11 } } },
        },
      },
    });
  },

  // Bar Graph 3: Multi-Account Performance Comparison Bar Graph (12-20 Accounts)
  renderAccountComparisonBar(canvasId, accounts) {
    this.destroy(canvasId);
    const ctx = document.getElementById(canvasId);
    if (!ctx) return;
    this.instances[canvasId] = new Chart(ctx, {
      type: "bar",
      data: {
        labels: accounts.map((a) => a.label.split("·")[0].trim()),
        datasets: [
          {
            label: "Net PnL ($)",
            data: accounts.map((a) => a.net_pnl),
            backgroundColor: accounts.map((a) => (a.net_pnl >= 0 ? "#4CAF50" : "#DF514C")),
            borderRadius: 2,
            maxBarThickness: 26,
          },
        ],
      },
      options: {
        responsive: true,
        maintainAspectRatio: false,
        onClick: (_, elements) => {
          if (elements && elements.length > 0) {
            const clicked = accounts[elements[0].index];
            if (clicked) {
              NiyamPortal.selectAccount(clicked.account_id);
              const scopeSel = document.getElementById("filterScope");
              if (scopeSel) {
                scopeSel.value = "ACTIVE";
                window.dispatchEvent(new CustomEvent("niyam:reloadAnalytics"));
              }
            }
          }
        },
        plugins: {
          legend: { display: false },
          tooltip: {
            callbacks: {
              title: (items) => accounts[items[0].dataIndex].label,
              afterLabel: (item) => {
                const a = accounts[item.dataIndex];
                return [
                  `Avg ROE: ${a.avg_roe_pct.toFixed(2)}%`,
                  `Win Rate: ${a.win_rate_pct.toFixed(1)}% (${a.trades} trades)`,
                  `Click bar to switch active account`,
                ];
              },
            },
          },
        },
        scales: {
          x: { grid: { display: false }, ticks: { color: "#9B9B9B", font: { size: 11 } } },
          y: { grid: { color: "#F0F0F0" }, ticks: { color: "#9B9B9B", font: { size: 11 } } },
        },
      },
    });
  },

  // Bar Graph 4: Stage 1 Decision & Hold-Reason Bar Graph
  renderDecisionDistBar(canvasId, items) {
    this.destroy(canvasId);
    const ctx = document.getElementById(canvasId);
    if (!ctx) return;
    this.instances[canvasId] = new Chart(ctx, {
      type: "bar",
      data: {
        labels: items.map((i) => i.label.replace("HOLD:", "HOLD · ")),
        datasets: [
          {
            label: "Cycle Count",
            data: items.map((i) => i.count),
            backgroundColor: items.map((i) =>
              i.label === "LONG" ? "#4184F3" : i.label === "SHORT" ? "#FF5722" : "#9B9B9B"
            ),
            borderRadius: 2,
            maxBarThickness: 22,
          },
        ],
      },
      options: {
        indexAxis: "y",
        responsive: true,
        maintainAspectRatio: false,
        plugins: { legend: { display: false } },
        scales: {
          x: { grid: { color: "#F0F0F0" }, ticks: { color: "#9B9B9B", font: { size: 11 } } },
          y: { grid: { display: false }, ticks: { color: "#444444", font: { size: 11 } } },
        },
      },
    });
  },

  // Equity Curve (Zerodha Console Blue Line/Area Chart)
  renderEquityCurve(canvasId, points) {
    this.destroy(canvasId);
    const ctx = document.getElementById(canvasId);
    if (!ctx) return;
    this.instances[canvasId] = new Chart(ctx, {
      type: "line",
      data: {
        labels: points.map((p) => p.label),
        datasets: [
          {
            label: "Cumulative Net PnL ($)",
            data: points.map((p) => p.cumulative_net_pnl),
            borderColor: "#4184F3",
            backgroundColor: "rgba(65, 132, 243, 0.10)",
            fill: true,
            tension: 0.25,
            pointRadius: points.length > 40 ? 0 : 2,
            borderWidth: 2,
          },
        ],
      },
      options: {
        responsive: true,
        maintainAspectRatio: false,
        plugins: { legend: { display: false } },
        scales: {
          x: { grid: { display: false }, ticks: { maxTicksLimit: 8, color: "#9B9B9B", font: { size: 11 } } },
          y: { grid: { color: "#F0F0F0" }, ticks: { color: "#9B9B9B", font: { size: 11 } } },
        },
      },
    });
  },

  // Exit Mode Breakdown Donut
  renderExitDonut(canvasId, breakdown) {
    this.destroy(canvasId);
    const ctx = document.getElementById(canvasId);
    if (!ctx) return;
    const vals = [
      breakdown.TAKE_PROFIT || 0,
      breakdown.STOP_LOSS || 0,
      breakdown.MANUAL_CLOSE || 0,
    ];
    this.instances[canvasId] = new Chart(ctx, {
      type: "doughnut",
      data: {
        labels: ["Take-Profit", "Stop-Loss", "Manual Close"],
        datasets: [
          {
            data: vals,
            backgroundColor: ["#4CAF50", "#DF514C", "#9B9B9B"],
            borderColor: "#FFFFFF",
            borderWidth: 2,
          },
        ],
      },
      options: {
        responsive: true,
        maintainAspectRatio: false,
        cutout: "66%",
        plugins: {
          legend: { position: "bottom", labels: { boxWidth: 10, color: "#444444", font: { size: 11 } } },
        },
      },
    });
  },
};
