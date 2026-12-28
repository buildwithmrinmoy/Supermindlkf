/* Distinct Demo / owned API connection paths. No exchange password is collected. */
(() => {
  const $ = id => document.getElementById(id);
  if ($('authChoices')) {
    if($('demoStartingFunds')) $('demoStartingFunds').textContent='₹'+Number($('demoStartingFunds').dataset.value).toLocaleString('en-IN');
    const connectionReturn='/accounts?connect=niyam';
    const applyPortalMode=niyam=>{
      window.authChoice=niyam?'niyam':'portal';
      $('niyamConnectionNote').hidden=!niyam;
      $('portalAuthTabs').hidden=niyam;
      $('tabRegisterBtn').hidden=niyam;
      $('registerForm').hidden=niyam;
      switchAuthTab('login');
    };
    const showPortal = niyam => {
      applyPortalMode(niyam);
      $('authChoices').style.display = 'none';
      $('portalAccess').style.display = 'block';
      const url = new URL(location.href);
      if (niyam) {
        url.searchParams.set('access','niyam');
        url.searchParams.set('next',connectionReturn);
      } else {
        url.searchParams.delete('access');
        if(url.searchParams.get('next')===connectionReturn)url.searchParams.delete('next');
      }
      history.replaceState(null,'',url);
      $('loginIdentifier').focus();
    };
    const initialUrl=new URL(location.href);
    if(initialUrl.searchParams.get('access')==='niyam'||initialUrl.searchParams.get('next')===connectionReturn){
      if($('stepPin').style.display==='block')applyPortalMode(true);
      else showPortal(true);
    }
    $('connectNiyam').addEventListener('click', () => showPortal(true));
    $('operatorSignIn').addEventListener('click', () => showPortal(false));
    $('backToChoices').addEventListener('click', async () => {
      await fetch('/api/auth/logout', { method:'POST' }).catch(() => {});
      document.querySelectorAll('input[type=password]').forEach(el => el.value='');
      $('portalAccess').style.display='none'; $('authChoices').style.display='block';
      $('stepPin').style.display='none'; $('stepLogin').style.display='block';
      const url=new URL(location.href);url.searchParams.delete('access');
      if(url.searchParams.get('next')===connectionReturn)url.searchParams.delete('next');
      history.replaceState(null,'',url);
      $('connectNiyam').focus();
    });
    $('enterDemo').addEventListener('click', async () => {
      const btn=$('enterDemo'); btn.disabled=true; $('accessError').hidden=true;
      try {
        const res=await fetch('/api/auth/demo', {method:'POST', headers:{'Content-Type':'application/json'}});
        const data=await res.json(); if(!res.ok) throw new Error(data.detail || 'Demo could not start.');
        localStorage.removeItem('niyam_active_account_id');
        localStorage.setItem('niyam_session_changed', String(Date.now()));
        location.assign(data.redirect);
      } catch(err) { $('accessError').textContent=err.message; $('accessError').hidden=false; }
      finally { btn.disabled=false; }
    });
  }
  window.addEventListener('storage', e => { if(e.key==='niyam_session_changed') location.reload(); });
  const isDemo=document.body.dataset.sessionMode==='demo';
  if(isDemo){
    const expiry=Number(document.body.dataset.demoExpires || 0);
    const update=()=>{const left=Math.max(0,Math.ceil((expiry-Date.now())/60000));document.querySelectorAll('[data-demo-expiry]').forEach(el=>el.textContent=`${left} min remaining`);if(expiry&&left===0)location.assign('/login');};
    update();setInterval(update,30000);
    window.addEventListener('niyam:ready',()=>{const toggle=$('cfgDryRun');if(toggle){toggle.checked=true;toggle.disabled=true;toggle.title='Demo always uses simulated execution.';}const mode=$('navModePill');if(mode)mode.textContent='DEMO · VIRTUAL FUNDS';});
  }
  document.addEventListener('click',async e=>{
    const reset=e.target.closest('[data-reset-demo]');if(!reset)return;
    if(!await NiyamUI.confirm({title:'Reset your demo?',message:'This removes only your simulated trades, strategies and preferences, and restores the starting virtual balance.',confirmText:'Reset demo'}))return;
    reset.disabled=true;
    try{await NiyamPortal.apiFetch('/api/auth/demo/reset',{method:'POST'});location.reload();}
    catch(err){NiyamUI.toast(err.message,'error');reset.disabled=false;}
  });
})();
