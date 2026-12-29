/* Distinct Demo / owned API connection paths. No exchange password is collected. */
(() => {
  const $ = id => document.getElementById(id);
  if ($('authChoices')) {
    if($('demoStartingFunds')) $('demoStartingFunds').textContent='₹'+Number($('demoStartingFunds').dataset.value).toLocaleString('en-IN');
    const showAccess = mode => {
      window.authChoice=mode;
      $('authChoices').style.display=mode==='choices'?'block':'none';
      $('portalAccess').style.display=mode==='portal'?'block':'none';
      $('niyamAccess').style.display=mode==='niyam'?'block':'none';
      $('portalAuthTabs').hidden=mode!=='portal';
      $('tabRegisterBtn').hidden=mode!=='portal';
      $('registerForm').hidden=mode!=='portal';
      switchAuthTab('login');
      $('niyamConnectError').hidden=true;
      const url = new URL(location.href);
      if (mode==='niyam') {
        url.searchParams.set('access','niyam');
        url.searchParams.delete('step');
        if(url.searchParams.get('next')==='/accounts?connect=niyam')url.searchParams.delete('next');
      } else {
        url.searchParams.delete('access');
      }
      history.replaceState(null,'',url);
      if(mode==='niyam')$('niyamApiKey').focus();
      else if(mode==='portal'&&$('stepPin').style.display!=='block')$('loginIdentifier').focus();
    };
    const initialUrl=new URL(location.href);
    if(initialUrl.searchParams.get('access')==='niyam'||initialUrl.searchParams.get('next')==='/accounts?connect=niyam')showAccess('niyam');
    $('connectNiyam').addEventListener('click', () => showAccess('niyam'));
    $('operatorSignIn').addEventListener('click', () => showAccess('portal'));
    const back=async()=>{
      await fetch('/api/auth/logout', { method:'POST' }).catch(() => {});
      document.querySelectorAll('input[type=password]').forEach(el => el.value='');
      $('stepPin').style.display='none'; $('stepLogin').style.display='block';
      showAccess('choices');
      $('connectNiyam').focus();
    };
    $('backToChoices').addEventListener('click',back);
    $('backFromNiyam').addEventListener('click',back);
    $('showNiyamServerIp').addEventListener('click',async()=>{
      const btn=$('showNiyamServerIp');btn.disabled=true;
      try{const res=await fetch('/api/auth/niyam/server-ip');const data=await res.json();
        if(!res.ok)throw new Error(data.detail||'Could not look up the server IP.');
        $('niyamServerIp').textContent=`Add this IP in Niyam API settings: ${data.ip}`;
      }catch(err){$('niyamServerIp').textContent=err.message;}
      finally{btn.disabled=false;}
    });
    $('niyamConnectForm').addEventListener('submit',async e=>{
      e.preventDefault();
      const btn=$('niyamConnectSubmit');
      if(btn.disabled)return;
      btn.disabled=true;btn.textContent='Verifying with Niyam…';$('niyamConnectError').hidden=true;
      try{
        const res=await fetch('/api/auth/niyam/connect',{method:'POST',headers:{'Content-Type':'application/json'},
          body:JSON.stringify({api_key:$('niyamApiKey').value.trim(),api_secret:$('niyamApiSecret').value.trim()})});
        const data=await res.json();
        if(!res.ok)throw new Error(typeof data.detail==='string'?data.detail:'Connection could not be verified. Check the API credentials and retry.');
        localStorage.setItem('niyam_active_account_id',String(data.account_id));
        localStorage.setItem('niyam_session_changed',String(Date.now()));
        location.assign(nextPage() || data.redirect);
      }catch(err){$('niyamConnectError').textContent=err.message;$('niyamConnectError').hidden=false;}
      finally{$('niyamApiSecret').value='';btn.disabled=false;btn.textContent='Verify & connect';}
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
