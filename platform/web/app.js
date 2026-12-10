const $ = (s) => document.querySelector(s);
const esc = (s = '') => String(s).replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
let state, currentChat = null, currentView = 'chat', attachments = [], archived = false, activeRun = null, polling = false;
// Every tab of a browser shares one session cookie, so a switch in another tab moves this page's requests to another profile.
// The page therefore says which profile it loaded ("user/profile") with each /api request, and the server refuses the rest.
let boundProfile = '', reloadingForProfile = false;
const bindProfile = session => { boundProfile = session ? session.user_id + '/' + session.profile_id : ''; };
const profileHeaders = (headers = {}) => boundProfile ? {...headers, 'X-FloydBot-Profile': boundProfile} : headers;
function profileChanged() {   // reload onto the current profile; the page that comes up says why
  if (reloadingForProfile) return;
  reloadingForProfile = true;
  try { sessionStorage.setItem('floydbot-profile-moved', '1'); } catch {}
  location.reload();
}
function profileRefused(status, result) { return status === 409 && result?.error === 'profile_changed' && (profileChanged(), true); }
async function api(path, data) {
  const response = await fetch('/api/' + path, data === undefined ? {headers:profileHeaders()} : {method:'POST',headers:profileHeaders({'Content-Type':'application/json'}),body:JSON.stringify(data)});
  const result = await response.json();
  // Another tab signed out, or the session ended: start over at the sign-in picker rather than showing a bare error.
  if (response.status === 401 && result.error === 'signed_out') { location.reload(); throw new Error('Your session ended. Signing in again…'); }
  if (profileRefused(response.status, result)) throw new Error('FloydBot is on another profile now. Reloading…');
  if (!response.ok) throw new Error(result.error || 'Request failed');
  return result;
}
function toast(text) { $('#toast').textContent = text; $('#toast').hidden = false; clearTimeout(toast.timer); toast.timer=setTimeout(()=>$('#toast').hidden=true,6500); }
function safe(fn) { return async (...args) => {try {await fn(...args);} catch(e) {toast(e.message);}}; }
async function refresh() {
  const selectedBot=$('#bot-select').value||'floyd';
  state = await api('state');
  document.body.classList.toggle('light',state.settings.theme==='light');
  $('#workspace-name').textContent = state.settings.workspace;
  $('#bot-select').innerHTML=state.bots.map(b=>`<option value="${esc(b.id)}">${esc(b.name)}</option>`).join('');
  const selected=state.bots.some(b=>b.id===selectedBot)?selectedBot:'floyd';
  $('#bot-select').value=state.chats.find(c=>c.id===currentChat)?.bot_id||selected;
  $('#mode-label').textContent=state.settings.coding?.label || 'Choose your coding tool';
  renderChatList();updateConnectionLabel();
}
function modelNames(p) {return [...new Set([p?.model,...(p?.models||[])].filter(Boolean))];}
function chosenModel(botId,chat=null) {
  const bot=state.bots.find(b=>b.id===botId)||{};
  const providerId=chat?.provider_id||bot.provider_id||state.settings.provider_id;
  const p=state.providers.find(x=>x.id===providerId);
  const model=chat?.provider_id?(chat.model||p?.model):bot.provider_id?bot.model:(state.settings.model||p?.model);
  return {provider:p,model,default:!chat?.provider_id&&!bot.provider_id};
}
function updateConnectionLabel() {
  const chat=currentView==='chat'?state.chats.find(c=>c.id===currentChat):null;
  const choice=chosenModel(currentView==='chat'?$('#bot-select').value:null,chat);
  const label=choice.provider&&choice.model?choice.provider.name+' · '+choice.model:'Choose a provider and model';
  $('#provider-label').textContent=label;$('#connection-pill').title=label;
}
function renderChatList() {
  const q=$('#search').value.toLowerCase();
  $('#chat-list').innerHTML=state.chats.filter(c=>!!c.archived===archived && c.title.toLowerCase().includes(q)).sort((a,b)=>b.updated-a.updated).map(c=>`<button data-chat="${esc(c.id)}" class="${c.id===currentChat?'active':''}">${esc(c.title)}</button>`).join('') || '<div class="subtle chat-list-empty">No conversations yet</div>';
  $('#chat-list').querySelectorAll('button').forEach(b=>b.onclick=safe(()=>openChat(b.dataset.chat)));
  $('#archive-toggle').textContent=archived?'Recent':'Archive';
}
function view(name) {
  currentView=name;
  document.querySelectorAll('.view').forEach(v=>v.hidden=v.id!==name+'-view');
  document.querySelectorAll('nav button').forEach(b=>b.classList.toggle('selected',b.dataset.view===name));
  $('#page-title').textContent={chat:'Conversations',files:'Files & drives',bots:'My bots',schedules:'Scheduled tasks',activity:'Activity',settings:'Settings & connections',models:'Models & providers',logins:'Browser logins'}[name];
  document.body.classList.remove('menu-open');
  if(name==='settings')renderSettings();
  if(name==='apps'){renderConnectedApps();$('#page-title').textContent='Connected apps';}
  if(name==='models')renderModelLibrary();
  if(name==='logins')renderLogins();
  updateConnectionLabel();
  if(name==='bots')renderBots();
  if(name==='schedules')renderSchedules();
  if(name==='activity')renderActivity();
  if(name==='files')safe(()=>renderFiles())();
}
let filePath='', fileFolder='';
function trashFile(path,directory,currentFolder){
  dialog(`<h2>Move ${esc(path.split('/').pop()||path)} to the Trash?</h2><p>${directory?'This folder and everything inside it':'This item'} moves to your Mac’s Trash, where you can restore it. Nothing is permanently erased.</p>`,async()=>{
    await api('file-delete',{path,confirm:true});
    await renderFiles(currentFolder);
    toast('Moved to Trash.');
  });
  $('#editor-form [type=submit]').textContent='Move to Trash';
  $('#editor-form [type=submit]').classList.add('danger-fill');
}

async function renderFiles(path=fileFolder||state.settings.workspace) {
  const d=await api('files?path='+encodeURIComponent(path));fileFolder=d.path;
  const systemDrive=/^(\.|Recovery$|Preboot$|VM$|Update$|com\.apple\.)/i;
  const driveButtons=d.drives.filter(v=>!systemDrive.test(v.name)).map(v=>`<button data-folder="${esc(v.path)}">▤ ${esc(v.name)}</button>`).join('');
  $('#files-view').innerHTML=`<div class="page-intro"><div><h1>Files & drives</h1><p>Open, edit, upload, and download files from this device.</p></div></div><div class="drive-shortcuts"><button data-folder="${esc(state.settings.workspace)}">Workspace</button><button data-folder="/Volumes">All drives</button>${driveButtons}</div><form id="path-form" class="path-form"><button type="button" id="folder-up" aria-label="Parent folder">↑</button><input aria-label="Folder path" name="path" value="${esc(d.path)}"><button class="primary">Open</button></form><div class="row"><button id="new-file">＋ New file</button><button id="new-folder">＋ Folder</button><button id="upload-file">Upload from this device</button><input id="drive-upload" type="file" multiple hidden><button id="use-folder">Use as workspace</button></div><div class="file-list" data-path="${esc(d.path)}">${d.entries.map(e=>`<div class="file-row"><button data-file="${esc(e.path)}" data-directory="${e.directory}"><span>${e.directory?'▤':'◇'}</span> ${esc(e.name)}</button><small>${e.directory?'Folder':e.bytes===null?'Unavailable':e.bytes.toLocaleString()+' B'}</small>${e.directory?'':`<a href="/api/file-download?path=${encodeURIComponent(e.path)}" download title="Download ${esc(e.name)}">↓</a>`}<button data-delete-file="${esc(e.path)}" data-directory="${e.directory}" class="danger" title="Move to Trash">Delete</button></div>`).join('')||'<div class="empty">This folder is empty.</div>'}</div><div id="file-editor"></div>`;
  document.querySelectorAll('[data-folder]').forEach(b=>b.onclick=safe(()=>renderFiles(b.dataset.folder)));
  $('#folder-up').onclick=safe(()=>renderFiles(d.parent));
  $('#path-form').onsubmit=safe(e=>{e.preventDefault();return renderFiles(new FormData(e.target).get('path'));});
  $('#use-folder').onclick=safe(async()=>{await api('settings',{workspace:d.path});await refresh();toast('Default workspace: '+d.path);});
  document.querySelectorAll('[data-delete-file]').forEach(b=>b.onclick=()=>trashFile(b.dataset.deleteFile,b.dataset.directory==='true',d.path));
  document.querySelectorAll('[data-file]').forEach(b=>b.onclick=safe(async()=>{
    if(b.dataset.directory==='true')return renderFiles(b.dataset.file);
    const f=await api('file?path='+encodeURIComponent(b.dataset.file));openFileEditor(f.path,f.content);
  }));
  $('#new-file').onclick=()=>openFileEditor(d.path+'/untitled.txt','');
  $('#new-folder').onclick=()=>dialog(`<h2>Create a folder</h2>${field('Folder path','path',d.path+'/new-folder')}`,async data=>{await api('folder',data);fileFolder=data.path;});
  $('#upload-file').onclick=()=>$('#drive-upload').click();
  $('#drive-upload').onchange=safe(async e=>{for(const f of e.target.files){const bytes=new Uint8Array(await f.arrayBuffer());let binary='';for(let i=0;i<bytes.length;i+=16384)binary+=String.fromCharCode(...bytes.subarray(i,i+16384));await api('file-upload',{path:d.path+'/'+f.name,base64:btoa(binary)});}await renderFiles(d.path);toast('Upload complete.');});
}
let fileDraftWriters=new Map();
const fileDraftKey=path=>'floydbot-file-draft:'+path;
function readFileDraft(path){try{return localStorage.getItem(fileDraftKey(path));}catch{return null;}}
function writeFileDraft(path,content,writer){try{localStorage.setItem(fileDraftKey(path),content);}catch{}if(writer)fileDraftWriters.set(path,writer);}
function clearFileDraft(path){try{localStorage.removeItem(fileDraftKey(path));}catch{}fileDraftWriters.delete(path);}
let fileDraftTimer=null,fileDraftFlush=null,fileDraftOwner=null,fileEditorOwner=null,filePathGeneration=new Map();
function flushFileDraft(){clearTimeout(fileDraftTimer);fileDraftTimer=null;const flush=fileDraftFlush;fileDraftFlush=null;fileDraftOwner=null;if(flush)flush();}
window.addEventListener('beforeunload',flushFileDraft);
function openFileEditor(path,content) {
  flushFileDraft();
  const owner={};fileEditorOwner=owner;
  filePathGeneration.set(path,(filePathGeneration.get(path)||0)+1);
  filePath=path;
  let draftPath=path;
  const saved=readFileDraft(draftPath),restored=saved!==null&&saved!==content;
  if(saved!==null)fileDraftWriters.set(draftPath,owner);
  let baseline=content;
  $('#file-editor').innerHTML=`<div class="card"><div class="row end"><h2>File editor</h2><button id="close-file">Close editor</button></div><form id="save-file">${field('File path','path',path)}<label class="field">File content<textarea name="content" id="file-content" spellcheck="false">${esc(restored?saved:content)}</textarea></label><div class="row"><button type="submit" class="primary">Save file</button><button type="button" id="discard-file-draft" ${restored?'':'hidden'}>Discard draft</button><a id="download-edited" href="/api/file-download?path=${encodeURIComponent(path)}" download>Download to this device ↓</a></div><p id="file-save-status" role="status">${restored?'Unsaved draft restored on this device. Saving replaces the file on your Mac.':'Saving an existing file keeps a timestamped copy of its previous contents.'}</p></form></div>`;
  $('#file-editor').scrollIntoView({behavior:'smooth',block:'start'});
  const area=$('#file-content'),status=$('#file-save-status'),discard=$('#discard-file-draft'),download=$('#download-edited');
  const saveDraft=()=>{if(area.value===baseline)clearFileDraft(draftPath);else writeFileDraft(draftPath,area.value,owner);};
  fileDraftFlush=saveDraft;fileDraftOwner=owner;
  area.oninput=()=>{fileDraftFlush=saveDraft;fileDraftOwner=owner;clearTimeout(fileDraftTimer);fileDraftTimer=setTimeout(saveDraft,250);};
  discard.onclick=()=>{if(fileEditorOwner!==owner)return;if(fileDraftOwner===owner){clearTimeout(fileDraftTimer);fileDraftFlush=null;fileDraftOwner=null;}clearFileDraft(draftPath);area.value=baseline;discard.hidden=true;status.textContent='Draft discarded. The file on your Mac is unchanged.';};
  $('#close-file').onclick=()=>{if(fileEditorOwner!==owner)return;if(fileDraftOwner===owner)flushFileDraft();else{const value=area.value;if(value!==baseline)writeFileDraft(draftPath,value,owner);else clearFileDraft(draftPath);}if(area.value!==baseline)toast('Draft kept on this device.');fileEditorOwner=null;$('#file-editor').innerHTML='';};
  $('#save-file').onsubmit=safe(async e=>{
    e.preventDefault();clearTimeout(fileDraftTimer);
    const d=Object.fromEntries(new FormData(e.target)),submitted=String(d.content);
    const generations=new Map(filePathGeneration);
    const r=await api('file-save',d);
    const stillActive=fileEditorOwner===owner,originalPath=draftPath;
    const canMutate=path=>filePathGeneration.get(path)===generations.get(path);
    const replaceDraft=(path,value)=>{if(!canMutate(path))return;const writer=fileDraftWriters.get(path);if(writer!==undefined&&writer!==owner)return;if(value===null)clearFileDraft(path);else writeFileDraft(path,value,owner);};
    if(originalPath!==r.written&&canMutate(originalPath))replaceDraft(originalPath,null);
    draftPath=r.written;baseline=submitted;
    if(stillActive)filePath=r.written;
    if(canMutate(r.written)){
      if(area.value!==submitted)replaceDraft(r.written,area.value);
      else replaceDraft(r.written,null);
    }
    if(stillActive&&area.value!==submitted){fileDraftFlush=saveDraft;fileDraftOwner=owner;discard.hidden=false;status.textContent='Saved '+r.bytes+' bytes to '+r.written+'. Newer edits are kept as a draft on this device.';}
    else if(stillActive){fileDraftFlush=null;fileDraftOwner=null;discard.hidden=true;status.textContent='Saved '+r.bytes+' bytes to '+r.written;}
    download.href='/api/file-download?path='+encodeURIComponent(r.written);
    toast('File saved on your Mac.');
  });
}
function welcome() {
  currentChat=null; activeRun=null;
  $('#send').disabled=false; $('#stop').hidden=true;
  $('#chat-workspace').textContent=state.settings.workspace;
  $('#export-chat').hidden=true;$('#archive-chat').hidden=true;$('#rename-chat').hidden=true;$('#delete-chat').hidden=true;
  $('#conversation').innerHTML=`<div class="welcome"><div class="eyebrow">A LITTLE LESS FRICTION. A LOT MORE FLOYD.</div><h1>Your next idea.<br><em>Already in motion.</em></h1><p>A personal assistant that works where you do. Connect your models, bring your tools, and make something happen.</p><div class="suggestions"><button class="suggestion" data-prompt="Explore my workspace and tell me what projects are here."><span>⌘</span><strong>Build something</strong><small>Explore a project or work on code</small></button><button class="suggestion" data-prompt="Help me turn an idea into a concrete plan."><span>↗</span><strong>Think it through</strong><small>Make a plan and find your next step</small></button><button class="suggestion" data-prompt="List the files in my workspace and help me find what I need."><span>▤</span><strong>Work with my files</strong><small>Read, organize, and create locally</small></button></div><div class="workspace-strip"><span>LOCAL WORKSPACE</span> Connected to your computer</div></div>`;
  $('#conversation').querySelectorAll('[data-prompt]').forEach(b=>b.onclick=()=>{$('#prompt').value=b.dataset.prompt;$('#prompt').focus();});
  renderChatList();updateConnectionLabel();
}
function messageContent(text, role='assistant') {
  return role === 'user' ? esc(text || '') : renderMarkdown(text);
}
function toolLabel(name) {
  const base=(name||'Tool').replace(/^mcp_/, '').replace(/_[a-f0-9]{12}$/, '').replace(/^zapier_/, 'Zapier · ').replaceAll('_',' ');
  return base.charAt(0).toUpperCase()+base.slice(1);
}
function toolFailed(content) {
  if(/^(Tool error:|Zapier tool error:)/.test(content||''))return true;
  try{return JSON.parse(content).isError===true;}catch{return false;}
}
function renderMessage(m) {
  if(m.role==='tool')return `<article class="message"><details><summary>${toolFailed(m.content)?'Could not finish:':'✓'} ${esc(toolLabel(m.name))}</summary><pre>${esc(m.content)}</pre></details></article>`;
  if(!m.content && m.tool_calls)return '';
  const b=state.bots.find(x=>x.id===(m.bot_id||state.chats.find(c=>c.id===currentChat)?.bot_id));
  return `<article class="message ${esc(m.role)}"><div class="message-label">${m.role==='user'?'YOU':botAvatar(b,'avatar-small')+' '+esc(b?.name||'FLOYDBOT')}${m.partial?' · partial response':''}</div><div class="message-content">${messageContent(m.content,m.role)}</div>${(m.attachments||[]).map(a=>`<small class="subtle">▤ ${esc(a.name)}</small>`).join('')}</article>`;
}
async function openChat(id, follow=true) {
  currentChat=id;view('chat');
  const d=await api('chats/'+id);
  $('#bot-select').value=d.chat.bot_id;
  $('#chat-workspace').textContent=d.chat.workspace||state.settings.workspace;
  $('#export-chat').hidden=false;$('#archive-chat').hidden=false;$('#rename-chat').hidden=false;$('#delete-chat').hidden=false;$('#archive-chat').textContent=d.chat.archived?'Restore':'Archive';
  const bot=state.bots.find(x=>x.id===d.chat.bot_id), parent=state.bots.find(x=>x.id===bot?.orchestrator_id);
  const report=d.runs.find(r=>r.report_id);
  $('#conversation').innerHTML=(parent?`<div class="team-chat-note">${botAvatar(bot,'avatar-small')} ${esc(bot.name)} · ${bot.report_only_to_orchestrator?'Reports only to':'Assigned to'} ${esc(parent.name)}. You can work with this bot directly.${report?' Latest report delivered.':''}</div>`:'')+d.messages.map(renderMessage).join('');
  const run=d.runs[0];
  if(run?.error)$('#conversation').insertAdjacentHTML('beforeend',`<div class="run-error">${esc(run.error)}</div>`);
  if(run && run.status!=='running')$('#conversation').insertAdjacentHTML('beforeend',`<div class="run-status">${esc(run.status)} · ${Math.max(0,(run.finished-run.started)).toFixed(1)}s${run.usage?.output_tokens?' · '+run.usage.output_tokens+' output tokens':''}</div>`);
  activeRun=d.runs.find(r=>r.status==='running')||null;
  $('#send').disabled=!!activeRun;$('#stop').hidden=!activeRun;
  if(activeRun && follow)pollRun(activeRun.id);
  renderChatList();updateConnectionLabel();scrollBottom();
}
function scrollBottom() {const el=$('#conversation');el.scrollTop=el.scrollHeight;}
async function send() {
  const prompt=$('#prompt').value.trim();if(!prompt)return;
  $('#send').disabled=true;
  try {
    if(!currentChat){const c=await api('chats',{bot_id:$('#bot-select').value});currentChat=c.id;}
    const run=await api('run',{chat_id:currentChat,prompt,mode:$('#mode').value,attachments});
    $('#prompt').value='';attachments=[];renderAttachments();
    await refresh();await openChat(currentChat,false);pollRun(run.id);
  } catch(e) {$('#send').disabled=false;throw e;}
}
async function pollRun(id) {
  if(polling===id)return;polling=id;let after=0, rendered='';
  while(polling===id) {
    try {
      const data=await api('events/'+id+'?after='+after);
      if(data.run?.chat_id!==currentChat){polling=false;return;}
      let pending=$('#live-message');
      if(!pending){$('#conversation').insertAdjacentHTML('beforeend','<article class="message" id="live-message"><div class="message-label">◈ FLOYDBOT <span class="subtle">Working…</span></div><div class="message-content"></div><div class="live-tools"></div></article>');pending=$('#live-message');}
      for(const e of data.events) {
        after=e.seq;
        if(e.type==='delta')rendered+=e.data.text;
        if(e.type==='tool_start')pending.querySelector('.live-tools').textContent='↳ '+toolLabel(e.data.name)+' · working';
        if(e.type==='tool_result')pending.querySelector('.live-tools').textContent=(toolFailed(e.data.result)?'Could not finish: ':'✓ ')+toolLabel(e.data.name);
        if(e.type==='delegated')pending.querySelector('.live-tools').textContent='↳ '+e.data.name+' is working on an assigned task';
      }
      pending.querySelector('.message-content').innerHTML=messageContent(rendered);
      scrollBottom();
      if(data.run && data.run.status!=='running') {
        polling=false;await refresh();await openChat(currentChat,false);return;
      }
    }catch(e){toast(e.message);}
    await new Promise(r=>setTimeout(r,350));
  }
}
function field(label,name,value='',type='text',help='') {return `<label class="field">${label}<input name="${name}" type="${type}" value="${esc(value)}">${help?'<small>'+help+'</small>':''}</label>`;}
function textarea(label,name,value='',help='') {return `<label class="field">${label}<textarea name="${name}">${esc(value)}</textarea>${help?'<small>'+help+'</small>':''}</label>`;}
function dialog(html,submit) {$('#editor-form [type=submit]').hidden=false;$('#editor-form [type=submit]').textContent='Save';$('#editor-form [type=submit]').classList.remove('danger-fill');$('#editor-content').innerHTML=html;if(!$('#editor').open)$('#editor').showModal();$('#editor-form').onsubmit=safe(async e=>{e.preventDefault();const b=$('#editor-form button[type=submit]');b.disabled=true;try{await submit(Object.fromEntries(new FormData(e.target)));$('#editor').close();await refresh();view(currentView);}finally{b.disabled=false;}});}
function editProvider(profile={}) {
  dialog(`<h2>${profile.id?'Edit':'Connect'} a model provider</h2><p>Use your own account or a local server. The API address and model name are yours to choose.</p>${field('Connection name','name',profile.name||'')}
  <label class="field">API format<select name="kind"><option value="openai">OpenAI-compatible (OpenAI, xAI, OpenRouter, custom)</option><option value="anthropic">Anthropic-compatible</option><option value="ollama">Ollama</option></select></label>
  ${field('API base address','base_url',profile.base_url||'https://api.openai.com/v1','url','OpenAI-compatible addresses usually end in /v1. Ollama uses http://127.0.0.1:11434.')}
  ${field('Model name (optional)','model',profile.model||'','text','An owner-selected model to save with this connection. Adding a provider does not change your default.')}
  ${textarea('Saved models · one name per line','models',modelNames(profile).join('\n'),'Models are imported automatically. Add any custom model names here.')}${field('API key','api_key','','password',profile.has_key?'A key is saved. Leave blank to keep it.':'Saved in macOS Keychain. Leave blank for a server that needs no key.')}
  ${field('Or use an environment variable','key_env',profile.key_env||'','text','Example: OPENAI_API_KEY. This takes precedence over a saved key.')}
  <div class="two-col">${field('Request timeout (seconds)','timeout',profile.timeout||180,'number')}${field('Anthropic response token allowance','max_tokens',profile.max_tokens||8192,'number')}</div>`,async d=>{
    const p=await api('providers',{...profile,...d,include_cloud:$('#provider-cloud')?.checked??profile.include_cloud});
    toast(p.catalog_error?'Provider saved. Model list: '+p.catalog_error:'Provider saved. '+(p.catalog?.length||0)+' models imported.');
  });
  $('#editor [name=kind]').value=profile.kind||'openai';
  $('#editor [name=kind]').closest('label').insertAdjacentHTML('afterend',`<label class="login-choice" id="provider-cloud-field"><input type="checkbox" id="provider-cloud" ${profile.include_cloud!==false?'checked':''}> Include Ollama cloud models</label>`);
  $('#provider-cloud-field').hidden=profile.kind!=='ollama';
  $('#editor [name=kind]').onchange=e=>{
    const k=e.target.value;$('#provider-cloud-field').hidden=k!=='ollama';$('#editor [name=base_url]').value={openai:'https://api.openai.com/v1',anthropic:'https://api.anthropic.com/v1',ollama:'http://127.0.0.1:11434'}[k];
    if(!$('#editor [name=name]').value)$('#editor [name=name]').value={openai:'My API',anthropic:'Anthropic',ollama:'Ollama'}[k];
  };
}
function renderSettings() {
  const c=state.settings.coding||{};
  $('#settings-view').innerHTML=`<div class="page-intro"><div><h1>Settings</h1><p>Your model, your coding platform, your working directory.</p></div><span class="badge">LOCAL SETTINGS</span></div>
  <div class="card"><h2>Setup & phone access</h2><p>Run the first-run setup again to revisit your model connections and phone access through Tailscale. Nothing you have is deleted.</p><div class="row"><button id="rerun-setup" class="primary">Run setup again</button><button id="phone-setup">Phone access</button></div></div>
  <div class="card"><h2>Model library</h2><p>Save providers and models, then assign each bot the connection you choose.</p><button id="open-model-library">Open Models & providers ↗</button></div>
  <div class="card"><h2>Agent browser · Safari</h2><p>Bots use Apple’s separate Safari automation session. It does not use your ordinary profiles or personal AutoFill passwords. Your Chrome browser stays yours.</p><button id="check-browser">Check Safari connection</button><p id="browser-status" role="status"></p><button id="open-browser-logins">Choose browser logins ↗</button></div>
  <form id="preferences"><div class="card"><h2>Your coding platform</h2><p>Coding mode runs the program you choose. Each program keeps its own account and settings. The built-in agent uses the provider and model you assigned to the bot.</p><label class="field">Default coding platform<select id="coding-select" name="coding_id"><option value="">Choose during setup…</option>${state.coding_platforms.map(p=>`<option value="${p.id}">${esc(p.label)}${p.available||p.id==='custom'?'':' · not installed'}</option>`).join('')}</select></label><button type="button" id="browse-coding-command">Browse programs…</button><div id="coding-fields">${field('Command or full executable path','command',c.command||'')}${textarea('Arguments (JSON array)','args',JSON.stringify(c.args||['{prompt}']),'The {prompt} placeholder is replaced with your request. Arguments are passed directly to the program, without a shell.')}</div></div>
  <div class="card"><h2>Retained artifact files</h2><p>Managed files you chose to keep when removing their Library entry. They are not shown anywhere else; this list and cleanup keep them reachable.</p><div class="row"><button id="refresh-retained">Refresh</button><button id="clear-retained" class="danger">Delete retained files…</button></div><p id="retained-summary" class="subtle">Checking…</p></div>
  <div class="card"><h2>Plugin downloads</h2><p>Downloaded MCP plugin files. Cleanup removes downloads that no saved connection uses; an in-use plugin is kept.</p><div class="row"><button id="refresh-plugins">Refresh</button><button id="cleanup-plugins" class="danger">Clean up downloads…</button></div><p id="plugin-summary" class="subtle">Checking…</p></div>
  <div class="card"><h2>Automatic check-ins</h2><p>Heartbeat and scheduled conversations older than 30 days. Clearing removes those conversations, their messages and runs. Bots, schedules and other conversations stay.</p><div class="row"><button id="refresh-automatic">Refresh</button><button id="clear-automatic" class="danger">Clear older check-ins…</button></div><p id="automatic-summary" class="subtle">Checking…</p></div>
  <div class="card"><h2>Version history</h2><p>Copies saved when files are overwritten or edited. Clearing history frees these copies; your current files are unchanged.</p><div class="row"><button id="refresh-versions">Refresh</button><button id="clear-versions" class="danger">Clear version history…</button></div><p id="version-summary" class="subtle">Checking…</p></div>
  <div class="card"><h2>Coding worktrees</h2><p>Isolated copies made for coding runs. Cleanup removes copies whose runs have finished; uncommitted changes inside them are discarded.</p><div class="row"><button id="refresh-worktrees">Refresh</button><button id="cleanup-worktrees" class="danger">Clean up finished…</button></div><div id="worktree-list" class="backup-list"></div></div>
  <div class="card"><h2>Backups</h2><p>Snapshots of your conversations, bots, knowledge, settings and managed files. Restoring replaces this instance; a safety copy is made first.</p><div class="row"><button id="create-backup" class="primary">Create backup now</button><button id="refresh-backups">Refresh</button></div><div id="backup-list" class="backup-list"></div></div>
  <div class="card"><h2>Conversation names</h2><label class="login-choice"><input type="checkbox" name="auto_titles" ${state.settings.auto_titles===false?'':'checked'}> Name new conversations from their first exchange</label><p>Uses one short request to the conversation’s own model after its first reply. The cost shows on that reply. A name you give a conversation is never replaced.</p></div><div class="card"><h2>Workspace & appearance</h2>${field('Default working directory','workspace',state.settings.workspace)}<button type="button" id="browse-workspace">Browse folders…</button><label class="field">Appearance<select name="theme"><option value="dark">Dark</option><option value="light">Light</option></select></label><p>Local tools execute your requests directly. Your operating system and selected coding program retain their own permissions.</p><button class="primary" type="submit">Save preferences</button></div></form>`;
  $('#open-model-library').onclick=()=>view('models');
  $('#rerun-setup').onclick=e=>FloydOnboarding.open('rerun',{start:'welcome',opener:e.currentTarget});
  $('#phone-setup').onclick=e=>FloydOnboarding.phone(e.currentTarget);
  $('#browse-coding-command').onclick=safe(()=>pickMacPath({title:'Choose coding program',kind:'executable',start:'/usr/local/bin',onChoose:path=>{$('#preferences [name=command]').value=path;$('#coding-select').value='custom';$('#coding-fields').hidden=false;}}));
  $('#browse-workspace').onclick=safe(()=>pickMacPath({title:'Choose working folder',kind:'folder',onChoose:path=>{$('#preferences [name=workspace]').value=path;}}));
  $('#open-browser-logins').onclick=()=>view('logins');
  $('#create-backup').onclick=safe(async()=>{const made=await api('backup',{});toast('Backup created · '+Math.round(made.bytes/1024)+' KB.');await renderBackups();});
  $('#refresh-backups').onclick=safe(renderBackups);
  renderBackups();
  $('#refresh-worktrees').onclick=safe(renderWorktrees);
  $('#cleanup-worktrees').onclick=()=>cleanupWorktrees();
  renderWorktrees();
  $('#refresh-versions').onclick=safe(renderVersionStorage);
  $('#clear-versions').onclick=()=>clearVersions();
  renderVersionStorage();
  $('#refresh-automatic').onclick=safe(renderAutomaticChats);
  $('#clear-automatic').onclick=()=>clearAutomaticChats();
  renderAutomaticChats();
  $('#refresh-plugins').onclick=safe(renderPluginStorage);
  $('#cleanup-plugins').onclick=()=>cleanupPlugins();
  renderPluginStorage();
  $('#refresh-retained').onclick=safe(renderRetainedArtifacts);
  $('#clear-retained').onclick=()=>clearRetainedArtifacts();
  renderRetainedArtifacts();
  $('#check-browser').onclick=safe(async()=>{const target=$('#browser-status');target.textContent='Connecting to Safari…';try{const r=await api('browser-status');target.textContent=r.version+' · '+r.tool_count+' native tools connected.';}catch(e){target.textContent=e.message;}});
  $('#coding-select').value=c.id||'';$('#preferences [name=theme]').value=state.settings.theme;
  $('#coding-fields').hidden=c.id==='builtin';
  $('#coding-select').onchange=e=>{const p=state.coding_platforms.find(p=>p.id===e.target.value);$('#coding-fields').hidden=p?.id==='builtin';if(p){$('#preferences [name=command]').value=p.command;$('#preferences [name=args]').value=JSON.stringify(p.args);}};
  $('#preferences').onsubmit=safe(async e=>{e.preventDefault();const d=Object.fromEntries(new FormData(e.target));const p=state.coding_platforms.find(p=>p.id===d.coding_id);await api('settings',{workspace:d.workspace,theme:d.theme,auto_titles:d.auto_titles==='on',coding:p?{id:p.id,label:p.label,command:d.command,args:JSON.parse(d.args)}:{}});await refresh();renderSettings();toast('Preferences saved.');});
}
function renderModelLibrary() {
  const defaultProvider=state.providers.find(p=>p.id===state.settings.provider_id);
  const defaultModel=state.settings.model||defaultProvider?.model;
  $('#models-view').innerHTML=`<div class="page-intro"><div><h1>Models & providers</h1><p>Save your connections once. You choose the provider and model for every bot.</p></div><div class="row"><button id="find-local-models">Find local models</button><button class="primary" id="add-provider">＋ Add provider</button></div></div><div class="card"><strong>Your default</strong><p>${defaultProvider&&defaultModel?esc(defaultProvider.name+' · '+defaultModel):'No default selected. Choose a saved model below.'}</p><p>Bots set to “Use my default” follow this choice. Assigned bots keep their own choices.</p></div><div id="sharing-panel">${typeof sharingPanelHTML==='function'?sharingPanelHTML():''}</div><label class="field">Search providers and models<input id="model-search" placeholder="Provider or model name…"></label><div id="provider-library"></div>`;
  $('#add-provider').onclick=()=>editProvider();$('#find-local-models').onclick=safe(showLocalModels);
  const draw=()=>{
    const q=$('#model-search').value.toLowerCase();
    $('#provider-library').innerHTML=state.providers.filter(p=>[p.name,...modelNames(p)].some(x=>String(x).toLowerCase().includes(q))).map(p=>{
      const names=modelNames(p).filter(m=>String(p.name||'').toLowerCase().includes(q)||m.toLowerCase().includes(q));
      const share=typeof shareControls==='function'?shareControls(p):{line:'',badge:'',button:''};
      return `<section class="card provider-card" data-library-provider="${esc(p.id)}"><div class="row end"><div><h2>${esc(p.name)}</h2><p>${esc({openai:'OpenAI-compatible',anthropic:'Anthropic-compatible',ollama:'Ollama'}[p.kind])} · ${esc(p.base_url)}</p>${share.line}</div><div class="row">${share.badge}${p.mine===false?'':`<button data-discover="${esc(p.id)}">Discover models</button>${share.button}<button data-provider="${esc(p.id)}">Edit provider</button><button data-delete-provider="${esc(p.id)}" class="danger">Delete</button>`}</div></div><p role="status">${p.catalog_error?'Could not refresh models: '+esc(p.catalog_error):p.catalog_updated?'Models updated '+new Date(p.catalog_updated*1000).toLocaleString():'Models will import automatically.'}</p>${p.catalog_warning?`<p>${esc(p.catalog_warning)}</p>`:''}<div class="model-list">${names.map(m=>`<div class="model-row"><span>${esc(m)}</span>${p.id===state.settings.provider_id&&m===defaultModel?'<span class="badge">YOUR DEFAULT</span>':`<button data-default-provider="${esc(p.id)}" data-default-model="${esc(m)}">Use as default</button>`}</div>`).join('')||'<p>No saved models. Edit this provider to add names, or discover models.</p>'}</div><div id="discovered-${esc(p.id)}"></div></section>`;
    }).join('')||'<div class="empty">No matching providers or models.</div>';
    $('#provider-library').querySelectorAll('[data-provider]').forEach(b=>b.onclick=()=>editProvider(state.providers.find(p=>p.id===b.dataset.provider)));
    $('#provider-library').querySelectorAll('[data-share-provider]').forEach(b=>b.onclick=()=>shareConnection(state.providers.find(p=>p.id===b.dataset.shareProvider)));
    if (typeof appendSpendingControls === 'function') appendSpendingControls();
    $('#provider-library').querySelectorAll('[data-default-provider]').forEach(b=>b.onclick=safe(async()=>{await api('default-model',{provider_id:b.dataset.defaultProvider,model:b.dataset.defaultModel});await refresh();renderModelLibrary();toast('Your default model is saved.');}));
    $('#provider-library').querySelectorAll('[data-delete-provider]').forEach(b=>b.onclick=safe(async()=>{const plan=await api('provider-delete',{id:b.dataset.deleteProvider});const bl=plan.blockers,problems=[];if(bl.bots.length)problems.push(bl.bots.length+' bot'+(bl.bots.length===1?'':'s')+': '+bl.bots.join(', '));if(bl.default)problems.push('your default model');if(bl.chats.length)problems.push(bl.chats.length+' conversation'+(bl.chats.length===1?'':'s')+': '+bl.chats.slice(0,5).join(', '));if(bl.schedules.length)problems.push(bl.schedules.length+' schedule'+(bl.schedules.length===1?'':'s')+': '+bl.schedules.slice(0,5).join(', '));if(bl.active_runs)problems.push(bl.active_runs+' active run'+(bl.active_runs===1?'':'s'));if(problems.length){toast('This provider is still in use. Reassign or remove: '+problems.join('; ')+'.');return;}dialog(`<h2>Delete ${esc(plan.provider.name)}?</h2><p>This removes the provider, its ${plan.models.length} saved model${plan.models.length===1?'':'s'}${plan.key_stored?' and its saved API key':''}. Other connections stay.</p>`,async()=>{await api('provider-delete',{id:plan.provider.id,confirm:true});});$('#editor-form [type=submit]').textContent='Delete provider';$('#editor-form [type=submit]').classList.add('danger-fill');}));
    $('#provider-library').querySelectorAll('[data-discover]').forEach(b=>b.onclick=safe(async()=>{
      b.disabled=true;try{
        const result=await syncModelLibrary(true,b.dataset.discover);const d={models:result.providers[0].catalog||[]};if(result.providers[0].catalog_error)throw new Error(result.providers[0].catalog_error);
        const box=document.getElementById('discovered-'+b.dataset.discover);
        box.innerHTML=`<p>${d.models.length} models imported automatically. Your bots and default are unchanged.</p><label class="field">Discovered models<select multiple size="6">${d.models.map(m=>`<option value="${esc(m.id)}">${esc(m.id)}${m.remote?' · cloud':''}</option>`).join('')}</select></label><div class="row"><button data-save-selected>Save selected models</button><button data-save-all>Save all discovered models</button></div>`;
        const save=async names=>{if(!names.length){toast('Select the models you want to save.');return;}const p=state.providers.find(p=>p.id===b.dataset.discover);await api('providers',{id:p.id,models:[...modelNames(p),...names]});await refresh();renderModelLibrary();toast('Models saved to your library. Your assignments are unchanged.');};
        box.querySelector('[data-save-selected]').onclick=safe(()=>save([...box.querySelector('select').selectedOptions].map(o=>o.value)));
        box.querySelector('[data-save-all]').onclick=safe(()=>save(d.models.map(m=>m.id)));
      }finally{b.disabled=false;}
    }));
  };
  $('#model-search').oninput=draw;draw();
  if(typeof loadSharing==='function'){
    bindSharingPanel(()=>renderModelLibrary());
    loadSharing().then(()=>{if(currentView==='models'&&$('#sharing-panel')){$('#sharing-panel').innerHTML=sharingPanelHTML();bindSharingPanel(()=>renderModelLibrary());draw();}}).catch(()=>{});
  }
  if(state.model_imports?.length){
    const imports=document.createElement('section');imports.className='card';imports.innerHTML='<h2>Model imports</h2>'+state.model_imports.map(j=>`<div class="row"><span>${esc(j.name)} · ${esc(j.status)}</span><button data-import-job="${esc(j.id)}">View import</button>${['running','queued'].includes(j.status)?'':`<button data-uninstall-import="${esc(j.id)}">Uninstall model…</button><button data-remove-import="${esc(j.id)}" class="danger">Remove record</button>`}</div>`).join('');$('#models-view').append(imports);
    imports.querySelectorAll('[data-import-job]').forEach(b=>b.onclick=safe(()=>showModelImport(state.model_imports.find(j=>j.id===b.dataset.importJob))));
    imports.querySelectorAll('[data-uninstall-import]').forEach(b=>b.onclick=()=>uninstallModel(state.model_imports.find(j=>j.id===b.dataset.uninstallImport)));
    imports.querySelectorAll('[data-remove-import]').forEach(b=>b.onclick=safe(async()=>{await api('model-import-delete',{id:b.dataset.removeImport});await refresh();view('models');toast('Import record removed.');}));
  }
  // Only an owner refreshes a connection's catalog (the server skips shared ones), so a shared connection never counts as stale here.
  if(!catalogSync&&state.providers.some(p=>p.mine!==false&&(!p.catalog_checked||Date.now()/1000-p.catalog_checked>=3600))){
    syncModelLibrary().then(()=>{if(currentView==='models')renderModelLibrary();}).catch(e=>toast(e.message));
  }
}
function botAvatar(b, extra='') {
  return b?.avatar?`<img class="bot-avatar ${extra}" src="${esc(b.avatar)}" alt="${esc(b.name)} avatar">`:`<span class="bot-avatar avatar-initial ${extra}" aria-hidden="true">${esc((b?.name||'F').trim().slice(0,1).toUpperCase())}</span>`;
}
function confirmBotDelete(b) { return safe(async()=>{
  const plan=await api('bot-delete',{id:b.id});
  const labels={chats:['conversation','conversations'],messages:['message','messages'],runs:['run','runs'],schedules:['scheduled task','scheduled tasks'],tasks:['task','tasks'],memories:['memory','memories'],knowledge:['knowledge document','knowledge documents'],reports:['work report','work reports'],artifacts:['artifact','artifacts'],media:['media file','media files'],context_files:['context file','context files']};
  const items=Object.entries(labels).map(([key,[one,many]])=>{const n=plan.counts[key]||0;return n?`<li>${n} ${n===1?one:many}</li>`:'';}).filter(Boolean);
  const children=plan.children.length?`<p><strong>${plan.children.length} specialist${plan.children.length===1?'':'s'}</strong> will become independent: ${plan.children.map(x=>esc(x.name)).join(', ')}.</p>`:'';
  dialog(`<h2>Delete ${esc(b.name)}?</h2><p>This permanently removes the bot and its records. Files it wrote in your workspace are not deleted.</p>${children}<ul>${items.join('')||'<li>No dependent records.</li>'}</ul><p class="danger">This cannot be undone.</p>`,async()=>{
    await api('bot-delete',{id:b.id,confirm:true});
    currentChat=null;currentView='bots';toast('Bot deleted.');
  });
  $('#editor-form [type=submit]').textContent='Delete permanently';
  $('#editor-form [type=submit]').classList.add('danger-fill');
})(); }
function editBot(b={}) {
  let selectedAvatar=b.avatar||'', avatarRead=0;
  const managers=state.bots.filter(x=>x.is_orchestrator&&x.id!==b.id);
  const children=state.bots.filter(x=>x.orchestrator_id===b.id);
  dialog(`<h2>${b.id?'Edit':'Create'} a bot</h2><div class="avatar-editor"><div id="avatar-preview">${botAvatar(b)}</div><div><label class="field">Avatar · PNG or JPEG<input type="file" id="bot-avatar-file" accept="image/png,image/jpeg,.png,.jpg,.jpeg"></label><button type="button" id="remove-bot-avatar">Remove avatar</button><small id="avatar-status" role="status"></small></div></div>${field('Name','name',b.name||'')}<label class="field">Provider for this bot<select name="provider_id"><option value="">Use my default</option>${state.providers.map(p=>`<option value="${esc(p.id)}">${esc(p.name)}</option>`).join('')}</select></label><div id="bot-model-field"><label class="field">Model for this bot<select name="model"></select></label></div><p id="bot-choice-note"></p><fieldset class="bot-team-settings"><legend>Role & reporting</legend><label class="login-choice"><input type="checkbox" name="is_orchestrator" ${b.is_orchestrator?'checked':''}> Make this bot an orchestrator</label><p>Orchestrators assign specialists in parallel, check their work, and own the complete deliverable.</p>${children.length?`<p id="demote-note" hidden>Removing this role makes its ${children.length} assigned bot${children.length===1?'':'s'} independent. Their model choices and instructions stay saved.</p>`:''}<label class="field">Reports to<select name="orchestrator_id"><option value="">Independent · no orchestrator</option>${managers.map(x=>`<option value="${esc(x.id)}">${esc(x.name)}</option>`).join('')}</select></label><label class="login-choice"><input type="checkbox" name="report_only_to_orchestrator" ${b.report_only_to_orchestrator?'checked':''}> Report only to the selected orchestrator</label><p id="report-choice-note"></p></fieldset>${textarea('Instructions · this bot’s specialty','instructions',b.instructions||'')}${textarea('Knowledge & reference material','knowledge',b.knowledge||'','Included in this bot’s conversations. You can also attach text files to individual messages.')}${b.id&&b.id!=='floyd'?'<div class="danger-zone"><button type="button" id="delete-bot" class="danger-fill">Delete bot</button></div>':''}`,d=>api('bots',{...b,...d,avatar:selectedAvatar,is_orchestrator:$('#editor [name=is_orchestrator]').checked,report_only_to_orchestrator:$('#editor [name=report_only_to_orchestrator]').checked}));
  if(b.id&&b.id!=='floyd') $('#delete-bot').onclick=()=>confirmBotDelete(b);
  const providerSelect=$('#editor [name=provider_id]'),modelSelect=$('#editor [name=model]');
  providerSelect.value=b.provider_id||'';
  const fillModels=(initial=false)=>{
    const p=state.providers.find(p=>p.id===providerSelect.value);
    $('#bot-model-field').hidden=!providerSelect.value;
    const names=[...new Set([...modelNames(p),...(initial&&b.model?[b.model]:[])])];
    modelSelect.innerHTML='<option value="">Choose a model…</option>'+names.map(m=>`<option value="${esc(m)}">${esc(m)}</option>`).join('');
    modelSelect.value=initial?(b.model||''):'';modelSelect.required=!!providerSelect.value;
    const c=chosenModel(null);
    $('#bot-choice-note').textContent=providerSelect.value?'You choose this bot’s model. It will not switch providers or models automatically.':('Uses your saved default: '+(c.provider&&c.model?c.provider.name+' · '+c.model:'none selected')+'. You can change this assignment at any time.');
  };
  providerSelect.onchange=()=>fillModels(false);fillModels(true);
  const parent=$('#editor [name=orchestrator_id]'),exclusive=$('#editor [name=report_only_to_orchestrator]');
  parent.value=b.orchestrator_id||'';
  const reporting=()=>{
    exclusive.disabled=!parent.value;if(!parent.value)exclusive.checked=false;
    $('#report-choice-note').textContent=parent.value?(exclusive.checked?'All work reports go to this orchestrator, including tasks you give this bot directly. You can still see its activity and talk to it.':'This orchestrator can delegate work to this bot. Direct conversations remain independent.'):('This bot works independently. Designate an orchestrator to add it to a team.');
  };
  parent.onchange=reporting;exclusive.onchange=reporting;reporting();
  $('#editor [name=is_orchestrator]').onchange=e=>{if($('#demote-note'))$('#demote-note').hidden=e.target.checked;};
  $('#bot-avatar-file').onchange=safe(async e=>{
    const file=e.target.files[0];if(!file)return;
    if(!['image/png','image/jpeg'].includes(file.type)){throw new Error('Choose a PNG or JPEG image.');}
    const reading=++avatarRead,save=$('#editor-form button[type=submit]');save.disabled=true;
    $('#avatar-status').textContent='Reading '+file.name+'…';
    try {
      const data=await new Promise((resolve,reject)=>{const reader=new FileReader();reader.onload=()=>resolve(reader.result);reader.onerror=()=>reject(new Error('Could not read this image.'));reader.readAsDataURL(file);});
      const img=new Image();img.src=data;await img.decode();if(reading!==avatarRead)return;selectedAvatar=data;
      $('#avatar-preview').innerHTML=botAvatar({...b,name:$('#editor [name=name]').value,avatar:data});
      $('#avatar-status').textContent=file.name+' · ready to save';
    } finally {if(reading===avatarRead)save.disabled=false;}
  });
  $('#remove-bot-avatar').onclick=()=>{avatarRead++;selectedAvatar='';$('#editor-form button[type=submit]').disabled=false;$('#bot-avatar-file').value='';$('#avatar-preview').innerHTML=botAvatar({...b,avatar:''});$('#avatar-status').textContent='Avatar removed. Save to apply.';};
}
function renderBots() {
  const seen=new Set();
  const card=b=>{
    if(seen.has(b.id))return '';seen.add(b.id);
    const c=chosenModel(b.id), parent=state.bots.find(x=>x.id===b.orchestrator_id);
    const children=state.bots.filter(x=>x.orchestrator_id===b.id);
    const inbox=(state.reports||[]).filter(r=>r.orchestrator_id===b.id);
    return `<li class="bot-branch"><div class="card" data-bot-card="${esc(b.id)}"><div class="row end"><div class="bot-identity">${botAvatar(b)}<div><h2>${esc(b.name)}</h2><span class="badge">${b.is_orchestrator?'ORCHESTRATOR':parent?'SPECIALIST':'INDEPENDENT'}</span></div></div><button data-edit-bot="${b.id}">Edit bot</button></div><p class="bot-model-label">${c.default?'Your default · ':''}${c.provider&&c.model?esc(c.provider.name+' · '+c.model):'No model selected'}</p>${parent?`<p class="bot-reporting">↳ Reports ${b.report_only_to_orchestrator?'only ':''}to <strong>${esc(parent.name)}</strong></p>`:''}<p class="bot-instructions">${esc(b.instructions||'No specialty instructions yet.')}</p>${b.is_orchestrator?`<p>${children.length} assigned specialist${children.length===1?'':'s'} · ${inbox.length} work report${inbox.length===1?'':'s'}</p>`:''}<div class="actions">${b.knowledge?'<span class="badge">HAS KNOWLEDGE</span>':''}<button data-talk-bot="${b.id}">${b.is_orchestrator?'Talk to orchestrator':'Start a conversation'} ↗</button></div>${inbox.length?`<details class="team-inbox"><summary>Work reports (${inbox.length})</summary>${inbox.map(r=>`<div class="team-report"><strong>${esc(state.bots.find(x=>x.id===r.worker_bot_id)?.name||'Specialist')}</strong> · ${esc(r.status)}<p>${esc(r.content||r.error||'No text result.')}</p><div class="row"><button data-report-chat="${esc(r.chat_id)}">Inspect work ↗</button><button data-report-delete="${esc(r.id)}" class="danger">Dismiss</button></div></div>`).join('')}</details>`:''}</div>${children.length?`<ul class="bot-tree">${children.map(card).join('')}</ul>`:''}</li>`;
  };
  const roots=state.bots.filter(b=>!b.orchestrator_id||!state.bots.some(x=>x.id===b.orchestrator_id)).sort((a,b)=>Number(!!b.is_orchestrator)-Number(!!a.is_orchestrator));
  const tree=roots.map(card).join('')+state.bots.filter(b=>!seen.has(b.id)).map(card).join('');
  $('#bots-view').innerHTML=`<div class="page-intro"><div><h1>Your bots. Your team.</h1><p>Give each bot its specialty, model, and avatar. Talk to it directly or assign it to an orchestrator.</p></div><button class="primary" id="add-bot">＋ New bot</button></div><ul class="bot-tree root-tree">${tree}</ul>`;
  $('#add-bot').onclick=()=>editBot();
  document.querySelectorAll('[data-edit-bot]').forEach(b=>b.onclick=()=>editBot(state.bots.find(x=>x.id===b.dataset.editBot)));
  document.querySelectorAll('[data-talk-bot]').forEach(b=>b.onclick=safe(async()=>{const c=await api('chats',{bot_id:b.dataset.talkBot});await refresh();await openChat(c.id);$('#prompt').focus();}));
  document.querySelectorAll('[data-report-chat]').forEach(b=>b.onclick=safe(()=>openChat(b.dataset.reportChat)));
  document.querySelectorAll('[data-report-delete]').forEach(b=>b.onclick=()=>deleteReport((state.reports||[]).find(r=>r.id===b.dataset.reportDelete)));
}
function renderSchedules() {
  $('#schedules-view').innerHTML=`<div class="page-intro"><div><h1>Scheduled tasks</h1><p>Tasks run while the FLOYDBOT service is running on your Mac. You can close the browser; results appear as conversations.</p></div><button class="primary" id="add-schedule">＋ Schedule task</button></div>${state.schedules.map(s=>`<div class="card"><div class="row end"><h2>${esc(s.name)}</h2><span class="badge">${s.enabled?'SCHEDULED':'PAUSED / FINISHED'}</span></div><p>${esc(s.prompt)}</p><p>${new Date(s.next_run*1000).toLocaleString()} · ${s.interval_minutes?'Every '+s.interval_minutes+' minutes':'Once'}</p>${s.last_error?`<p class="danger">${esc(s.last_error)}</p>`:''}<div class="actions"><button data-edit-schedule="${s.id}">Edit</button><button data-toggle-schedule="${s.id}">${s.enabled?'Pause':'Enable'}</button><button data-delete-schedule="${s.id}" class="danger">Delete</button></div></div>`).join('')||'<div class="empty">No scheduled tasks yet.</div>'}`;
  const edit=s=>{const local=new Date((s.next_run||Date.now()/1000+3600)*1000);const date=new Date(local-local.getTimezoneOffset()*60000).toISOString().slice(0,16);dialog(`<h2>${s.id?'Edit':'Schedule'} a task</h2>${field('Task name','name',s.name||'')}${textarea('What should Floyd do?','prompt',s.prompt||'')}${field('First run','time',date,'datetime-local')}${field('Repeat every (minutes; 0 runs once)','interval_minutes',s.interval_minutes||0,'number')}<label class="field">Bot<select name="bot_id">${state.bots.map(b=>`<option value="${b.id}">${esc(b.name)}</option>`).join('')}</select></label><p>Uses the provider and model you assigned to the selected bot, or your default if that bot uses it. Runs in your default workspace.</p>`,d=>api('schedules',{...s,...d,mode:'chat',enabled:true,next_run:new Date(d.time).getTime()/1000}));$('#editor [name=bot_id]').value=s.bot_id||'floyd';};
  $('#add-schedule').onclick=()=>edit({});
  document.querySelectorAll('[data-edit-schedule]').forEach(b=>b.onclick=()=>edit(state.schedules.find(s=>s.id===b.dataset.editSchedule)));
  document.querySelectorAll('[data-toggle-schedule]').forEach(b=>b.onclick=safe(async()=>{const s=state.schedules.find(s=>s.id===b.dataset.toggleSchedule);await api('schedules',{...s,enabled:!s.enabled});await refresh();renderSchedules();}));
  document.querySelectorAll('[data-delete-schedule]').forEach(b=>b.onclick=safe(async()=>{const s=state.schedules.find(s=>s.id===b.dataset.deleteSchedule);if(!s)return;dialog(`<h2>Delete ${esc(s.name)}?</h2><p>This stops any run started by this schedule and permanently removes the schedule. Its last conversation remains.</p>`,async()=>{await api('schedules',{id:s.id,delete:true});});$('#editor-form [type=submit]').textContent='Delete schedule';$('#editor-form [type=submit]').classList.add('danger-fill');}));
}
function renderActivity() {
  const runs=state.runs;const tokens=runs.reduce((n,r)=>n+(r.usage?.input_tokens||0)+(r.usage?.output_tokens||0),0);
  const active=runs.filter(r=>['queued','running','waiting'].includes(r.status));
  $('#activity-view').innerHTML=`<div class="page-intro"><div><h1>Activity</h1><p>Actual runs and reported token usage. Provider charges stay with your provider.</p></div>${active.length?`<button id="stop-all-runs" class="danger">Stop all active work (${active.length})</button>`:''}</div><div class="metric-grid"><div class="metric"><strong>${runs.length}</strong><span>Recent runs</span></div><div class="metric"><strong>${runs.filter(r=>r.status==='complete').length}</strong><span>Completed</span></div><div class="metric"><strong>${tokens.toLocaleString()}</strong><span>Reported tokens</span></div></div>${runs.map(r=>`<div class="card"><div class="row end"><strong>${esc(state.chats.find(c=>c.id===r.chat_id)?.title||'Conversation')}</strong><span class="status-${r.status}">${esc(r.status)}</span></div><p>${esc(r.provider)} ${esc(r.model)} · ${new Date(r.started*1000).toLocaleString()} · ${r.finished?(r.finished-r.started).toFixed(1)+'s':'running'}</p>${r.error?`<p class="danger">${esc(r.error)}</p>`:''}<button data-run-chat="${r.chat_id}">Open conversation ↗</button></div>`).join('')}<details class="card" id="activity-log"><summary>Owner action log</summary><p class="subtle">File changes, deletions, backups and connection changes recorded on this Mac.</p><div id="audit-list">Loading…</div></details>`;
  document.querySelectorAll('[data-run-chat]').forEach(b=>b.onclick=safe(()=>openChat(b.dataset.runChat)));
  renderAuditLog();
  if($('#stop-all-runs'))$('#stop-all-runs').onclick=()=>{
    dialog(`<h2>Stop all active work?</h2><p>Running and waiting runs stop, and queued work is cancelled. Completed results stay in their conversations.</p>`,async()=>{await api('stop-all',{});toast('Active work stopped.');});
    $('#editor-form [type=submit]').textContent='Stop all';
    $('#editor-form [type=submit]').classList.add('danger-fill');
  };
}
async function renderAuditLog(){
  const root=$('#audit-list');if(!root)return;
  try{
    const data=await api('audit');
    root.innerHTML=(data.audit||[]).map(a=>`<div class="version-row"><span>${new Date(a.created*1000).toLocaleString()}</span><strong>${esc(a.action)}</strong><small>${esc(a.target||'')}</small></div>`).join('')||'<p class="subtle">No recorded actions yet.</p>';
  }catch(e){root.textContent=e.message;}
}
function deleteReport(report){
  dialog(`<h2>Dismiss this work report?</h2><p>This removes the report from the orchestrator’s inbox. The conversation, run and deliverables stay available.</p>`,async()=>{
    await api('report-delete',{id:report.id});
    toast('Report dismissed.');
  });
  $('#editor-form [type=submit]').textContent='Dismiss report';
  $('#editor-form [type=submit]').classList.add('danger-fill');
}
function uninstallModel(job){
  dialog(`<h2>Uninstall ${esc(job.name)} from Ollama?</h2><p>This removes the imported model and frees its disk space. It is refused while a bot, conversation, schedule or your default still selects it. Your import record is removed after a successful uninstall.</p>`,async()=>{
    await api('model-uninstall',{id:job.id,confirm:true});
    toast(job.name+' uninstalled.');
  });
  $('#editor-form [type=submit]').textContent='Uninstall model';
  $('#editor-form [type=submit]').classList.add('danger-fill');
}
function renderAttachments() {$('#attachment-list').innerHTML=attachments.map((a,i)=>`<span>${esc(a.name)} <button data-remove="${i}" title="Remove attachment">×</button></span>`).join('');$('#attachment-list').querySelectorAll('button').forEach(b=>b.onclick=()=>{attachments.splice(+b.dataset.remove,1);renderAttachments();});}
document.querySelectorAll('[data-view]').forEach(b=>b.onclick=safe(async()=>{await refresh();view(b.dataset.view);}));
$('#mode-label').onclick=()=>view('settings');
$('#new-chat').onclick=()=>{polling=false;view('chat');welcome();$('#prompt').focus();};
$('#connection-pill').onclick=()=>view('models');
$('#menu').onclick=()=>document.body.classList.toggle('menu-open');
$('#close-menu').onclick=()=>document.body.classList.remove('menu-open');
$('#send').onclick=safe(send);
$('#stop').onclick=safe(async()=>{if(activeRun){await api('stop',{id:activeRun.id});toast('Stopping this run…');}});
$('#prompt').onkeydown=e=>{if(e.key==='Enter'&&!e.shiftKey&&!e.isComposing){e.preventDefault();if(!$('#send').disabled)safe(send)();}};
$('#search').oninput=renderChatList;
$('#archive-toggle').onclick=()=>{archived=!archived;renderChatList();};
$('#close-editor').onclick=()=>$('#editor').close();
$('#attach').onclick=()=>$('#file-input').click();
$('#file-input').onchange=safe(async e=>{for(const f of e.target.files){const text=await f.text();if(text.includes('\0')){toast(f.name+' is not a text file. Attach a text export instead.');continue;}attachments.push({name:f.name,text});}e.target.value='';renderAttachments();});
$('#bot-select').onchange=safe(async e=>{const botId=e.target.value;if(currentChat){await api('chat-update',{id:currentChat,bot_id:botId,provider_id:'',model:''});await refresh();}updateConnectionLabel();});
$('#archive-chat').onclick=safe(async()=>{const c=state.chats.find(c=>c.id===currentChat);await api('chat-update',{id:currentChat,archived:!c.archived});await refresh();welcome();});
$('#rename-chat').onclick=()=>{const c=state.chats.find(c=>c.id===currentChat);if(!c)return;const id=currentChat;dialog(`<h2>Rename conversation</h2>${field('Title','title',c.title||'')}`,async d=>{const title=(d.title||'').trim();if(!title)throw new Error('Give the conversation a title.');await api('chat-update',{id,title});});};
$('#delete-chat').onclick=()=>{const c=state.chats.find(c=>c.id===currentChat);if(!c)return;const id=currentChat;dialog(`<h2>Delete ${esc(c.title)}?</h2><p>This permanently removes the conversation, its messages, runs, artifacts, uploads and saved transcript. This cannot be undone.</p>`,async()=>{await api('chat-delete',{id});currentChat=null;welcome();toast('Conversation deleted.');});$('#editor-form [type=submit]').textContent='Delete conversation';$('#editor-form [type=submit]').classList.add('danger-fill');};
$('#export-chat').onclick=safe(async()=>{const d=await api('chats/'+currentChat);const text='# '+d.chat.title+'\n\n'+d.messages.map(m=>'## '+m.role+'\n\n'+m.content).join('\n\n');const url=URL.createObjectURL(new Blob([text],{type:'text/markdown'}));const a=document.createElement('a');a.href=url;a.download=d.chat.title.replace(/[^a-z0-9 -]/gi,'').slice(0,60)+'.md';a.click();setTimeout(()=>URL.revokeObjectURL(url),1000);});
/* Cmd/Ctrl+K opens the command palette (chat-features.js). */
// Preview starts after its presentation controls are registered.

function renderLogins() {
  $('#logins-view').innerHTML=`<div class="page-intro"><div><h1>Browser logins</h1><p>Only logins you add and enable here are offered to the bots. Your personal Safari passwords are not imported.</p></div><button class="primary" id="add-browser-login">＋ Add login</button></div><div class="card"><p>Passwords are kept in this Mac’s Keychain. A bot asks to use an enabled login; FLOYDBOT fills it only on the exact website you saved. The password is not included in the bot’s tool result.</p><p>Disabling a login stops future filling. An existing signed-in website session may remain signed in.</p></div>${(state.browser_logins||[]).map(x=>`<div class="card"><div class="row end"><div><h2>${esc(x.name||x.origin)}</h2><p>${esc(x.origin)} · ${esc(x.username)}</p></div><div class="row"><button data-edit-login="${esc(x.id)}">Edit login</button><button data-delete-login="${esc(x.id)}">Delete…</button></div></div><label class="login-choice"><input type="checkbox" data-allow-login="${esc(x.id)}" ${x.enabled?'checked':''}> Allow bots to use this login</label><p>${x.has_password?'Password saved in Keychain.':'No password saved.'}</p></div>`).join('')||'<div class="empty">No logins shared with FLOYDBOT.</div>'}`;
  $('#add-browser-login').onclick=()=>editLogin();
  $('#logins-view').querySelectorAll('[data-edit-login]').forEach(b=>b.onclick=()=>editLogin(state.browser_logins.find(x=>x.id===b.dataset.editLogin)));
  $('#logins-view').querySelectorAll('[data-allow-login]').forEach(b=>b.onchange=safe(async()=>{await api('browser-logins',{id:b.dataset.allowLogin,enabled:b.checked});await refresh();renderLogins();}));
  $('#logins-view').querySelectorAll('[data-delete-login]').forEach(b=>b.onclick=()=>deleteLogin(state.browser_logins.find(x=>x.id===b.dataset.deleteLogin)));
}
function deleteLogin(login) {
  dialog(`<h2>Delete ${esc(login.name||login.origin)}?</h2><p>This removes the saved login and its password from this Mac’s Keychain and stops bots from using it. A website that is already signed in in Safari may remain signed in. This cannot be undone.</p>`,async()=>{
    await api('login-delete',{id:login.id,confirm:true});
    await refresh();renderLogins();toast('Login deleted.');
  });
  $('#editor-form [type=submit]').textContent='Delete login';
  $('#editor-form [type=submit]').classList.add('danger-fill');
}
async function renderRetainedArtifacts(){
  const root=$('#retained-summary');if(!root)return;
  try{const data=await api('retained-artifacts');root.textContent=data.count+' retained file'+(data.count===1?'':'s')+' · '+(data.bytes/1048576).toFixed(1)+' MB';$('#clear-retained').hidden=!data.count;}catch(e){root.textContent=e.message;}
}
function clearRetainedArtifacts(){
  dialog(`<h2>Delete retained artifact files?</h2><p>The files listed here are permanently removed. Current Library artifacts and files outside this retained list are unchanged.</p>`,async()=>{
    const result=await api('retained-artifacts-clear',{confirm:true});
    const failed=(result.failed||[]).length;
    toast(result.deleted+' retained file'+(result.deleted===1?'':'s')+' deleted.'+(failed?' '+failed+' could not be deleted; they remain listed.':''));
    await renderRetainedArtifacts();
  });
  $('#editor-form [type=submit]').textContent='Delete files';
  $('#editor-form [type=submit]').classList.add('danger-fill');
}
async function renderPluginStorage(){
  const root=$('#plugin-summary');if(!root)return;
  try{const data=await api('plugin-storage');root.textContent=data.count+' download'+(data.count===1?'':'s')+' · '+(data.bytes/1048576).toFixed(1)+' MB';$('#cleanup-plugins').hidden=!data.count;}catch(e){root.textContent=e.message;}
}
function cleanupPlugins(){
  dialog(`<h2>Clean up plugin downloads?</h2><p>Downloads that no saved connection references are removed. A plugin currently used by a connection is kept.</p>`,async()=>{
    const result=await api('plugin-cleanup',{confirm:true});
    toast(result.count+' plugin download'+(result.count===1?'':'s')+' removed.');
    await renderPluginStorage();
  });
  $('#editor-form [type=submit]').textContent='Clean up';
  $('#editor-form [type=submit]').classList.add('danger-fill');
}
async function renderAutomaticChats(){
  const root=$('#automatic-summary');if(!root)return;
  try{const data=await api('automatic-chats?days=30');root.textContent=data.count+' automatic conversation'+(data.count===1?'':'s')+' older than 30 days.';$('#clear-automatic').hidden=!data.count;}catch(e){root.textContent=e.message;}
}
function clearAutomaticChats(){
  dialog(`<h2>Clear older check-in conversations?</h2><p>Heartbeat and scheduled conversations older than 30 days are removed with their messages and runs. Bots, schedules and other conversations stay.</p>`,async()=>{
    const result=await api('automatic-chats-clear',{days:30,confirm:true});
    toast(result.count+' automatic conversation'+(result.count===1?'':'s')+' cleared.');
    await renderAutomaticChats();
  });
  $('#editor-form [type=submit]').textContent='Clear check-ins';
  $('#editor-form [type=submit]').classList.add('danger-fill');
}
async function renderVersionStorage(){
  const root=$('#version-summary');if(!root)return;
  try{const s=await api('version-storage');root.textContent=s.records+' saved version(s) · '+(s.bytes/1048576).toFixed(1)+' MB';}catch(e){root.textContent=e.message;}
}
function clearVersions(){
  dialog(`<h2>Clear version history?</h2><p>All saved version copies are removed. Your current files are unchanged. New versions will be recorded when files are edited again.</p>`,async()=>{
    const result=await api('version-clear',{});
    toast(result.records+' version record(s) cleared.');
    await renderVersionStorage();
  });
  $('#editor-form [type=submit]').textContent='Clear history';
  $('#editor-form [type=submit]').classList.add('danger-fill');
}
async function renderWorktrees(){
  const root=$('#worktree-list');if(!root)return;
  const data=await api('worktrees'),items=data.worktrees||[];
  root.innerHTML=items.map(w=>`<div class="version-row"><span>${esc(w.run_id)}</span><small>${esc(w.status)} · ${(w.bytes/1048576).toFixed(1)} MB</small><small>${esc(w.repo||'No source repository recorded')}</small></div>`).join('')||'<p class="subtle">No coding worktrees.</p>';
  $('#cleanup-worktrees').hidden=!items.some(w=>!w.active);
}
function cleanupWorktrees(){
  dialog(`<h2>Clean up finished worktrees?</h2><p>Copies whose runs have finished are removed. Any uncommitted changes inside them are discarded; the source repository is unchanged. Worktrees for active runs are kept.</p>`,async()=>{
    const result=await api('worktree-cleanup',{confirm:true});
    toast((result.removed||[]).length+' worktree(s) removed.');
    await renderWorktrees();
  });
  $('#editor-form [type=submit]').textContent='Clean up';
  $('#editor-form [type=submit]').classList.add('danger-fill');
}
async function renderBackups(){
  const root=$('#backup-list');if(!root)return;
  const data=await api('backups'),items=data.backups||[];
  root.innerHTML=items.map(b=>`<div class="version-row"><span>${b.kind==='safety'?'Safety copy':'Backup'} · ${esc(b.name)}</span><small>${Math.round(b.bytes/1024)} KB${b.valid?'':' · incomplete'}</small>${b.kind==='backup'&&b.valid?`<a href="/api/backup-download?name=${encodeURIComponent(b.name)}" download>Download</a>`:''}${b.restorable?`<button data-restore-backup="${esc(b.name)}">Restore…</button>`:''}<button data-delete-backup="${esc(b.name)}" class="danger">Delete…</button></div>`).join('')||'<p class="subtle">No backups yet.</p>';
  root.querySelectorAll('[data-restore-backup]').forEach(b=>b.onclick=()=>restoreBackup(b.dataset.restoreBackup));
  root.querySelectorAll('[data-delete-backup]').forEach(b=>b.onclick=()=>deleteBackup(b.dataset.deleteBackup));
}
function restoreBackup(name){
  dialog(`<h2>Restore ${esc(name)}?</h2><p>This replaces your current conversations, bots, settings, knowledge and managed files with this backup. A safety copy of the live instance is made first and stays listed below. Type <strong>RESTORE</strong> to confirm.</p>${field('Confirmation','confirm','')}`,async d=>{
    const result=await api('restore',{name,confirm:(d.confirm||'').trim()});
    const saved=String(result.safety_copy||'').split('/').pop();
    toast('Backup restored.'+(saved?' Safety copy: '+saved:'' ));
  });
  $('#editor-form [type=submit]').textContent='Restore backup';
  $('#editor-form [type=submit]').classList.add('danger-fill');
}
function deleteBackup(name){
  dialog(`<h2>Delete ${esc(name)}?</h2><p>The backup moves to your Mac’s Trash, where you can restore it. Your live instance is unchanged.</p>`,async()=>{
    await api('backup-delete',{name});
    toast('Backup moved to Trash.');
    await renderBackups();
  });
  $('#editor-form [type=submit]').textContent='Move to Trash';
  $('#editor-form [type=submit]').classList.add('danger-fill');
}
function editLogin(login={}) {
  dialog(`<h2>${login.id?'Edit':'Add'} a browser login</h2>${field('Login name','name',login.name||'')}${field('Website address','origin',login.origin||'','url','Use the exact site that receives the login, such as https://example.com.')}${field('Username or email','username',login.username||'')}${field('Password','password','','password',login.has_password?'A password is saved. Leave blank to keep it.':'Saved only in this Mac’s Keychain.')}<label class="login-choice"><input type="checkbox" name="enabled" ${login.enabled?'checked':''}> Allow bots to use this login</label><details><summary>Custom login fields (optional)</summary><p>Leave blank for a standard username/password form. For other forms, enter the page’s field selectors.</p>${field('Username field selector','username_selector',login.username_selector||'')}${field('Password field selector','password_selector',login.password_selector||'')}${field('Sign-in button selector','submit_selector',login.submit_selector||'')}</details>`,d=>api('browser-logins',{...login,...d,enabled:d.enabled==='on'}));
}
