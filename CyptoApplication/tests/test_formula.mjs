import assert from "node:assert/strict";
import fs from "node:fs";
import path from "node:path";
import test from "node:test";
import vm from "node:vm";
import { fileURLToPath } from "node:url";

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const jsDir = path.resolve(__dirname, "../app/static/js");

function loadChartAndFormula() {
  const ctx = {
    window: {},
    document: {},
    console,
    Math,
    Number,
    Array,
    Object,
    String,
    Boolean,
    Map,
    Set,
    Error,
    RegExp,
    isFinite,
    isNaN,
    Date,
  };
  ctx.globalThis = ctx;
  ctx.NiyamPortal = {
    fmtPrice: (v) => String(v),
    redNegatives: (t) => t,
    escapeHtml: (s) => String(s),
    contractOf: () => null,
  };
  const priceChartCode = fs.readFileSync(path.join(jsDir, "price_chart.js"), "utf8");
  const formulaCode = fs.readFileSync(path.join(jsDir, "formula.js"), "utf8");
  vm.runInNewContext(priceChartCode, ctx, { filename: "price_chart.js" });
  vm.runInNewContext(formulaCode, ctx, { filename: "formula.js" });
  return {
    Indicators: ctx.Indicators,
    Formula: ctx.Formula || ctx.window.Formula,
  };
}

function makeCandles(count = 40) {
  const out = [];
  for (let i = 0; i < count; i++) {
    const base = 100 + i * 2 + Math.sin(i / 2) * 5;
    out.push({
      time: 1700000000 + i * 60,
      open: base - 1,
      high: base + 3,
      low: base - 2,
      close: base + 1,
      volume: 10 + (i % 5) * 3,
    });
  }
  return out;
}

test("series and case-insensitive names", () => {
  const { Formula } = loadChartAndFormula();
  const c = makeCandles(5);
  const resClose = Formula.evaluate("Close", c);
  assert.equal(resClose.ok, true);
  assert.deepEqual(resClose.values, c.map((x) => x.close));

  const resHl2 = Formula.evaluate("HL2", c);
  assert.deepEqual(resHl2.values, c.map((x) => (x.high + x.low) / 2));

  const resHlc3 = Formula.evaluate("hlc3", c);
  assert.deepEqual(resHlc3.values, c.map((x) => (x.high + x.low + x.close) / 3));

  assert.deepEqual(Formula.evaluate("open", c).values, c.map((x) => x.open));
  assert.deepEqual(Formula.evaluate("high", c).values, c.map((x) => x.high));
  assert.deepEqual(Formula.evaluate("low", c).values, c.map((x) => x.low));
  assert.deepEqual(Formula.evaluate("volume", c).values, c.map((x) => x.volume));
});

test("operator precedence, unary minus, comparisons, and logic", () => {
  const { Formula } = loadChartAndFormula();
  const c = makeCandles(3);
  assert.equal(Formula.evaluate("1 + 2 * 3", c).values[0], 7);
  assert.equal(Formula.evaluate("(1 + 2) * 3", c).values[0], 9);
  assert.equal(Formula.evaluate("-close + 200", c).values[0], -c[0].close + 200);
  assert.equal(Formula.evaluate("not false_cmp", c).ok, false);

  assert.equal(Formula.evaluate("2 > 1 and 3 >= 3", c, { asCondition: true }).values[0], true);
  assert.equal(Formula.evaluate("2 < 1 or 5 == 5", c, { asCondition: true }).values[0], true);
  assert.equal(Formula.evaluate("not (4 != 4)", c, { asCondition: true }).values[0], true);
  assert.equal(Formula.evaluate("1 < 2 and 0 == 1 or 3 == 3", c, { asCondition: true }).values[0], true);
});

test("exact parity with Indicators and all 15 functions", () => {
  const { Indicators, Formula } = loadChartAndFormula();
  const c = makeCandles(40);
  const closes = c.map((x) => x.close);

  assert.deepEqual(Formula.evaluate("EMA(close, 9)", c).values, Indicators.ema(closes, 9));
  assert.deepEqual(Formula.evaluate("sma(close, 10)", c).values, Indicators.sma(closes, 10));
  assert.deepEqual(Formula.evaluate("rsi(close, 14)", c).values, Indicators.rsi(closes, 14));
  assert.deepEqual(Formula.evaluate("atr(14)", c).values, Indicators.atr(c, 14));
  assert.deepEqual(Formula.evaluate("vwap(10)", c).values, Indicators.vwap(c, 10));

  // Nested function over input that has leading nulls
  const nested = Formula.evaluate("sma(rsi(close, 14), 5)", c);
  assert.equal(nested.ok, true);
  for (let i = 0; i < 18; i++) assert.equal(nested.values[i], null);
  assert.ok(typeof nested.values[18] === "number" && Number.isFinite(nested.values[18]));

  // highest, lowest, stdev, change, prev, abs, min, max
  const hi = Formula.evaluate("highest(high, 3)", c).values;
  assert.equal(hi[0], null);
  assert.equal(hi[1], null);
  assert.equal(hi[2], Math.max(c[0].high, c[1].high, c[2].high));

  const lo = Formula.evaluate("lowest(low, 3)", c).values;
  assert.equal(lo[1], null);
  assert.equal(lo[2], Math.min(c[0].low, c[1].low, c[2].low));

  const sd = Formula.evaluate("stdev(close, 3)", c).values;
  assert.equal(sd[1], null);
  const mean = (c[0].close + c[1].close + c[2].close) / 3;
  const expectedSd = Math.sqrt(
    ((c[0].close - mean) ** 2 + (c[1].close - mean) ** 2 + (c[2].close - mean) ** 2) / 3
  );
  assert.ok(Math.abs(sd[2] - expectedSd) < 1e-9);

  const chg = Formula.evaluate("change(close, 2)", c).values;
  assert.equal(chg[1], null);
  assert.equal(chg[2], c[2].close - c[0].close);

  const prv = Formula.evaluate("prev(close, 2)", c).values;
  assert.equal(prv[1], null);
  assert.equal(prv[2], c[0].close);

  assert.equal(Formula.evaluate("abs(-5)", c).values[0], 5);
  assert.equal(Formula.evaluate("min(10, 4)", c).values[0], 4);
  assert.equal(Formula.evaluate("max(10, 4)", c).values[0], 10);
});

test("crossover, crossunder, and closed-candle arrow rules", () => {
  const { Formula } = loadChartAndFormula();
  const series = [10, 10, 12, 15, 16, 12, 8, 7];
  const candles = series.map((v, i) => ({
    time: 1000 + i * 60,
    open: v,
    high: v + 1,
    low: v - 1,
    close: v,
    volume: 10,
  }));

  const xo = Formula.evaluate("crossover(close, 11)", candles, { asCondition: true });
  assert.deepEqual(xo.values, [false, false, true, false, false, false, false, false]);

  const xu = Formula.evaluate("crossunder(close, 11)", candles, { asCondition: true });
  assert.deepEqual(xu.values, [false, false, false, false, false, false, true, false]);

  // Rising-edge only: condition stays true on candles 2..4, arrow only on candle 2;
  // Last candle (index 7) is forming, so when excluded it must not emit an arrow.
  const candlesForming = [10, 10, 12, 15, 16, 12, 9, 14].map((v, i) => ({
    time: 1000 + i * 60,
    open: v,
    high: v + 1,
    low: v - 1,
    close: v,
    volume: 10,
  }));
  const arrows = Formula.computeArrows("close > 11", "close < 10", candlesForming, {
    closedCount: candlesForming.length - 1,
  });
  assert.deepEqual(
    Array.from(arrows, (a) => ({ time: a.time, side: a.side })),
    [
      { time: 1000 + 2 * 60, side: "buy" },
      { time: 1000 + 6 * 60, side: "sell" },
    ]
  );
});

test("nulls, division by zero, and comparison with null is false", () => {
  const { Formula } = loadChartAndFormula();
  const c = makeCandles(5);
  const div0 = Formula.evaluate("close / 0", c);
  assert.equal(div0.ok, true);
  assert.deepEqual(div0.values, [null, null, null, null, null]);

  const cmpNull = Formula.evaluate("sma(close, 3) > 0", c, { asCondition: true });
  assert.equal(cmpNull.values[0], false);
  assert.equal(cmpNull.values[1], false);
  assert.equal(cmpNull.values[2], true);

  const eqNull = Formula.evaluate("prev(close, 1) == prev(close, 2)", c, { asCondition: true });
  assert.equal(eqNull.values[0], false);
  assert.equal(eqNull.values[1], false);
});

test("no look-ahead bias", () => {
  const { Formula } = loadChartAndFormula();
  const c1 = makeCandles(35);
  const c2 = makeCandles(35);
  c2[34].close = 999999;
  c2[34].high = 999999;
  c2[34].low = 1;
  c2[34].volume = 999999;

  for (const expr of [
    "sma(rsi(close, 14), 5)",
    "ema(close, 9) - ema(close, 21)",
    "atr(14)",
    "vwap(10)",
    "highest(high, 10)",
    "lowest(low, 10)",
    "stdev(close, 10)",
    "change(close, 5)",
    "prev(close, 5)",
  ]) {
    const r1 = Formula.evaluate(expr, c1).values.slice(0, 34);
    const r2 = Formula.evaluate(expr, c2).values.slice(0, 34);
    assert.deepEqual(r1, r2, `Look-ahead detected in ${expr}`);
  }
});

test("errors include position, suggestions, and reject unsafe or oversized inputs", () => {
  const { Formula } = loadChartAndFormula();
  const c = makeCandles(25);

  const typo = Formula.evaluate("1 + clos", c);
  assert.equal(typo.ok, false);
  assert.match(typo.error, /Unknown name 'clos' at character 5\./);
  assert.match(typo.error, /Did you mean close\?/);

  for (const bad of [
    "constructor",
    "__proto__",
    "toString",
    "window.alert(1)",
    "close + ".repeat(50),
    "(".repeat(25) + "close" + ")".repeat(25),
    "sma(close, 0)",
    "sma(close, 301)",
    "sma(close, 2.5)",
    "sma(close, close)",
    "atr(1, 2)",
    "",
  ]) {
    const r = Formula.evaluate(bad, c);
    assert.equal(r.ok, false, `Expected failure for: ${bad}`);
    assert.ok(r.error && r.error.length > 0);
  }
});
