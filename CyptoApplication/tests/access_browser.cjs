/* Exercises real local authentication/demo routes against the offline fixture. */
const { chromium }=require(process.env.PLAYWRIGHT_MODULE || 'playwright');
const assert=require('node:assert/strict');
const path=require('node:path');
const fs=require('node:fs');
(async()=>{
  const browser=await chromium.launch({headless:true});
  const page=await browser.newPage({viewport:{width:1440,height:1000}});
  const errors=[];page.on('pageerror',e=>errors.push(e.message));
  const base='http://127.0.0.1:8769';
  await page.route('**/*',route=>{
    const u=new URL(route.request().url());
    if(u.origin!==base)return route.abort();
    if(u.pathname==='/api/system/outbound-ip')return route.fulfill({contentType:'application/json',body:JSON.stringify({ip:'203.0.113.10'})});
    return route.continue();
  });
  const dir=path.join(__dirname,'../docs/screenshots/dual-access');fs.mkdirSync(dir,{recursive:true});
  try{
    await page.goto(`${base}/login`);
    await page.screenshot({path:path.join(dir,'login-desktop.png'),fullPage:true});
    await page.locator('#enterDemo').click();
    await page.waitForURL('**/strategy');
    await page.waitForFunction(()=>document.querySelector('#swTotal').textContent.includes('saved'));
    assert.equal(await page.locator('.demo-strip').count(),1);
    assert.ok((await page.locator('#navModePill').textContent()).includes('DEMO'));
    assert.equal(await page.locator('button[title="Lock Portal PIN"]').count(),0);
    await page.screenshot({path:path.join(dir,'demo-workspace.png'),fullPage:true});
    await page.locator('.sw-mode[data-kind="CMP"]').click();
    await page.waitForFunction(()=>document.getElementById('swPreviewPrice').textContent!=='—');
    assert.ok((await page.locator('#swPreviewMode').textContent()).includes('DEMO'));
    await page.locator('[name="name"]').fill('Demo browser strategy');
    await page.locator('#swSave').click();
    await page.waitForFunction(()=>!document.getElementById('swEditor').open);
    await page.waitForSelector('#swGridBody tr[data-id]');
    assert.ok((await page.locator('#swGridBody').textContent()).includes('Demo browser strategy'));
    const forged=await page.evaluate(async()=>{
      const acct=(await (await fetch('/api/accounts')).json()).accounts[0];
      return (await fetch(`/api/bot/${acct.id}/config`,{method:'PUT',headers:{'Content-Type':'application/json'},body:JSON.stringify({symbol:'BTCINR',dry_run:false,confirm_live:true})})).status;
    });
    assert.equal(forged,403);
    await page.locator('[data-reset-demo]').first().click();
    await page.getByRole('button',{name:'Reset demo',exact:true}).last().click();
    await page.waitForFunction(()=>document.querySelector('#swTotal').textContent.includes('0 saved'));
    await page.setViewportSize({width:390,height:844});
    await page.screenshot({path:path.join(dir,'demo-mobile.png'),fullPage:true});
    await page.locator('.demo-strip button').filter({hasText:'Exit & connect Niyam'}).click();
    await page.waitForURL('**/login?step=login');
    await page.screenshot({path:path.join(dir,'login-mobile.png'),fullPage:true});
    await page.setViewportSize({width:1440,height:1000});
    await page.locator('#connectNiyam').click();
    assert.ok((await page.locator('#niyamConnectionNote').textContent()).includes('not Niyam'));
    await page.locator('#loginIdentifier').fill('preview@example.invalid');
    await page.locator('#loginPassword').fill('PreviewOnly!2026');
    await page.locator('#loginForm button[type=submit]').click();
    await page.waitForSelector('#stepPin:visible');
    for(let i=0;i<4;i++)await page.locator(`#pinDigit${i}`).fill('2468'[i]);
    await page.waitForURL('**/accounts?connect=niyam');
    await page.waitForSelector('#addAccountModal:visible');
    await page.locator('#addAccountModal button').filter({hasText:'Close'}).click();
    assert.ok((await page.locator('.connection-banner').textContent()).includes('API key'));
    await page.screenshot({path:path.join(dir,'niyam-connection.png'),fullPage:true});
    assert.deepEqual(errors,[]);
    console.log('Real-route browser checks passed: dual choices, isolated Demo, no PIN in Demo, forged-live rejection, saved strategies, reset, portal PIN and API-key connection.');
  }finally{await browser.close();}
})().catch(e=>{console.error(e);process.exitCode=1;});
