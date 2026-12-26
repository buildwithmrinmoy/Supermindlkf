// Safe custom indicator formula tokenizer, parser and evaluator (no eval / no dynamic code).

(function (root) {
  const MAX_LEN = 300;
  const MAX_DEPTH = 12;
  const MIN_PERIOD = 1;
  const MAX_PERIOD = 300;

  const SERIES = new Set(["open", "high", "low", "close", "volume", "hl2", "hlc3"]);
  const KEYWORDS = new Set(["and", "or", "not"]);
  const FUNCS = new Map([
    ["sma", ["series", "period"]],
    ["ema", ["series", "period"]],
    ["rsi", ["series", "period"]],
    ["atr", ["period"]],
    ["vwap", ["period"]],
    ["highest", ["series", "period"]],
    ["lowest", ["series", "period"]],
    ["stdev", ["series", "period"]],
    ["change", ["series", "period"]],
    ["prev", ["series", "period"]],
    ["abs", ["series"]],
    ["min", ["series", "series"]],
    ["max", ["series", "series"]],
    ["crossover", ["series", "series"]],
    ["crossunder", ["series", "series"]],
  ]);
  const ALL_NAMES = [...SERIES, ...FUNCS.keys(), ...KEYWORDS];

  class FormulaError extends Error {
    constructor(message, pos = 1) {
      super(message);
      this.name = "FormulaError";
      this.pos = pos;
    }
  }

  function editDistance(a, b) {
    const dp = Array.from({ length: a.length + 1 }, (_, i) => [i]);
    for (let j = 1; j <= b.length; j++) dp[0][j] = j;
    for (let i = 1; i <= a.length; i++) {
      for (let j = 1; j <= b.length; j++) {
        const cost = a[i - 1] === b[j - 1] ? 0 : 1;
        dp[i][j] = Math.min(dp[i - 1][j] + 1, dp[i][j - 1] + 1, dp[i - 1][j - 1] + cost);
      }
    }
    return dp[a.length][b.length];
  }

  function suggestName(raw) {
    const target = raw.toLowerCase();
    let best = null;
    let bestDist = 3;
    for (const candidate of ALL_NAMES) {
      const d = editDistance(target, candidate);
      if (d < bestDist) {
        bestDist = d;
        best = candidate;
      }
    }
    return best;
  }

  function tokenize(src) {
    const tokens = [];
    let i = 0;
    while (i < src.length) {
      const ch = src[i];
      if (ch === " " || ch === "\t" || ch === "\n" || ch === "\r") {
        i++;
        continue;
      }
      const pos = i + 1;
      const two = src.slice(i, i + 2);
      if (two === ">=" || two === "<=" || two === "==" || two === "!=") {
        tokens.push({ type: "OP", value: two, pos });
        i += 2;
        continue;
      }
      if ("+-*/><".includes(ch)) {
        tokens.push({ type: "OP", value: ch, pos });
        i++;
        continue;
      }
      if (ch === "(" || ch === ")" || ch === ",") {
        tokens.push({ type: ch, value: ch, pos });
        i++;
        continue;
      }
      if (ch >= "0" && ch <= "9") {
        let end = i;
        let dots = 0;
        while (end < src.length) {
          const c = src[end];
          if (c >= "0" && c <= "9") {
            end++;
          } else if (c === "." && dots === 0) {
            dots++;
            end++;
          } else {
            break;
          }
        }
        const raw = src.slice(i, end);
        if (raw.endsWith(".")) {
          throw new FormulaError(`Invalid number '${raw}' at character ${pos}.`, pos);
        }
        const num = Number(raw);
        if (!Number.isFinite(num)) {
          throw new FormulaError(`Invalid number '${raw}' at character ${pos}.`, pos);
        }
        tokens.push({ type: "NUM", value: num, raw, pos });
        i = end;
        continue;
      }
      if ((ch >= "a" && ch <= "z") || (ch >= "A" && ch <= "Z") || ch === "_") {
        let end = i + 1;
        while (
          end < src.length &&
          ((src[end] >= "a" && src[end] <= "z") ||
            (src[end] >= "A" && src[end] <= "Z") ||
            (src[end] >= "0" && src[end] <= "9") ||
            src[end] === "_")
        ) {
          end++;
        }
        const raw = src.slice(i, end);
        const lower = raw.toLowerCase();
        tokens.push({ type: KEYWORDS.has(lower) ? "KW" : "IDENT", value: lower, raw, pos });
        i = end;
        continue;
      }
      throw new FormulaError(`Unexpected character '${ch}' at character ${pos}.`, pos);
    }
    tokens.push({ type: "EOF", value: "", pos: src.length + 1 });
    return tokens;
  }

  function compile(expr) {
    if (typeof expr !== "string") {
      throw new FormulaError("Formula must be text.", 1);
    }
    if (expr.length > MAX_LEN) {
      throw new FormulaError(`Formula is too long (maximum ${MAX_LEN} characters).`, MAX_LEN + 1);
    }
    if (!expr.trim()) {
      throw new FormulaError("Formula cannot be empty.", 1);
    }

    const tokens = tokenize(expr);
    if (tokens.length === 1) {
      throw new FormulaError("Formula cannot be empty.", 1);
    }

    let idx = 0;
    let depth = 0;
    const peek = () => tokens[idx];
    const next = () => tokens[idx++];

    function enterDepth(pos) {
      depth++;
      if (depth > MAX_DEPTH) {
        throw new FormulaError(`Expression is too deeply nested at character ${pos}.`, pos);
      }
    }
    function exitDepth() {
      depth--;
    }

    function parseOr() {
      let left = parseAnd();
      while (peek().type === "KW" && peek().value === "or") {
        const op = next();
        const right = parseAnd();
        left = { kind: "bin", op: "or", left, right, pos: op.pos };
      }
      return left;
    }

    function parseAnd() {
      let left = parseNot();
      while (peek().type === "KW" && peek().value === "and") {
        const op = next();
        const right = parseNot();
        left = { kind: "bin", op: "and", left, right, pos: op.pos };
      }
      return left;
    }

    function parseNot() {
      if (peek().type === "KW" && peek().value === "not") {
        const op = next();
        enterDepth(op.pos);
        const arg = parseNot();
        exitDepth();
        return { kind: "unary", op: "not", arg, pos: op.pos };
      }
      return parseCompare();
    }

    function parseCompare() {
      let left = parseAdd();
      while (peek().type === "OP" && [">", "<", ">=", "<=", "==", "!="].includes(peek().value)) {
        const op = next();
        const right = parseAdd();
        left = { kind: "cmp", op: op.value, left, right, pos: op.pos };
      }
      return left;
    }

    function parseAdd() {
      let left = parseMul();
      while (peek().type === "OP" && (peek().value === "+" || peek().value === "-")) {
        const op = next();
        const right = parseMul();
        left = { kind: "bin", op: op.value, left, right, pos: op.pos };
      }
      return left;
    }

    function parseMul() {
      let left = parseUnary();
      while (peek().type === "OP" && (peek().value === "*" || peek().value === "/")) {
        const op = next();
        const right = parseUnary();
        left = { kind: "bin", op: op.value, left, right, pos: op.pos };
      }
      return left;
    }

    function parseUnary() {
      if (peek().type === "OP" && peek().value === "-") {
        const op = next();
        enterDepth(op.pos);
        const arg = parseUnary();
        exitDepth();
        return { kind: "unary", op: "-", arg, pos: op.pos };
      }
      return parsePrimary();
    }

    function parsePrimary() {
      const tok = peek();
      if (tok.type === "NUM") {
        next();
        return { kind: "num", value: tok.value, pos: tok.pos };
      }
      if (tok.type === "(") {
        next();
        enterDepth(tok.pos);
        if (peek().type === ")") {
          throw new FormulaError(`Empty brackets at character ${tok.pos}.`, tok.pos);
        }
        const inner = parseOr();
        if (peek().type !== ")") {
          throw new FormulaError(`Missing ')' at character ${peek().pos}.`, peek().pos);
        }
        next();
        exitDepth();
        return inner;
      }
      if (tok.type === "IDENT") {
        next();
        if (peek().type === "(") {
          if (!FUNCS.has(tok.value)) {
            const hint = suggestName(tok.raw);
            throw new FormulaError(
              `Unknown function '${tok.raw}' at character ${tok.pos}.${hint ? ` Did you mean ${hint}?` : ""}`,
              tok.pos
            );
          }
          const spec = FUNCS.get(tok.value);
          next(); // '('
          enterDepth(tok.pos);
          const args = [];
          if (peek().type !== ")") {
            args.push(parseOr());
            while (peek().type === ",") {
              next();
              args.push(parseOr());
            }
          }
          if (peek().type !== ")") {
            throw new FormulaError(`Missing ')' after ${tok.value} arguments at character ${peek().pos}.`, peek().pos);
          }
          next(); // ')'
          exitDepth();

          if (args.length !== spec.length) {
            throw new FormulaError(
              `Function ${tok.value} expects ${spec.length} argument${spec.length === 1 ? "" : "s"} at character ${tok.pos}.`,
              tok.pos
            );
          }
          for (let a = 0; a < spec.length; a++) {
            if (spec[a] === "period") {
              const node = args[a];
              if (
                node.kind !== "num" ||
                !Number.isInteger(node.value) ||
                node.value < MIN_PERIOD ||
                node.value > MAX_PERIOD
              ) {
                throw new FormulaError(
                  `Period for ${tok.value} must be a whole number from ${MIN_PERIOD} to ${MAX_PERIOD} at character ${node.pos}.`,
                  node.pos
                );
              }
            }
          }
          return { kind: "call", name: tok.value, args, pos: tok.pos };
        }
        if (SERIES.has(tok.value)) {
          return { kind: "series", name: tok.value, pos: tok.pos };
        }
        const hint = suggestName(tok.raw);
        throw new FormulaError(
          `Unknown name '${tok.raw}' at character ${tok.pos}.${hint ? ` Did you mean ${hint}?` : ""}`,
          tok.pos
        );
      }
      throw new FormulaError(
        tok.type === "EOF"
          ? `Incomplete formula at character ${tok.pos}.`
          : `Unexpected '${tok.raw || tok.value}' at character ${tok.pos}.`,
        tok.pos
      );
    }

    const ast = parseOr();
    if (peek().type !== "EOF") {
      const rem = peek();
      throw new FormulaError(`Unexpected '${rem.raw || rem.value}' at character ${rem.pos}.`, rem.pos);
    }
    return ast;
  }

  function runSegmentWise(values, fn) {
    const n = values.length;
    const out = Array(n).fill(null);
    let i = 0;
    while (i < n) {
      while (i < n && (values[i] === null || values[i] === undefined || !Number.isFinite(values[i]))) {
        i++;
      }
      if (i >= n) break;
      let end = i;
      while (end < n && values[end] !== null && values[end] !== undefined && Number.isFinite(values[end])) {
        end++;
      }
      const slice = i === 0 && end === n ? values : values.slice(i, end);
      const res = fn(slice);
      for (let k = 0; k < res.length; k++) {
        const v = res[k];
        out[i + k] = v !== null && v !== undefined && Number.isFinite(v) ? v : null;
      }
      i = end;
    }
    return out;
  }

  function numVal(v) {
    return typeof v === "number" && Number.isFinite(v) ? v : null;
  }

  function toNumSeries(arr) {
    return arr.map((v) => (typeof v === "boolean" ? (v ? 1 : 0) : numVal(v)));
  }

  function toBool(v) {
    if (v === null || v === undefined) return false;
    if (typeof v === "boolean") return v;
    return typeof v === "number" && Number.isFinite(v) && v !== 0;
  }

  function evalAst(node, candles, ind) {
    const len = candles.length;

    if (node.kind === "num") {
      return Array(len).fill(node.value);
    }

    if (node.kind === "series") {
      return candles.map((c) => {
        if (!c) return null;
        if (node.name === "hl2") {
          return Number.isFinite(c.high) && Number.isFinite(c.low) ? (c.high + c.low) / 2 : null;
        }
        if (node.name === "hlc3") {
          return Number.isFinite(c.high) && Number.isFinite(c.low) && Number.isFinite(c.close)
            ? (c.high + c.low + c.close) / 3
            : null;
        }
        return numVal(c[node.name]);
      });
    }

    if (node.kind === "unary") {
      const arg = evalAst(node.arg, candles, ind);
      if (node.op === "not") {
        return arg.map((v) => !toBool(v));
      }
      return arg.map((v) => {
        const x = numVal(v);
        return x === null ? null : -x;
      });
    }

    if (node.kind === "bin") {
      const left = evalAst(node.left, candles, ind);
      const right = evalAst(node.right, candles, ind);
      if (node.op === "and") return left.map((l, i) => toBool(l) && toBool(right[i]));
      if (node.op === "or") return left.map((l, i) => toBool(l) || toBool(right[i]));
      return left.map((l, i) => {
        const a = numVal(l);
        const b = numVal(right[i]);
        if (a === null || b === null) return null;
        let out;
        if (node.op === "+") out = a + b;
        else if (node.op === "-") out = a - b;
        else if (node.op === "*") out = a * b;
        else if (node.op === "/") out = b === 0 ? null : a / b;
        return out !== null && Number.isFinite(out) ? out : null;
      });
    }

    if (node.kind === "cmp") {
      const left = evalAst(node.left, candles, ind);
      const right = evalAst(node.right, candles, ind);
      return left.map((l, i) => {
        const a = numVal(l);
        const b = numVal(right[i]);
        if (a === null || b === null) return false;
        if (node.op === ">") return a > b;
        if (node.op === "<") return a < b;
        if (node.op === ">=") return a >= b;
        if (node.op === "<=") return a <= b;
        if (node.op === "==") return a === b;
        return a !== b;
      });
    }

    if (node.kind === "call") {
      const name = node.name;
      if (name === "atr") {
        const n = node.args[0].value;
        return ind.atr(candles, n).map((v) => numVal(v));
      }
      if (name === "vwap") {
        const n = node.args[0].value;
        return ind.vwap(candles, n).map((v) => numVal(v));
      }

      const aVals = toNumSeries(evalAst(node.args[0], candles, ind));

      if (name === "sma") {
        const n = node.args[1].value;
        return runSegmentWise(aVals, (seg) => ind.sma(seg, n));
      }
      if (name === "ema") {
        const n = node.args[1].value;
        return runSegmentWise(aVals, (seg) => ind.ema(seg, n));
      }
      if (name === "rsi") {
        const n = node.args[1].value;
        return runSegmentWise(aVals, (seg) => ind.rsi(seg, n));
      }
      if (name === "highest" || name === "lowest" || name === "stdev") {
        const n = node.args[1].value;
        const out = Array(len).fill(null);
        for (let i = n - 1; i < len; i++) {
          let valid = true;
          let sum = 0;
          let best = name === "highest" ? -Infinity : Infinity;
          for (let j = i - n + 1; j <= i; j++) {
            const v = aVals[j];
            if (v === null) {
              valid = false;
              break;
            }
            if (name === "highest" && v > best) best = v;
            else if (name === "lowest" && v < best) best = v;
            else if (name === "stdev") sum += v;
          }
          if (!valid) continue;
          if (name === "stdev") {
            const mean = sum / n;
            let sq = 0;
            for (let j = i - n + 1; j <= i; j++) sq += (aVals[j] - mean) ** 2;
            const res = Math.sqrt(sq / n);
            out[i] = Number.isFinite(res) ? res : null;
          } else {
            out[i] = best;
          }
        }
        return out;
      }
      if (name === "change") {
        const n = node.args[1].value;
        return aVals.map((v, i) => (i >= n && v !== null && aVals[i - n] !== null ? v - aVals[i - n] : null));
      }
      if (name === "prev") {
        const n = node.args[1].value;
        return aVals.map((_, i) => (i >= n ? aVals[i - n] : null));
      }
      if (name === "abs") {
        return aVals.map((v) => (v === null ? null : Math.abs(v)));
      }

      const bVals = toNumSeries(evalAst(node.args[1], candles, ind));
      if (name === "min") {
        return aVals.map((a, i) => (a === null || bVals[i] === null ? null : Math.min(a, bVals[i])));
      }
      if (name === "max") {
        return aVals.map((a, i) => (a === null || bVals[i] === null ? null : Math.max(a, bVals[i])));
      }
      if (name === "crossover") {
        return aVals.map((a, i) =>
          i >= 1 &&
          a !== null &&
          bVals[i] !== null &&
          aVals[i - 1] !== null &&
          bVals[i - 1] !== null &&
          aVals[i - 1] <= bVals[i - 1] &&
          a > bVals[i]
        );
      }
      if (name === "crossunder") {
        return aVals.map((a, i) =>
          i >= 1 &&
          a !== null &&
          bVals[i] !== null &&
          aVals[i - 1] !== null &&
          bVals[i - 1] !== null &&
          aVals[i - 1] >= bVals[i - 1] &&
          a < bVals[i]
        );
      }
    }
    return Array(len).fill(null);
  }

  function resolveIndicators(opts) {
    const ind = (opts && opts.indicators) || (typeof root.Indicators !== "undefined" ? root.Indicators : null);
    if (!ind) throw new FormulaError("Chart indicators helper is not loaded.", 1);
    return ind;
  }

  function evaluate(expr, candles = [], opts = {}) {
    try {
      const ast = compile(expr);
      const ind = resolveIndicators(opts);
      const raw = evalAst(ast, candles, ind);
      const values = opts.asCondition ? raw.map(toBool) : toNumSeries(raw);
      const latest = values.length ? values[values.length - 1] : null;
      return { ok: true, values, latest };
    } catch (err) {
      if (err instanceof FormulaError) {
        return { ok: false, error: err.message, pos: err.pos };
      }
      return { ok: false, error: err && err.message ? err.message : "Invalid formula.", pos: 1 };
    }
  }

  function computeArrows(buyExpr, sellExpr, candles = [], opts = {}) {
    const closedCount = Number.isInteger(opts.closedCount)
      ? Math.max(0, Math.min(opts.closedCount, candles.length))
      : candles.length;
    const slice = candles.slice(0, closedCount);
    if (!slice.length) return [];

    const buyTrim = (buyExpr || "").trim();
    const sellTrim = (sellExpr || "").trim();
    const buyRes = buyTrim ? evaluate(buyTrim, slice, { ...opts, asCondition: true }) : null;
    const sellRes = sellTrim ? evaluate(sellTrim, slice, { ...opts, asCondition: true }) : null;
    if (buyRes && !buyRes.ok) throw new FormulaError(buyRes.error, buyRes.pos);
    if (sellRes && !sellRes.ok) throw new FormulaError(sellRes.error, sellRes.pos);

    const arrows = [];
    for (let i = 1; i < slice.length; i++) {
      if (buyRes && buyRes.values[i] === true && buyRes.values[i - 1] !== true) {
        arrows.push({ time: slice[i].time, side: "buy" });
      }
      if (sellRes && sellRes.values[i] === true && sellRes.values[i - 1] !== true) {
        arrows.push({ time: slice[i].time, side: "sell" });
      }
    }
    return arrows;
  }

  const Formula = {
    MAX_LEN,
    MAX_DEPTH,
    SERIES: [...SERIES],
    FUNCTIONS: [...FUNCS.keys()],
    compile,
    evaluate,
    computeArrows,
  };

  if (typeof window !== "undefined") window.Formula = Formula;
  if (typeof module !== "undefined" && module.exports) module.exports = Formula;
  root.Formula = Formula;
})(typeof globalThis !== "undefined" ? globalThis : this);
