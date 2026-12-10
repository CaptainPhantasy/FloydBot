/* Load dependencies in order and recover interrupted downloads visibly. */
(()=>{
  const files=["/vendor/markdown-it-14.1.0.min.js", "/vendor/highlight-11.11.1.min.js", "/vendor/katex-0.16.22/katex.min.js", "/markdown.js", "/app.js", "/core.js", "/local-tools.js", "/mind.js", "/spending.js", "/readability.js", "/preview.js", "/apps.js", "/connections.js", "/skills.js", "/interface.js", "/chat-features.js", "/sharing.js", "/vendor/qrcode.js", "/onboarding.js"];
  const panel=document.createElement('div');panel.className='startup-status';panel.setAttribute('role','status');
  panel.innerHTML='<strong>Opening FloydBot…</strong><span>Connecting to your workspace.</span>';
  document.body.append(panel);
  let stopped=false;
  const load=src=>new Promise((resolve,reject)=>{const script=document.createElement('script');script.src=src;script.onload=resolve;script.onerror=()=>{script.remove();reject(Error('download'));};document.head.append(script);});
  const start=async()=>{
    for(const src of files){
      let loaded=false;
      for(let attempt=0;attempt<3;attempt++){
        try{await load(src+(attempt?'?retry='+Date.now():''));loaded=true;break;}
        catch{panel.querySelector('span').textContent='The connection was interrupted. Reconnecting…';await new Promise(r=>setTimeout(r,500*(attempt+1)));}
      }
      if(!loaded){stopped=true;panel.setAttribute('role','alert');panel.innerHTML='<strong>FloydBot could not finish opening.</strong><span>Check that your Mac and FloydBot are running, then try again.</span><button type="button">Try again</button>';panel.querySelector('button').onclick=()=>location.reload();return;}
    }
    if(!stopped){try{await FloydOnboarding.gate();await startPreview();panel.remove();}catch(e){panel.setAttribute('role','alert');panel.replaceChildren();const title=document.createElement('strong'),detail=document.createElement('span'),retry=document.createElement('button');title.textContent='FloydBot could not open your workspace.';detail.textContent=e.message;retry.type='button';retry.textContent='Try again';retry.onclick=()=>location.reload();panel.append(title,detail,retry);}}
  };
  start();
})();
