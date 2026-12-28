/* Run against the offline fixture server. Uses an installed Playwright via PLAYWRIGHT_MODULE. */
const { chromium } = require(process.env.PLAYWRIGHT_MODULE || 'playwright');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');

(async () => {
  const origin = 'http://127.0.0.1:8768';
  const fixture = await (await fetch(`${origin}/fixture`)).json();
  const browser = await chromium.launch({ headless: true });
  const page = await browser.newPage({ viewport: { width: 1440, height: 1000 }, deviceScaleFactor: 1 });
  const errors = [];
  page.on('pageerror', error => errors.push(error.message));
  let prefs = fixture.prefs;
  let saves = 0, orderCalls = 0;
  await page.route('**/*', async route => {
    const request = route.request(), url = new URL(request.url());
    if (url.origin !== origin) return route.abort();
    if (!url.pathname.startsWith('/api/')) return route.continue();
    let response = {};
    if (url.pathname === '/api/accounts') response = { accounts: fixture.accounts };
    else if (url.pathname === '/api/preferences') {
      if (request.method() === 'PATCH') prefs = { ...prefs, ...request.postDataJSON() };
      response = prefs;
    } else if (url.pathname === '/api/market/contracts') response = { contracts: fixture.contracts };
    else if (url.pathname.startsWith('/api/market/watchlist')) response = { tickers: fixture.quotes, usd_inr: 90 };
    else if (url.pathname === '/api/bot/signals') response = { signals: [] };
    else if (url.pathname === '/api/positions/open') response = { positions: [] };
    else if (url.pathname === '/api/strategies/preview') {
      const p = request.postDataJSON(), s = p.settings, price = 100000;
      const q = Number(s.quantity), n = price * q;
      response = { price: String(price), reference_price: String(p.kind === 'FIXED' ? s.fixed_price : price), as_of_ms: Date.now(),
        maker: { total: String(n * .0002 * 2 * (1 + s.surcharge_pct / 100)) },
        taker: { total: String(n * .0005 * 2 * (1 + s.surcharge_pct / 100)) } };
    } else if (url.pathname === '/api/strategies' && request.method() === 'POST') {
      const data = request.postDataJSON(); saves++;
      response = { ...fixture.strategies[1], ...data, id: 3, enabled: false, last_status: 'DRAFT', positions: [] };
      fixture.strategies.push(response);
    } else if (url.pathname === '/api/strategies') response = { ...fixture, server_time_ms: Date.now() };
    else if (url.pathname.includes('manual-order') || url.pathname.includes('run-once')) orderCalls++;
    return route.fulfill({ contentType: 'application/json', body: JSON.stringify(response) });
  });
  try {
    await page.goto(`${origin}/strategy`);
    await page.waitForSelector('#swGridBody tr[data-id]');
    assert.equal(await page.locator('.sw-mode').count(), 6);
    const dir = path.join(__dirname, '../docs/screenshots/strategy-upgrade');
    fs.mkdirSync(dir, { recursive: true });
    await page.screenshot({ path: path.join(dir, 'workspace-desktop.png'), fullPage: true });
    await page.locator('.sw-mode[data-kind="CMP"]').click();
    await page.waitForFunction(() => document.getElementById('swPreviewPrice').textContent !== '—');
    const pct = page.locator('[name="difference_pct"]'), amount = page.locator('[name="difference_amount"]');
    await pct.fill('0.5');
    assert.equal(Number(await amount.inputValue()), 500);
    await amount.fill('750');
    assert.equal(Number(await pct.inputValue()), .75);
    await page.locator('[name="name"]').fill('My test strategy');
    await page.locator('[name="rules_acknowledged"]').check();
    await page.waitForTimeout(700);
    await page.locator('.sw-editor-layout').evaluate(el => el.scrollTop = 0);
    await page.screenshot({ path: path.join(dir, 'strategy-editor-desktop.png'), fullPage: true });
    // Focus must stay inside a native modal while tabbing.
    for (let i = 0; i < 12; i++) await page.keyboard.press('Tab');
    assert.equal(await page.evaluate(() => document.getElementById('swEditor').contains(document.activeElement)), true);
    await page.locator('#swSave').click();
    await page.waitForFunction(() => !document.getElementById('swEditor').open);
    assert.equal(saves, 1); assert.equal(orderCalls, 0);
    await page.locator('[data-sw="columns"]').click();
    await page.locator('#swColumnSearch').fill('SSQ');
    assert.ok(await page.locator('.sw-column-row').count() >= 3);
    await page.locator('[data-column-visible="ssq_pct"]').check();
    await page.locator('[data-column-name="ssq_pct"]').fill('Entry gap %');
    await page.locator('#swSaveColumns').click();
    await page.waitForFunction(() => !document.getElementById('swColumns').open);
    assert.ok((await page.locator('#swGridHead').textContent()).includes('Entry gap %'));
    await page.reload();
    await page.waitForSelector('#swGridBody tr[data-id]');
    assert.ok((await page.locator('#swGridHead').textContent()).includes('Entry gap %'));
    await page.locator('[data-sw="columns"]').click();
    await page.screenshot({ path: path.join(dir, 'column-manager.png'), fullPage: true });
    await page.keyboard.press('Escape');
    // Every strategy type opens a dialog, including the combined range mode.
    for (const kind of ['ATP','FIXED','HIGH_LOW','REVERSE','CLOSE']) {
      await page.locator(`.sw-mode[data-kind="${kind}"]`).click();
      assert.equal(await page.locator('#swEditor').evaluate(el => el.open), true);
      assert.ok((await page.locator('#swEditorTitle').textContent()).includes(kind === 'HIGH_LOW' ? 'HIGH / LOW' : kind));
      await page.keyboard.press('Escape');
    }
    await page.setViewportSize({ width: 390, height: 844 });
    await page.locator('h1').click();
    const controls = await page.locator('#swGridBody .sw-actions-cell').evaluateAll(els => els.map(el => ({ left: el.getBoundingClientRect().left, right: el.getBoundingClientRect().right })));
    assert.ok(controls.every(box => box.left >= 0 && box.right <= 390), JSON.stringify(controls));
    await page.screenshot({ path: path.join(dir, 'workspace-mobile.png'), fullPage: true });
    await page.locator('.sw-mode[data-kind="CMP"]').click();
    assert.ok(await page.locator('#swEditor').evaluate(el => el.getBoundingClientRect().width <= window.innerWidth));
    const save = page.locator('#swSave');
    const saveBox = await save.boundingBox();
    assert.ok(saveBox.y + saveBox.height <= 844);
    await page.screenshot({ path: path.join(dir, 'strategy-editor-mobile.png'), fullPage: true });
    assert.deepEqual(errors, []);
    console.log('Browser checks passed: six modes, linked inputs, save without orders, keyboard focus, saved columns, desktop and mobile layouts.');
  } finally { await browser.close(); }
})().catch(error => { console.error(error); process.exitCode = 1; });
