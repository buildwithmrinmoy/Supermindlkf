/* Strategy workspace. Order submission belongs to the server; the browser edits and previews. */
(() => {
  "use strict";
  const $ = (id) => document.getElementById(id);
  if (!$('strategyWorkspace')) return;
  const portal = window.NiyamPortal;
  const ui = window.NiyamUI;
  const api = (path, method, body) => portal.apiFetch(path, method ? { method, ...(body === undefined ? {} : { body: JSON.stringify(body) }) } : {});
  const esc = (v) => portal.escapeHtml(String(v ?? ""));
  const clone = (v) => JSON.parse(JSON.stringify(v));
  const money = (v) => v == null || !Number.isFinite(Number(v)) ? "—" : portal.fmtInr(Number(v));
  const num = (v, digits = 8) => v == null || !Number.isFinite(Number(v)) ? "—" : Number(v).toLocaleString("en-IN", { maximumFractionDigits: digits });
  const time = (v) => v ? new Date(v).toLocaleTimeString("en-IN", { timeZone: "Asia/Kolkata", hour12: false }) : "—";
  const badge = (v, label) => `<span class="sw-status ${esc(String(v).toLowerCase())}">${esc(label || String(v).replaceAll("_", " "))}</span>`;
  const modes = {
    CMP: ["CMP", "Current market price", "◎", "Price captured when you start this strategy."],
    ATP: ["ATP", "Volume-weighted average", "≋", "Rolling 60-minute volume-weighted average price."],
    FIXED: ["FIXED", "Your reference price", "⊕", "The fixed reference price you enter."],
    HIGH_LOW: ["HIGH / LOW", "Trade the price range", "↕", "The 24-hour low for buys and the 24-hour high for sells."],
    REVERSE: ["REVERSE", "Reverse the entry bands", "⇄", "Price captured on start, updated after each successful strategy exit. Entry bands are inverted."],
    CLOSE: ["CLOSE", "Last closed minute candle", "◷", "The close of the last fully completed 1-minute candle."]
  };
  const advanced = [
    ["Sizing & exposure", [
      ["start_quantity", "SSQ Start Qty", "First order quantity. 0 uses the regular order quantity."],
      ["quantity_divisor", "Divides", "Divide the configured quantity by this number. Final quantity must match the exchange step.", "int"],
      ["max_position_quantity", "Max Po Range", "Maximum total open base quantity. 0 uses the open-entry cap only."],
      ["increment_quantity", "Incre Lot", "Quantity added per completed entry count. 0 keeps order size fixed."],
      ["max_entry_quantity", "Max Incre Lot", "Maximum final quantity for any one entry. Required for quantity increases."],
      ["max_margin_pct", "Margin %", "Maximum percentage of account equity allocated to open margin and the next entry fee."],
      ["extra_orders", "Extra Orders (M25 P25)", "Additional entries allowed beyond the total order limit. Still one attempt per interval.", "int"],
      ["averaging_gap_pct", "Average %", "Minimum absolute price movement from the latest entry before adding another entry."],
      ["advance_buy_pct", "Diff 1st/Adv buy", "Additional buy entries require at least this percentage movement from the latest entry."],
      ["advance_sell_pct", "Diff 2nd/Adv Sell", "Additional sell entries require at least this percentage movement from the latest entry."]
    ]],
    ["Timing & re-entry", [
      ["start_delay_seconds", "Strant Second", "Seconds after starting before any entry may execute.", "int"],
      ["ssq_timer_seconds", "SSQ Timer", "Minimum seconds between successful entries.", "int"],
      ["ssq_pct", "SSQ %", "Minimum absolute movement from the latest open entry before another entry."],
      ["fixed_min_pct", "FM %", "Timed entries require this movement from the activation price. 0 disables the filter."],
      ["close_restart_pct", "Close Restart %", "After closing, wait for this movement from the last exit price before opening again."],
      ["cooldown_seconds", "Post-close cooldown", "Seconds to wait after closing an entry.", "int"],
      ["square_off_time", "Sq off Time (IST)", "Close all owned entries and stop new entries at this time each day. Leave blank to disable.", "time"],
      ["pending_only", "Pending Order Only", "Require the entry price band even for single-side timed entries. This is a server trigger, not an exchange limit order.", "bool"]
    ]],
    ["Targets, stops & trailing", [
      ["use_target", "SL TGT", "Enable the shared Buy & Sell Target exit.", "bool"],
      ["cut_stop_loss", "Cut SL", "Enable the configured hard price stop.", "bool"],
      ["initial_stop_pct", "ITC %", "Stop-loss percentage for the oldest open entry. 0 uses the regular stop loss."],
      ["trailing_pct", "Trailing distance %", "Close after this percentage retreat from the best price. 0 disables trailing."],
      ["trailing_activation_pct", "Tgt 1", "Profit percentage needed to activate trailing and the profit lock."],
      ["trailing_start_seconds", "Initial 1 SLTT", "Initial seconds before trailing exits can activate. Hard stops remain active.", "int"],
      ["trailing_wait_seconds", "SLTT Second", "Additional holding seconds before a trailing exit may execute.", "int"],
      ["profit_lock_pct", "MST ITC - TC %", "After Tgt 1 activation and a higher profit, close if profit falls back to this entry-price percentage. 0 disables."],
      ["basket_profit_pct", "Cut Profit %", "Close the full strategy basket at this gain on its average entry price. 0 disables."],
      ["close_target_pct", "Close Tgt %", "Alternative basket price-profit threshold. Cut Profit % takes priority if both are set."],
      ["close_as_net_position", "Close as Net Position", "Apply the shared target and regular stop to the basket's weighted average entry. Close all layers when reached.", "bool"],
      ["close_extra_position", "Close Extra Po", "Close oldest entries if total quantity exceeds Max Po Range plus Po Cut at Extra.", "bool"],
      ["position_cut_extra", "Po Cut at Extra", "Extra base quantity tolerated above Max Po Range before Close Extra Po closes a layer."],
      ["max_consecutive_losses", "Consecutive loss limit", "Pause new entries after this many consecutive losing or fee-negative closes.", "int"]
    ]],
    ["Calculation preferences", [
      ["amount_basis", "Linked amount means", "Price difference is recommended. Profit amount includes effective order quantity.", "basis"],
      ["surcharge_pct", "Custom estimated surcharge %", "Applied to doubled maker/taker fees. Your requested 25% is a custom estimate, not the exchange's published GST."]
    ]]
  ];
  const state = { rows: [], events: [], defaults: {}, columns: [], catalog: [], quotes: {}, selected: null, editing: null, kind: "CMP", draft: null, columnDraft: [], dirty: false, busy: false, refreshing: false, loaded: false, preview: null, previewToken: 0, editSession: 0, previewTimer: null, serverOffset: 0 };
  const form = $('swForm');
  const field = (name) => form.elements.namedItem(name);
  const rows = () => state.rows.filter(r => r.last_status !== "ARCHIVED");
  const account = (id) => portal.accounts.find(a => a.id === Number(id));
  const quote = (symbol) => state.quotes[symbol] || portal.watchlistData[symbol] || {};
  const mark = (symbol) => Number(quote(symbol).markPrice || quote(symbol).lastPrice || 0);
  const color = (n) => n < 0 ? "sw-negative" : n > 0 ? "sw-positive" : "";
  const effectiveQty = (s, count = 0) => {
    const base = count === 0 && Number(s.start_quantity) > 0 ? Number(s.start_quantity) : Number(s.quantity);
    const q = (base + Number(s.increment_quantity || 0) * count) / Number(s.quantity_divisor || 1);
    return Number(s.max_entry_quantity) > 0 ? Math.min(q, Number(s.max_entry_quantity)) : q;
  };
  const dist = (price, s, prefix, q = effectiveQty(s)) => s[`${prefix}_source`] === "percent" ? price * Number(s[`${prefix}_pct`]) / 100 : Number(s[`${prefix}_amount`]) / (s.amount_basis === "profit" ? q : 1);
  const pnlOf = (r) => mark(r.symbol) ? r.positions.reduce((a, t) => a + (mark(r.symbol) - Number(t.entry_price)) * Number(t.quantity) * (t.side === "LONG" ? 1 : -1), 0) : null;
  const countdown = (due) => {
    if (!due) return "—";
    const seconds = Math.max(0, Math.ceil((due - Date.now() - state.serverOffset) / 1000));
    return seconds ? `${Math.floor(seconds / 60)}m ${String(seconds % 60).padStart(2, "0")}s` : "Due now";
  };
  function normalizeColumns(saved) {
    const known = new Map(state.catalog.map(c => [c.id, c]));
    const used = new Set();
    const list = (saved || []).filter(c => known.has(c.id) && !used.has(c.id) && used.add(c.id)).map(c => ({ ...known.get(c.id), ...c }));
    state.catalog.forEach(c => { if (!used.has(c.id)) list.push({ ...c }); });
    list.find(c => c.id === "name").visible = true;
    return list;
  }
  function cell(r, id) {
    const s = r.settings, p = mark(r.symbol), pos = r.positions;
    const qty = pos.reduce((a, t) => a + Number(t.quantity), 0);
    const avg = qty ? pos.reduce((a, t) => a + Number(t.quantity) * Number(t.entry_price), 0) / qty : null;
    switch (id) {
      case "name": return `${esc(r.name)}<span class="sw-cell-secondary">${r.dry_run ? "Dry-run" : "Live"} · #${r.id}</span>`;
      case "symbol": return `<b>${esc(r.symbol)}</b>`;
      case "kind": return esc(modes[r.kind]?.[0] || r.kind);
      case "direction": return `<span class="${s.direction === "BUY" ? "sw-positive" : s.direction === "SELL" ? "sw-negative" : ""}">${esc(s.direction === "BOTH" ? "Buy & Sell" : s.direction)}</span>`;
      case "status": return badge(r.enabled ? "RUNNING" : r.last_status, r.enabled ? "● RUNNING" : undefined);
      case "ltp": return p ? money(p) : "—";
      case "quantity": return num(effectiveQty(s, r.entry_count));
      case "interval": case "every_min": return s.fixed_min_enabled ? `${s.interval_minutes} min` : "Price trigger";
      case "difference": return s.difference_source === "percent" ? `${num(s.difference_pct)}%` : `${money(s.difference_amount)}${s.amount_basis === "price" ? " / unit" : " profit"}`;
      case "target": case "buy_target": case "sell_target": return s.target_source === "percent" ? `${num(s.target_pct)}%` : money(s.target_amount);
      case "next_due": return r.enabled ? s.fixed_min_enabled ? `<span data-due="${r.next_due_ms}">${countdown(r.next_due_ms)}</span>` : "Watching price" : "—";
      case "net_qty": return qty ? `<span class="${pos[0].side === "SHORT" ? "sw-negative" : ""}">${pos[0].side === "SHORT" ? "−" : ""}${num(qty)}</span>` : "0";
      case "entry_price": return money(avg);
      case "pnl": { const n = pnlOf(r); return `<span class="${color(n)}">${money(n)}</span>`; }
      case "margin": return money(pos.reduce((a,t) => a + Number(t.margin), 0));
      case "entries": return `${r.entry_count} / ${Number(s.max_orders) + Number(s.extra_orders || 0)}`;
      case "leverage": return `${s.leverage}×`;
      case "account": return esc(account(r.account_id)?.label || "—");
      case "reason": return `<span title="${esc(r.last_reason)}">${esc(r.last_reason)}</span>`;
      case "reference": return money(r.kind === "FIXED" ? s.fixed_price : r.anchor_price);
      case "high": return money(quote(r.symbol).highPrice);
      case "low": return money(quote(r.symbol).lowPrice);
      case "maker_fee": case "taker_fee": {
        const spec = portal.contractOf(r.symbol), rate = spec?.[id === "maker_fee" ? "maker_fee_rate" : "taker_fee_rate"];
        return p && rate != null ? money(p * effectiveQty(s,r.entry_count) * rate * 2 * (1 + Number(s.surcharge_pct) / 100)) : "—";
      }
      case "is_hl": return r.kind === "HIGH_LOW" ? "Yes" : "No";
      case "cmp_by_time": return r.kind === "CMP" && s.fixed_min_enabled ? "Yes" : "No";
      case "product": return '<span title="Crypto perpetual contracts do not use equity MIS/CNC products">Perpetual</span>';
      case "revision": return esc(r.revision);
      case "save": return `<div class="sw-row-actions"><button type="button" data-sw="edit" data-id="${r.id}" title="Open settings to edit and save">Edit &amp; save</button></div>`;
      default: { const v = s[id]; return v == null || v === "" ? "—" : typeof v === "boolean" ? v ? "Yes" : "No" : esc(v); }
    }
  }
  function renderGrid() {
    const visible = state.columns.filter(c => c.visible);
    const search = $('swSearch').value.toLowerCase().trim(), filter = $('swStateFilter').value;
    const shown = rows().filter(r => `${r.name} ${r.symbol} ${r.kind}`.toLowerCase().includes(search) && (filter === "all" || filter === "running" && r.enabled || filter === "paused" && !r.enabled || filter === "open" && r.positions.length));
    const active = document.activeElement?.closest('#swGrid button');
    const focus = active && { action: active.dataset.sw, id: active.dataset.id };
    $('swGridHead').innerHTML = `<tr>${visible.map(c => `<th scope="col" class="${c.id === "name" ? "sw-sticky" : ""}">${esc(c.label)}</th>`).join("")}<th scope="col" class="sw-actions-cell">Controls</th></tr>`;
    $('swGridBody').innerHTML = shown.length ? shown.map(r => `<tr data-id="${r.id}" tabindex="0" aria-label="View ${esc(r.name)}" class="${r.id === state.selected ? "sw-selected" : ""}">${visible.map(c => `<td class="${c.id === "name" ? "sw-sticky" : ""}">${cell(r,c.id)}</td>`).join("")}<td class="sw-actions-cell"><div class="sw-row-actions"><button type="button" data-sw="${r.enabled ? "stop" : "start"}" data-id="${r.id}" class="${r.enabled ? "sw-pause" : "sw-run"}">${r.enabled ? "Pause" : "Start"}</button><button type="button" data-sw="edit" data-id="${r.id}" aria-label="Edit ${esc(r.name)}">Edit</button><button type="button" data-sw="duplicate" data-id="${r.id}" title="Duplicate strategy" aria-label="Duplicate ${esc(r.name)}">⧉</button></div></td></tr>`).join("") : `<tr><td colspan="${visible.length + 1}" class="sw-empty"><strong>${rows().length ? "No matching strategies" : "Your next strategy starts here"}</strong>${rows().length ? "Try another search or status filter." : "Choose a strategy type above, set your rules and save."}${rows().length ? "" : '<br><button type="button" class="btn btn-primary btn-sm" data-sw="new">＋ Create your first strategy</button>'}</td></tr>`;
    if (focus) $('swGrid').querySelector(`[data-sw="${focus.action}"][data-id="${focus.id}"]`)?.focus({ preventScroll:true });
    $('swGridCount').textContent = `${shown.length}`;
    $('swGrid').classList.toggle("sw-compact", portal.prefs?.strategy_grid?.density === "compact");
  }
  function renderMetrics() {
    const list = rows();
    $('swRunning').textContent = list.filter(r => r.enabled).length;
    $('swTotal').textContent = `${list.length} saved ${list.length === 1 ? "strategy" : "strategies"}`;
    $('swOpen').textContent = list.reduce((a,r) => a+r.positions.length,0);
    const unknown = list.some(r => r.positions.length && !mark(r.symbol));
    const pnl = unknown ? null : list.reduce((a,r) => a + (pnlOf(r) || 0),0);
    $('swPnl').textContent = money(pnl); $('swPnl').className = color(pnl);
    updateCountdowns();
  }
  function updateCountdowns() {
    document.querySelectorAll('[data-due]').forEach(el => { el.textContent = countdown(Number(el.dataset.due)); });
    const next = rows().filter(r => r.enabled && r.settings.fixed_min_enabled).sort((a,b) => a.next_due_ms-b.next_due_ms)[0];
    $('swNext').textContent = next ? countdown(next.next_due_ms) : "—";
    $('swNextLabel').textContent = next ? `${next.name} · ${time(next.next_due_ms)} IST` : "No timed entries scheduled";
  }
  function renderDetail() {
    const r = state.rows.find(r => r.id === state.selected);
    $('swDetail').hidden = !r;
    if (!r) return;
    $('swDetailTitle').textContent = `${r.name} · ${r.symbol}`;
    $('swDetailReason').textContent = `${r.last_reason} Loss counter: ${r.losses} / ${r.settings.max_consecutive_losses}.`;
    $('swDetailBody').innerHTML = r.positions.length ? `<table class="sw-grid"><thead><tr><th>Entry</th><th>Side</th><th>Quantity</th><th>Entry price</th><th>Target price</th><th>Open P/L</th></tr></thead><tbody>${r.positions.map(t => { const d = dist(Number(t.entry_price),r.settings,"target",Number(t.quantity)); const target = Number(t.entry_price) + d*(t.side === "LONG"?1:-1); const p = mark(r.symbol) ? (mark(r.symbol)-Number(t.entry_price))*Number(t.quantity)*(t.side === "LONG"?1:-1) : null; return `<tr><td>#${t.id}</td><td>${esc(t.side)}</td><td>${num(t.quantity)}</td><td>${money(t.entry_price)}</td><td>${r.settings.use_target ? money(target) : "Off"}</td><td class="${color(p)}">${money(p)}</td></tr>`; }).join("")}</tbody></table><p class="sw-muted" style="margin-top:12px">Targets use ${r.settings.close_as_net_position ? "the basket average entry" : "each entry price"}. Manage manual closes in <a href="/positions">Positions</a>.</p>` : '<div class="sw-muted">No open entries. Scheduled and price-trigger events appear in execution activity.</div>';
    $('swDetailBody').innerHTML += `<div class="sw-heading-actions" style="margin-top:15px"><button type="button" class="btn btn-outline btn-sm" data-sw="reset_losses" data-id="${r.id}">Reset loss counter</button><button type="button" class="btn btn-outline btn-sm" data-sw="archive" data-id="${r.id}">Archive strategy</button></div>`;
  }
  function renderActivity() {
    const list = state.events.filter(e => !$('swOnlySelected').checked || e.strategy_id === state.selected);
    $('swEventCount').textContent = list.length;
    $('swActivityBody').innerHTML = list.length ? list.map(e => `<tr><td title="${esc(new Date(e.time).toLocaleString('en-IN',{timeZone:'Asia/Kolkata'}))}">${time(e.time)}</td><td>${esc(e.name)}</td><td>${esc(e.symbol)}</td><td>${esc(e.action)}</td><td>${badge(e.status)}</td><td>${esc(e.reason)}${['NEEDS_REVIEW','SUBMITTING'].includes(e.status)?` <button class="sw-text-btn" type="button" data-sw="reconcile" data-id="${e.strategy_id}" data-execution="${e.id}">Recheck exchange fills</button>`:''}</td></tr>`).join("") : '<tr><td colspan="6" class="sw-empty">No execution activity yet. Save and start a strategy to begin.</td></tr>';
  }
  async function refresh() {
    if (state.refreshing) return;
    state.refreshing = true;
    try {
      const data = await api('/api/strategies');
      state.rows=data.strategies; state.events=data.events; state.defaults=data.defaults; state.catalog=data.columns; state.quotes={...state.quotes,...data.quotes}; state.serverOffset=data.server_time_ms-Date.now();
      state.columns=normalizeColumns(portal.prefs?.strategy_grid?.columns);
      state.loaded=true;
      renderGrid(); renderMetrics(); renderDetail(); renderActivity();
      $('swError').hidden=data.scheduler_online !== false;
      if(data.scheduler_online === false) $('swError').textContent='Automatic execution is offline. You can review and save settings; scheduled trades and automatic exits require the trading service to reconnect.';
      $('swConnection').textContent=data.scheduler_online === false?'Execution offline':'Connected'; $('swConnection').classList.toggle('is-live',data.scheduler_online !== false);
    } catch(err) {
      $('swError').textContent=`Workspace update failed: ${err.message}`; $('swError').hidden=false;
      $('swConnection').textContent='Update interrupted'; $('swConnection').classList.remove('is-live');
    } finally { state.refreshing=false; }
  }
  function renderModes() {
    $('swModes').innerHTML=Object.entries(modes).map(([key,[title,sub,icon]])=>`<button type="button" class="sw-mode" data-sw="new" data-kind="${key}"><span class="sw-mode-icon" aria-hidden="true">${icon}</span><span class="sw-mode-arrow" aria-hidden="true">↗</span><b>${title}</b><small>${sub}</small></button>`).join('');
    $('swEditorModes').innerHTML=Object.entries(modes).map(([key,[title]])=>`<button type="button" class="sw-type-tab" data-sw="mode" data-kind="${key}" aria-pressed="false">${title}</button>`).join('');
    $('swAdvancedFields').innerHTML=advanced.map(([group,fields])=>`<h3 class="sw-advanced-group">${group}</h3><div class="sw-fields-2">${fields.map(([key,label,help,type])=>type==='bool'?`<label class="sw-check"><input name="${key}" type="checkbox"/><span>${label}<small>${help}</small></span></label>`:`<label class="sw-field">${label}${type==='basis'?`<select name="${key}"><option value="price">Price difference per unit</option><option value="profit">Estimated total profit amount</option></select>`:`<input name="${key}" type="${type==='time'?'time':'number'}" ${type==='time'?'':'min="0" step="'+(type==='int'?'1':'any')+'"'} />`}<small>${help}</small></label>`).join('')}</div>`).join('');
  }
  function read() {
    const settings=clone(state.draft || state.defaults);
    for (const [key,defaultValue] of Object.entries(state.defaults)) {
      const el=field(key); if(!el) continue;
      if(key==='direction') settings[key]=el.value;
      else if(el.type==='checkbox') settings[key]=el.checked;
      else if(el.type==='number') settings[key]=el.value===''?0:Number(el.value);
      else settings[key]=el.value==='' && defaultValue===null?null:el.value;
    }
    return {account_id:Number(field('account_id').value),name:field('name').value.trim() || `${field('symbol').value} ${modes[state.kind][0]}`,symbol:field('symbol').value,kind:state.kind,settings,revision:state.editing?.revision ?? null,strategy_id:state.editing?.id??null};
  }
  function write(settings) {
    for(const [key,value] of Object.entries(settings)) {const el=field(key); if(!el)continue; if(el.type==='checkbox')el.checked=Boolean(value); else el.value=value??'';}
  }
  async function openEditor(kind='CMP', row=null, duplicate=false) {
    if (!state.loaded) { await refresh(); if(!state.loaded)return; }
    if (!portal.accounts.length) { ui.toast('Connect your trading account first in My Account.','error');return; }
    if (row?.enabled && !duplicate) {
      if (!await ui.confirm({title:'Pause entries to edit?',message:'Open positions will continue to be monitored. New entries pause until you start this strategy again.',confirmText:'Pause & edit'}))return;
      await strategyAction(row,'stop'); row=state.rows.find(r=>r.id===row.id);
    }
    state.editSession++; state.previewToken++; state.preview=null; state.editing=duplicate?null:row; state.kind=kind; state.draft={...clone(state.defaults),...clone(row?.settings||{})}; state.dirty=false;
    if(!row && kind!=='CMP'){state.draft.fixed_min_enabled=false;state.draft.direction='BOTH';}
    $('swEditorError').hidden=true;
    field('account_id').innerHTML=portal.accounts.map(a=>`<option value="${a.id}">${esc(a.label)}</option>`).join('');
    field('account_id').value=row?.account_id||portal.activeAccountId||portal.accounts[0].id;
    field('account_id').disabled=Boolean(state.editing);
    const contracts=portal.contracts || [];
    const items=Array.isArray(contracts)?contracts:Object.values(contracts);
    const symbols=new Set([...(items.map(c=>c.symbol)),row?.symbol||portal.chartSymbol||'BTCINR']);
    field('symbol').innerHTML=[...symbols].sort().map(s=>`<option value="${esc(s)}">${esc(s)}</option>`).join('');
    field('symbol').value=row?.symbol||portal.chartSymbol||'BTCINR';
    if(!row && kind==='FIXED')state.draft.fixed_price=mark(field('symbol').value)||0;
    field('name').value=row?`${row.name}${duplicate?' · copy':''}`:`${field('symbol').value} · ${modes[kind][0]}`;
    if(duplicate)state.draft.rules_acknowledged=false;
    write(state.draft);
    $('swEditorEyebrow').textContent=state.editing?`EDIT STRATEGY #${row.id} · REVISION ${row.revision}`:'NEW STRATEGY';
    updateEditorMode();
    $('swEditor').showModal(); field('name').focus();
    state.initialPayload=JSON.stringify(read());
    updateLocalPreview(); requestPreview();
  }
  function updateEditorMode() {
    $('swEditorTitle').textContent=`${modes[state.kind][0]} strategy`;
    $('swEditorModes').querySelectorAll('button').forEach(b=>b.setAttribute('aria-pressed',String(b.dataset.kind===state.kind)));
    $('swFixedPriceField').hidden=state.kind!=='FIXED';
    field('fixed_price').required=state.kind==='FIXED';
    const spec=portal.contractOf(field('symbol').value);
    field('leverage').max=spec?.max_leverage||1000;
    $('swLeverageHint').textContent=spec?`Up to ${spec.max_leverage}× for this instrument`:'';
    $('swQuantityHint').textContent=spec?`${spec.base_asset||'Base'} units · minimum ${num(spec.min_qty)} · step ${num(spec.qty_step)}`:'Quantity in base units';
    field('interval_minutes').disabled=!field('fixed_min_enabled').checked;
  }
  function syncLinked(prefix, reference, s) {
    if(!(reference>0))return;
    const pct=field(`${prefix}_pct`), amount=field(`${prefix}_amount`);
    const factor=s.amount_basis==='profit'?effectiveQty(s,state.editing?.entry_count||0):1;
    if(!(factor>0))return;
    if(s[`${prefix}_source`]==='amount') { if(amount.value!=='' && document.activeElement!==pct)pct.value=String(Number((Number(amount.value)/factor/reference*100).toPrecision(10))); }
    else if(pct.value!=='' && document.activeElement!==amount)amount.value=String(Number((reference*Number(pct.value)/100*factor).toPrecision(10)));
  }
  function ruleText(payload) {
    const s=payload.settings;
    const ref=modes[state.kind][3];
    const timed=s.fixed_min_enabled&&!s.pending_only&&s.direction!=='BOTH';
    const rule=timed?`Attempt a ${s.direction.toLowerCase()} at the market every ${s.interval_minutes} minutes, regardless of the Fixed Difference band.`:`${state.kind==='REVERSE'?'Buy above the reference plus Fixed Difference; sell below the reference minus Fixed Difference.':'Buy below the reference minus Fixed Difference; sell above the reference plus Fixed Difference.'} ${s.direction==='BOTH'?'Both directions are eligible; opposite orders wait until the current basket closes.':`Only ${s.direction.toLowerCase()} entries are allowed.`} ${s.fixed_min_enabled?`Evaluate once every ${s.interval_minutes} minutes.`:'Watch the price continuously on the server.'}`;
    return `${ref} ${rule} Add same-side entries up to ${s.max_open_entries} open entries and ${Number(s.max_orders)+Number(s.extra_orders||0)} total entries. Missed intervals are skipped. These are the documented rules for this workspace.`;
  }
  function updateLocalPreview() {
    if(!$('swEditor').open)return;
    let payload=read(), s=payload.settings;
    const p=state.preview && state.preview.symbol===payload.symbol?Number(state.preview.price):mark(payload.symbol);
    const reference=state.kind==='FIXED'?Number(s.fixed_price):state.preview?.symbol===payload.symbol?Number(state.preview.reference_price||p):p;
    syncLinked('difference',reference,s); syncLinked('target',p,s); payload=read(); s=payload.settings;
    const q=effectiveQty(s,state.editing?.entry_count||0),notional=p*q,target=p?dist(p,s,'target',q):0,diff=reference?dist(reference,s,'difference',q):0;
    const spec=portal.contractOf(payload.symbol);
    $('swPreviewSymbol').textContent=payload.symbol;
    $('swPreviewPrice').textContent=p?money(p):'—';
    const acct=account(payload.account_id),live=acct?.bot_config?.dry_run===false;
    $('swPreviewMode').textContent=acct?.mode==='demo'?'DEMO · VIRTUAL':live?'LIVE ACCOUNT':'DRY-RUN'; $('swPreviewMode').classList.toggle('is-real',live);
    $('swRuleText').textContent=ruleText(payload);
    $('swPreviewNumbers').innerHTML=[['Reference for Fixed Diff',reference?money(reference):'—'],['Effective entry quantity',num(q)],['Order value',p?money(notional):'—'],['Estimated margin',p&&s.leverage?money(notional/s.leverage):'—'],['Max open entries',num(s.max_open_entries)],['Fixed Diff · money effect',p?money(diff*q):'—'],['Buy target price',p?money(p+target):'—'],['Sell target price',p?money(p-target):'—'],['Target · before fees',p?money(target*q):'—']].map(([label,value])=>`<div><dt>${esc(label)}</dt><dd>${esc(value)}</dd></div>`).join('');
    $('swFeeSurcharge').textContent=`+ ${num(s.surcharge_pct)}% custom surcharge`;
    for(const type of ['maker','taker']){const rate=spec?.[`${type}_fee_rate`];$(`sw${type==='maker'?'Maker':'Taker'}Fee`).textContent=p&&rate!=null?money(notional*rate*2*(1+Number(s.surcharge_pct)/100)):'Unavailable';}
    $('swDifferenceHint').textContent=s.fixed_min_enabled&&!s.pending_only&&s.direction!=='BOTH'?'Timed single-side entries use market price. Enable Pending Order Only to require this band.':`Linked to ${state.kind==='FIXED'?'your fixed price':'the selected reference'}. Estimated movement for this order: ${p?money(diff*q):'—'}.`;
    document.querySelectorAll('.sw-amount-label').forEach(el=>el.textContent=s.amount_basis==='profit'?'₹ profit':'₹ / unit');
  }
  function requestPreview() {
    clearTimeout(state.previewTimer);const token=++state.previewToken,session=state.editSession;
    state.previewTimer=setTimeout(async()=>{
      if(!$('swEditor').open)return;
      try {
        const payload=read(); const result=await api('/api/strategies/preview','POST',payload);
        if(token!==state.previewToken||session!==state.editSession||!$('swEditor').open)return;
        state.preview={...result,symbol:payload.symbol};
        $('swPreviewTime').textContent=`Quote at ${time(result.as_of_ms)} IST`;
        $('swPreviewProblem').textContent=result.problem?`Entry blocked: ${result.problem}`:result.reference_available===false?'Reference price unavailable. Wait for market data.':'Market orders use taker pricing. Excludes funding and slippage.';
        updateLocalPreview();
        // Server Decimal calculation is authoritative for displayed fee totals.
        $('swMakerFee').textContent=result.maker?money(result.maker.total):'Unavailable';
        $('swTakerFee').textContent=result.taker?money(result.taker.total):'Unavailable';
      }catch(err){if(token!==state.previewToken||session!==state.editSession)return;$('swPreviewProblem').textContent=err.message;$('swPreviewTime').textContent='Preview needs valid inputs / a fresh quote';}
    },400);
  }
  async function cancelEditor() {
    if(state.busy)return;
    if(state.dirty&&JSON.stringify(read())!==state.initialPayload&&!await ui.confirm({title:'Discard unsaved settings?',message:'Your saved strategy will keep its previous settings.',confirmText:'Discard changes'}))return;
    clearTimeout(state.previewTimer);state.previewToken++;$('swEditor').close();
  }
  async function save(event) {
    event.preventDefault(); if(state.busy)return;
    if(!form.reportValidity())return;
    state.busy=true;$('swSave').disabled=true;$('swSave').textContent='Saving…';$('swEditorError').hidden=true;
    try{
      const payload=read();const result=await api(state.editing?`/api/strategies/${state.editing.id}`:'/api/strategies',state.editing?'PUT':'POST',payload);
      state.selected=result.id;state.dirty=false;state.previewToken++;$('swEditor').close();await refresh();ui.toast('Strategy saved. Entries are paused.');
    }catch(err){$('swEditorError').textContent=err.message;$('swEditorError').hidden=false;$('swEditorError').scrollIntoView({block:'nearest'});}
    finally{state.busy=false;$('swSave').disabled=false;$('swSave').textContent='Save strategy';}
  }
  async function strategyAction(row,action) {
    if(!row)return;
    const live=account(row.account_id)?.bot_config?.dry_run===false;
    if(action==='start'&&live&&!await ui.confirm({title:`Start ${row.name} live?`,message:`This strategy can place real ${row.symbol} orders. It may add up to ${row.settings.max_open_entries} open entries. Review its rules and exposure before starting.`,confirmText:'Start live strategy',danger:true}))return;
    if(action==='reset_losses'&&!await ui.confirm({title:'Reset loss counter?',message:'This permits new entries after a loss limit. The strategy stays paused until you start it.',confirmText:'Reset losses'}))return;
    await api(`/api/strategies/${row.id}/action`,'POST',{action,revision:row.revision,confirm_live:live&&action==='start'});await refresh();
  }
  async function openColumns(){if(!portal.prefs){await portal.loadPreferences();state.columns=normalizeColumns(portal.prefs.strategy_grid?.columns);}state.columnDraft=clone(state.columns);$('swColumnSearch').value='';$('swCompact').checked=portal.prefs?.strategy_grid?.density==='compact';renderColumns();$('swColumns').showModal();$('swColumnSearch').focus();}
  function renderColumns(){const search=$('swColumnSearch').value.toLowerCase();$('swColumnList').innerHTML=state.columnDraft.map((c,i)=>({c,i})).filter(({c})=>`${c.label} ${state.catalog.find(x=>x.id===c.id)?.label||''}`.toLowerCase().includes(search)).map(({c,i})=>`<div class="sw-column-row" draggable="true" data-column="${esc(c.id)}"><span class="sw-column-grip" aria-hidden="true">⠿</span><input type="checkbox" data-column-visible="${esc(c.id)}" ${c.visible?'checked':''} ${c.id==='name'?'disabled':''} aria-label="Show ${esc(c.label)}"/><input class="sw-column-name" data-column-name="${esc(c.id)}" value="${esc(c.label)}" maxlength="40" aria-label="Display name for ${esc(c.label)}"/><div class="sw-column-buttons"><button type="button" data-column-move="${esc(c.id)}" data-delta="-1" ${i===0?'disabled':''} aria-label="Move ${esc(c.label)} up">↑</button><button type="button" data-column-move="${esc(c.id)}" data-delta="1" ${i===state.columnDraft.length-1?'disabled':''} aria-label="Move ${esc(c.label)} down">↓</button></div></div>`).join('');}
  async function saveColumns(){const button=$('swSaveColumns');button.disabled=true;try{if(state.columnDraft.some(c=>!c.label.trim()))throw new Error('Give every column a display name.');const section={columns:state.columnDraft.map(c=>({...c,label:c.label.trim()})),density:$('swCompact').checked?'compact':'comfortable'};const prefs=await api('/api/preferences','PATCH',{strategy_grid:section});portal.prefs=prefs;localStorage.setItem('niyam_prefs_saved',String(Date.now()));state.columns=normalizeColumns(prefs.strategy_grid.columns);$('swColumns').close();renderGrid();ui.toast('Top-grid columns saved.');}finally{button.disabled=false;}}
  async function loadIndicator(){
    $('swIndicatorAccounts').innerHTML=portal.accounts.map(a=>`<div class="sw-indicator-account"><div><strong>${esc(a.label)} ${badge(a.bot_config?.bot_enabled?'RUNNING':'IDLE')}</strong><p>${esc(a.bot_config?.symbol)} · ${a.bot_config?.leverage}× · losses ${a.runtime_state?.l_consecutive||0} / ${a.bot_config?.max_consecutive_losses}</p></div><div class="sw-heading-actions"><button class="btn btn-outline btn-sm" data-sw="indicator-toggle" data-id="${a.id}">${a.bot_config?.bot_enabled?'Stop':'Start'}</button><button class="btn btn-outline btn-sm" data-sw="indicator-once" data-id="${a.id}">Run 1×</button><button class="btn btn-outline btn-sm" data-sw="indicator-reset" data-id="${a.id}">Reset losses</button></div></div>`).join('');
    try{const data=await api('/api/bot/signals?limit=40');$('swSignals').innerHTML=data.signals.length?data.signals.map(s=>`<tr><td>${esc(s.account_label)}</td><td>${esc(s.symbol)}</td><td>${badge(s.decision)}</td><td>${esc(s.reason_text)}</td><td>${s.s_long}/5 · ${s.s_short}/5</td><td>${money(s.price)}</td><td>${esc(portal.fmtPct(s.spread_pct,3))}</td><td>${s.rsi_14==null?'—':num(s.rsi_14,1)}</td><td>${s.range_r==null?'—':num(s.range_r,2)}</td></tr>`).join(''):'<tr><td colspan="9" class="sw-empty">No indicator signals yet.</td></tr>';}catch(err){$('swSignals').innerHTML=`<tr><td colspan="9" class="sw-empty">${esc(err.message)}</td></tr>`;}
  }
  async function handleAction(button){
    const action=button.dataset.sw,id=Number(button.dataset.id),row=state.rows.find(r=>r.id===id);
    switch(action){
      case 'new':return openEditor(button.dataset.kind||'CMP');
      case 'edit':return openEditor(row.kind,row);
      case 'duplicate':return openEditor(row.kind,row,true);
      case 'mode':state.kind=button.dataset.kind;state.dirty=true;field('rules_acknowledged').checked=false;updateEditorMode();updateLocalPreview();return requestPreview();
      case 'cancel-editor':return cancelEditor();
      case 'columns':return openColumns();
      case 'cancel-columns':return $('swColumns').close();
      case 'save-columns':return saveColumns();
      case 'select-columns':case 'clear-columns':state.columnDraft.forEach(c=>c.visible=c.id==='name'||action==='select-columns');return renderColumns();
      case 'reset-columns':state.columnDraft=clone(state.catalog);$('swCompact').checked=false;return renderColumns();
      case 'refresh':await refresh();return loadIndicator();
      case 'start':case 'stop':case 'reset_losses':return strategyAction(row,action);
      case 'reconcile':await api(`/api/strategies/${id}/reconcile`,'POST',{execution_id:Number(button.dataset.execution)});await refresh();ui.toast('Execution reconciled. Review positions before restarting entries.');return;
      case 'edit-selected':{const selected=state.rows.find(r=>r.id===state.selected);if(selected)return openEditor(selected.kind,selected);return;}
      case 'close-detail':state.selected=null;renderGrid();renderDetail();return renderActivity();
      case 'archive':if(await ui.confirm({title:'Archive strategy?',message:'Its execution history will be retained. Running strategies and open positions cannot be archived.',confirmText:'Archive'})){await api(`/api/strategies/${id}?revision=${row.revision}`,'DELETE');state.selected=null;await refresh();}return;
      case 'pause-all':{await api('/api/strategies/pause-all','POST');await refresh();ui.toast('Entries paused. Submitted orders may complete; open positions remain monitored.');return;}
      case 'indicator-bulk':{const action=button.dataset.bulk;const live=portal.accounts.some(a=>a.bot_config&&!a.bot_config.dry_run);if(!await ui.confirm({title:`${button.textContent}?`,message:action==='START_ALL'&&live?'Live accounts can place real orders. This applies to every account.':'This applies to every account. Existing open positions keep their original Live / Dry-Run mode.',confirmText:button.textContent,danger:action==='START_ALL'&&live}))return;await api('/api/bot/bulk-action','POST',{action});await portal.loadAccounts();await refresh();return loadIndicator();}
      case 'indicator-toggle':case 'indicator-once':case 'indicator-reset':{const acct=account(id),enable=!acct.bot_config.bot_enabled;const live=!acct.bot_config.dry_run;if(live&&(action==='indicator-once'||action==='indicator-toggle'&&enable)&&!await ui.confirm({title:'Run the indicator bot live?',message:'This can place real orders using the account indicator strategy.',confirmText:'Confirm live trading',danger:true}))return;await api(`/api/bot/${id}/${action==='indicator-once'?'run-once':action==='indicator-reset'?'reset-circuit-breaker':enable?'start':'stop'}`,'POST');await portal.loadAccounts();return loadIndicator();}
    }
  }
  document.addEventListener('click',async event=>{
    const button=event.target.closest('[data-sw]');
    if(button){event.preventDefault();if(button.disabled)return;try{await handleAction(button);}catch(err){ui.toast(err.message,'error');}return;}
    const move=event.target.closest('[data-column-move]');if(move){const index=state.columnDraft.findIndex(c=>c.id===move.dataset.columnMove),next=index+Number(move.dataset.delta);if(next>=0&&next<state.columnDraft.length){const [item]=state.columnDraft.splice(index,1);state.columnDraft.splice(next,0,item);renderColumns();$('swColumnList').querySelector(`[data-column-move="${item.id}"][data-delta="${move.dataset.delta}"]`)?.focus();}return;}
    const tr=event.target.closest('#swGridBody tr[data-id]');if(tr){state.selected=Number(tr.dataset.id);renderGrid();renderDetail();renderActivity();}
  });
  form.addEventListener('submit',save);
  form.addEventListener('input',event=>{const name=event.target.name;state.dirty=true;if(['difference_pct','difference_amount','target_pct','target_amount'].includes(name))state.draft[name.startsWith('difference')?'difference_source':'target_source']=name.endsWith('_pct')?'percent':'amount';if(name!=='rules_acknowledged'&&name!=='name'&&name!=='notes')field('rules_acknowledged').checked=false;updateEditorMode();updateLocalPreview();requestPreview();});
  form.addEventListener('change',event=>{if(event.target.name==='symbol'){state.preview=null;state.previewToken++;updateEditorMode();updateLocalPreview();requestPreview();}});
  $('swEditor').addEventListener('cancel',event=>{event.preventDefault();cancelEditor();});
  $('swEditor').addEventListener('close',()=>{clearTimeout(state.previewTimer);state.previewToken++;});
  $('swSearch').addEventListener('input',renderGrid);$('swStateFilter').addEventListener('change',renderGrid);$('swOnlySelected').addEventListener('change',renderActivity);$('swColumnSearch').addEventListener('input',renderColumns);
  $('swColumnList').addEventListener('input',event=>{const el=event.target,c=state.columnDraft.find(c=>c.id===(el.dataset.columnName||el.dataset.columnVisible));if(c){if(el.dataset.columnName)c.label=el.value;else c.visible=el.checked;}});
  let dragging=null;
  $('swColumnList').addEventListener('dragstart',event=>{if(event.target.matches('input')){event.preventDefault();return;}dragging=event.target.closest('[data-column]')?.dataset.column;event.dataTransfer.setData('text/plain',dragging||'');});
  $('swColumnList').addEventListener('dragover',event=>{event.preventDefault();event.target.closest('[data-column]')?.classList.add('drag-over');});
  $('swColumnList').addEventListener('dragleave',event=>event.target.closest('[data-column]')?.classList.remove('drag-over'));
  $('swColumnList').addEventListener('drop',event=>{event.preventDefault();const target=event.target.closest('[data-column]')?.dataset.column;if(dragging&&target&&dragging!==target){const from=state.columnDraft.findIndex(c=>c.id===dragging),[item]=state.columnDraft.splice(from,1),to=state.columnDraft.findIndex(c=>c.id===target);state.columnDraft.splice(to,0,item);}dragging=null;renderColumns();});
  document.addEventListener('keydown',event=>{if(event.key==='Enter'&&event.target.matches('#swGridBody tr[data-id]'))event.target.click();if(document.querySelector('dialog[open]')||event.ctrlKey||event.metaKey||event.altKey||event.target.closest('input,textarea,select,[contenteditable=true]'))return;if(event.key==='/'){event.preventDefault();$('swSearch').focus();}if(event.key.toLowerCase()==='n'){event.preventDefault();openEditor().catch(e=>ui.toast(e.message,'error'));}});
  renderModes();
  let initialized=false;
  async function init(){if(initialized)return;initialized=true;await refresh();loadIndicator();}
  window.addEventListener('niyam:ready',()=>{init();if(state.loaded){state.columns=normalizeColumns(portal.prefs?.strategy_grid?.columns);renderGrid();}});
  window.addEventListener('niyam:botTick',()=>refresh());
  window.addEventListener('niyam:marketTick',event=>{state.quotes={...state.quotes,...event.detail};renderMetrics();if($('swEditor').open)updateLocalPreview();});
  window.addEventListener('niyam:accountChanged',()=>loadIndicator());
  document.addEventListener('DOMContentLoaded',()=>{setTimeout(()=>{if(!initialized)init();},1800);});
  setInterval(()=>{if(!document.hidden){refresh();if($('swEditor').open)requestPreview();}},5000);
  setInterval(updateCountdowns,1000);
})();
