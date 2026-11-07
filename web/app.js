const $ = (s) => document.querySelector(s);
const esc = (s = '') => String(s).replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
let state, currentChat = null, currentView = 'chat', attachments = [], archived = false, activeRun = null, polling = false;
async function api(path, data) {
  const response = await fetch('/api/' + path, data === undefined ? {} : {method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(data)});
  const result = await response.json();
  if (!response.ok) throw new Error(result.error || 'Request failed');
  return result;
}
function toast(text) { $('#toast').textContent = text; $('#toast').hidden = false; clearTimeout(toast.timer); toast.timer=setTimeout(()=>$('#toast').hidden=true,6500); }
function safe(fn) { return async (...args) => {try {await fn(...args);} catch(e) {toast(e.message);}}; }
async function refresh() {
  const selectedBot=$('#bot-select').value||'floyd';
  state = await api('state');
  document.body.classList.toggle('light',state.settings.theme==='light');
  const p = state.providers.find(p=>p.id===state.settings.provider_id);
  $('#provider-label').textContent = p ? p.name + ' · ' + p.model : 'Connect a model';
  $('#workspace-name').textContent = state.settings.workspace;
  $('#bot-select').innerHTML=state.bots.map(b=>`<option value="${esc(b.id)}">${esc(b.name)}</option>`).join('');
  $('#bot-select').value=state.chats.find(c=>c.id===currentChat)?.bot_id||selectedBot;
  $('#mode-label').textContent=state.settings.coding?.label || 'Choose your coding tool';
  renderChatList();
}
function renderChatList() {
  const q=$('#search').value.toLowerCase();
  $('#chat-list').innerHTML=state.chats.filter(c=>!!c.archived===archived && c.title.toLowerCase().includes(q)).sort((a,b)=>b.updated-a.updated).map(c=>`<button data-chat="${esc(c.id)}" class="${c.id===currentChat?'active':''}">${esc(c.title)}</button>`).join('') || '<div class="subtle" style="padding:12px">No conversations yet</div>';
  $('#chat-list').querySelectorAll('button').forEach(b=>b.onclick=safe(()=>openChat(b.dataset.chat)));
  $('#archive-toggle').textContent=archived?'Recent':'Archive';
}
function view(name) {
  currentView=name;
  document.querySelectorAll('.view').forEach(v=>v.hidden=v.id!==name+'-view');
  document.querySelectorAll('nav button').forEach(b=>b.classList.toggle('selected',b.dataset.view===name));
  $('#page-title').textContent={chat:'Conversations',files:'Files & drives',bots:'My bots',schedules:'Scheduled tasks',activity:'Activity',settings:'Settings & connections'}[name];
  document.body.classList.remove('menu-open');
  if(name==='settings')renderSettings();
  if(name==='bots')renderBots();
  if(name==='schedules')renderSchedules();
  if(name==='activity')renderActivity();
  if(name==='files')safe(()=>renderFiles())();
}
let filePath='', fileFolder='';
async function renderFiles(path=fileFolder||state.settings.workspace) {
  const d=await api('files?path='+encodeURIComponent(path));fileFolder=d.path;
  $('#files-view').innerHTML=`<div class="page-intro"><div><h1>Your Mac. All your drives.</h1><p>Open, edit, upload, and download files from this device.</p></div></div><div class="drive-shortcuts"><button data-folder="${esc(state.settings.workspace)}">Workspace</button><button data-folder="/Volumes">All drives</button>${d.drives.map(v=>`<button data-folder="${esc(v.path)}">▤ ${esc(v.name)}</button>`).join('')}</div><form id="path-form" class="path-form"><button type="button" id="folder-up" aria-label="Parent folder">↑</button><input aria-label="Folder path" name="path" value="${esc(d.path)}"><button class="primary">Open</button></form><div class="row"><button id="new-file">＋ New file</button><button id="new-folder">＋ Folder</button><button id="upload-file">Upload from this device</button><input id="drive-upload" type="file" multiple hidden><button id="use-folder">Use as workspace</button></div><div class="file-list" data-path="${esc(d.path)}">${d.entries.map(e=>`<div class="file-row"><button data-file="${esc(e.path)}" data-directory="${e.directory}"><span>${e.directory?'▤':'◇'}</span> ${esc(e.name)}</button><small>${e.directory?'Folder':e.bytes===null?'Unavailable':e.bytes.toLocaleString()+' B'}</small>${e.directory?'':`<a href="/api/file-download?path=${encodeURIComponent(e.path)}" download title="Download ${esc(e.name)}">↓</a>`}</div>`).join('')||'<div class="empty">This folder is empty.</div>'}</div><div id="file-editor"></div>`;
  document.querySelectorAll('[data-folder]').forEach(b=>b.onclick=safe(()=>renderFiles(b.dataset.folder)));
  $('#folder-up').onclick=safe(()=>renderFiles(d.parent));
  $('#path-form').onsubmit=safe(e=>{e.preventDefault();return renderFiles(new FormData(e.target).get('path'));});
  $('#use-folder').onclick=safe(async()=>{await api('settings',{workspace:d.path});await refresh();toast('Default workspace: '+d.path);});
  document.querySelectorAll('[data-file]').forEach(b=>b.onclick=safe(async()=>{
    if(b.dataset.directory==='true')return renderFiles(b.dataset.file);
    const f=await api('file?path='+encodeURIComponent(b.dataset.file));openFileEditor(f.path,f.content);
  }));
  $('#new-file').onclick=()=>openFileEditor(d.path+'/untitled.txt','');
  $('#new-folder').onclick=()=>dialog(`<h2>Create a folder</h2>${field('Folder path','path',d.path+'/new-folder')}`,async data=>{await api('folder',data);fileFolder=data.path;});
  $('#upload-file').onclick=()=>$('#drive-upload').click();
  $('#drive-upload').onchange=safe(async e=>{for(const f of e.target.files){const bytes=new Uint8Array(await f.arrayBuffer());let binary='';for(let i=0;i<bytes.length;i+=16384)binary+=String.fromCharCode(...bytes.subarray(i,i+16384));await api('file-upload',{path:d.path+'/'+f.name,base64:btoa(binary)});}await renderFiles(d.path);toast('Upload complete.');});
}
function openFileEditor(path,content) {
  filePath=path;$('#file-editor').innerHTML=`<div class="card"><div class="row end"><h2>File editor</h2><button id="close-file">Close editor</button></div><form id="save-file">${field('File path','path',path)}<label class="field">File content<textarea name="content" id="file-content" spellcheck="false">${esc(content)}</textarea></label><div class="row"><button type="submit" class="primary">Save file</button><a id="download-edited" href="/api/file-download?path=${encodeURIComponent(path)}" download>Download to this device ↓</a></div><p id="file-save-status">Saving an existing file keeps a timestamped copy of its previous contents.</p></form></div>`;
  $('#file-editor').scrollIntoView({behavior:'smooth',block:'start'});
  $('#close-file').onclick=()=>$('#file-editor').innerHTML='';
  $('#save-file').onsubmit=safe(async e=>{e.preventDefault();const d=Object.fromEntries(new FormData(e.target));const r=await api('file-save',d);filePath=r.written;$('#file-save-status').textContent='Saved '+r.bytes+' bytes to '+r.written;$('#download-edited').href='/api/file-download?path='+encodeURIComponent(r.written);toast('File saved on your Mac.');});
}
function welcome() {
  currentChat=null; activeRun=null;
  $('#send').disabled=false; $('#stop').hidden=true;
  $('#chat-workspace').textContent=state.settings.workspace;
  $('#export-chat').hidden=true;$('#archive-chat').hidden=true;
  $('#conversation').innerHTML=`<div class="welcome"><div class="eyebrow">A LITTLE LESS FRICTION. A LOT MORE FLOYD.</div><h1>Your next idea.<br><em>Already in motion.</em></h1><p>A personal assistant that works where you do. Connect your models, bring your tools, and make something happen.</p><div class="suggestions"><button class="suggestion" data-prompt="Explore my workspace and tell me what projects are here."><span>⌘</span><strong>Build something</strong><small>Explore a project or work on code</small></button><button class="suggestion" data-prompt="Help me turn an idea into a concrete plan."><span>↗</span><strong>Think it through</strong><small>Make a plan and find your next step</small></button><button class="suggestion" data-prompt="List the files in my workspace and help me find what I need."><span>▤</span><strong>Work with my files</strong><small>Read, organize, and create locally</small></button></div><div class="workspace-strip"><span>LOCAL WORKSPACE</span> Connected to your computer</div></div>`;
  $('#conversation').querySelectorAll('[data-prompt]').forEach(b=>b.onclick=()=>{$('#prompt').value=b.dataset.prompt;$('#prompt').focus();});
  renderChatList();
}
function messageContent(text) {
  return String(text||'').split(/```/).map((p,i)=>i%2?'<pre><code>'+esc(p.replace(/^\w*\n/,''))+'</code></pre>':esc(p)).join('');
}
function renderMessage(m) {
  if(m.role==='tool')return `<article class="message"><details><summary>✓ ${esc(m.name)}</summary><pre>${esc(m.content)}</pre></details></article>`;
  if(!m.content && m.tool_calls)return '';
  return `<article class="message ${esc(m.role)}"><div class="message-label">${m.role==='user'?'YOU':'◈ FLOYDBOT'}${m.partial?' · partial response':''}</div><div class="message-content">${messageContent(m.content)}</div>${(m.attachments||[]).map(a=>`<small class="subtle">▤ ${esc(a.name)}</small>`).join('')}</article>`;
}
async function openChat(id, follow=true) {
  currentChat=id;view('chat');
  const d=await api('chats/'+id);
  $('#bot-select').value=d.chat.bot_id;
  $('#chat-workspace').textContent=d.chat.workspace||state.settings.workspace;
  $('#export-chat').hidden=false;$('#archive-chat').hidden=false;$('#archive-chat').textContent=d.chat.archived?'Restore':'Archive';
  $('#conversation').innerHTML=d.messages.map(renderMessage).join('');
  const run=d.runs[0];
  if(run?.error)$('#conversation').insertAdjacentHTML('beforeend',`<div class="run-error">${esc(run.error)}</div>`);
  if(run && run.status!=='running')$('#conversation').insertAdjacentHTML('beforeend',`<div class="run-status">${esc(run.status)} · ${Math.max(0,(run.finished-run.started)).toFixed(1)}s${run.usage?.output_tokens?' · '+run.usage.output_tokens+' output tokens':''}</div>`);
  activeRun=d.runs.find(r=>r.status==='running')||null;
  $('#send').disabled=!!activeRun;$('#stop').hidden=!activeRun;
  if(activeRun && follow)pollRun(activeRun.id);
  renderChatList();scrollBottom();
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
        if(e.type==='tool_start')pending.querySelector('.live-tools').textContent='↳ '+e.data.name+' · working';
        if(e.type==='tool_result')pending.querySelector('.live-tools').textContent='✓ '+e.data.name;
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
function dialog(html,submit) {$('#editor-content').innerHTML=html;$('#editor').showModal();$('#editor-form').onsubmit=safe(async e=>{e.preventDefault();const b=$('#editor-form button[type=submit]');b.disabled=true;try{await submit(Object.fromEntries(new FormData(e.target)));$('#editor').close();await refresh();view(currentView);}finally{b.disabled=false;}});}
function editProvider(profile={}) {
  dialog(`<h2>${profile.id?'Edit':'Connect'} a model provider</h2><p>Use your own account or a local server. The API address and model name are yours to choose.</p>${field('Connection name','name',profile.name||'')}
  <label class="field">API format<select name="kind"><option value="openai">OpenAI-compatible (OpenAI, xAI, OpenRouter, custom)</option><option value="anthropic">Anthropic</option><option value="ollama">Ollama</option></select></label>
  ${field('API base address','base_url',profile.base_url||'https://api.openai.com/v1','url','OpenAI-compatible addresses usually end in /v1. Ollama uses http://127.0.0.1:11434.')}
  ${field('Model name','model',profile.model||'')}${field('API key','api_key','','password',profile.has_key?'A key is saved. Leave blank to keep it.':'Saved in macOS Keychain. Leave blank for a server that needs no key.')}
  ${field('Or use an environment variable','key_env',profile.key_env||'','text','Example: OPENAI_API_KEY. This takes precedence over a saved key.')}
  <div class="two-col">${field('Request timeout (seconds)','timeout',profile.timeout||180,'number')}${field('Anthropic response token allowance','max_tokens',profile.max_tokens||8192,'number')}</div>`,async d=>{
    const p=await api('providers',{...profile,...d});
    if(!state.settings.provider_id)await api('settings',{provider_id:p.id});
    toast('Provider saved.');
  });
  $('#editor [name=kind]').value=profile.kind||'openai';
  $('#editor [name=kind]').onchange=e=>{
    const k=e.target.value;$('#editor [name=base_url]').value={openai:'https://api.openai.com/v1',anthropic:'https://api.anthropic.com/v1',ollama:'http://127.0.0.1:11434'}[k];
    if(!$('#editor [name=name]').value)$('#editor [name=name]').value={openai:'My API',anthropic:'Anthropic',ollama:'Ollama'}[k];
  };
}
function renderSettings() {
  const c=state.settings.coding||{};
  $('#settings-view').innerHTML=`<div class="page-intro"><div><h1>Make it yours.</h1><p>Your model, your coding platform, your working directory.</p></div><span class="badge">LOCAL SETTINGS</span></div>
  <div class="card"><div class="row end"><div><h2>Model connections</h2><p>Connect any service that speaks OpenAI-compatible, Anthropic, or Ollama APIs.</p></div><button class="primary" id="add-provider">＋ Add provider</button></div><div id="providers">${state.providers.map(p=>`<div class="card"><div class="row end"><div><strong>${esc(p.name)}</strong> ${p.id===state.settings.provider_id?'<span class="badge">DEFAULT</span>':''}<p>${esc(p.model)} · ${esc(p.base_url)}</p></div><div class="row"><button data-models="${p.id}">Find models</button><button data-provider="${p.id}">Edit</button>${p.id!==state.settings.provider_id?`<button data-default="${p.id}">Use by default</button>`:''}</div></div><div id="models-${p.id}"></div></div>`).join('')||'<p>No model connected yet. Add one to start chatting.</p>'}</div></div>
  <form id="preferences"><div class="card"><h2>Your coding platform</h2><p>Coding mode runs the program you choose. Each program keeps its own account and settings. The built-in agent uses the model connection above.</p><label class="field">Default coding platform<select id="coding-select" name="coding_id"><option value="">Choose during setup…</option>${state.coding_platforms.map(p=>`<option value="${p.id}">${esc(p.label)}${p.available?'':' · command not found'}</option>`).join('')}</select></label><div id="coding-fields">${field('Command or full executable path','command',c.command||'')}${textarea('Arguments (JSON array)','args',JSON.stringify(c.args||['{prompt}']),'The {prompt} placeholder is replaced with your request. Arguments are passed directly to the program, without a shell.')}</div></div>
  <div class="card"><h2>Workspace & appearance</h2>${field('Default working directory','workspace',state.settings.workspace)}<label class="field">Appearance<select name="theme"><option value="dark">Dark</option><option value="light">Light</option></select></label><p>Local tools execute your requests directly. Your operating system and selected coding program retain their own permissions.</p><button class="primary" type="submit">Save preferences</button></div></form>`;
  $('#add-provider').onclick=()=>editProvider();
  document.querySelectorAll('[data-provider]').forEach(b=>b.onclick=()=>editProvider(state.providers.find(p=>p.id===b.dataset.provider)));
  document.querySelectorAll('[data-default]').forEach(b=>b.onclick=safe(async()=>{await api('settings',{provider_id:b.dataset.default});await refresh();renderSettings();toast('Default model connection updated.');}));
  document.querySelectorAll('[data-models]').forEach(b=>b.onclick=safe(async()=>{b.disabled=true;try{const d=await api('models',{id:b.dataset.models});const box=document.getElementById('models-'+b.dataset.models);box.innerHTML='<label class="field">Available models<select><option value="">Select a model…</option>'+d.models.map(m=>`<option value="${esc(m.id)}">${esc(m.id)}${m.remote?' · cloud':''}</option>`).join('')+'</select></label>';box.querySelector('select').onchange=safe(async e=>{if(!e.target.value)return;await api('providers',{...state.providers.find(p=>p.id===b.dataset.models),model:e.target.value});await refresh();renderSettings();toast('Model selected.');});}finally{b.disabled=false;}}));
  $('#coding-select').value=c.id||'';$('#preferences [name=theme]').value=state.settings.theme;
  $('#coding-fields').hidden=c.id==='builtin';
  $('#coding-select').onchange=e=>{const p=state.coding_platforms.find(p=>p.id===e.target.value);$('#coding-fields').hidden=p?.id==='builtin';if(p){$('#preferences [name=command]').value=p.command;$('#preferences [name=args]').value=JSON.stringify(p.args);}};
  $('#preferences').onsubmit=safe(async e=>{e.preventDefault();const d=Object.fromEntries(new FormData(e.target));const p=state.coding_platforms.find(p=>p.id===d.coding_id);await api('settings',{workspace:d.workspace,theme:d.theme,coding:p?{id:p.id,label:p.label,command:d.command,args:JSON.parse(d.args)}:{}});await refresh();renderSettings();toast('Preferences saved.');});
}
function renderBots() {
  $('#bots-view').innerHTML=`<div class="page-intro"><div><h1>A bot for the way you work.</h1><p>Give each bot its own instructions and reference material.</p></div><button class="primary" id="add-bot">＋ New bot</button></div>${state.bots.map(b=>`<div class="card"><div class="row end"><h2>◈ ${esc(b.name)}</h2><button data-edit-bot="${b.id}">Edit bot</button></div><p>${esc(b.instructions)}</p><div class="actions"><span class="badge">${b.knowledge?'HAS KNOWLEDGE':'PERSONAL BOT'}</span><button data-talk-bot="${b.id}">Start a conversation ↗</button></div></div>`).join('')}`;
  const edit=b=>dialog(`<h2>${b.id?'Edit':'Create'} a bot</h2>${field('Name','name',b.name||'')}${textarea('Instructions','instructions',b.instructions||'')}${textarea('Knowledge & reference material','knowledge',b.knowledge||'','Included in this bot’s conversations. You can also attach text files to individual messages.')}`,d=>api('bots',{...b,...d}));
  $('#add-bot').onclick=()=>edit({});
  document.querySelectorAll('[data-edit-bot]').forEach(b=>b.onclick=()=>edit(state.bots.find(x=>x.id===b.dataset.editBot)));
  document.querySelectorAll('[data-talk-bot]').forEach(b=>b.onclick=safe(async()=>{const c=await api('chats',{bot_id:b.dataset.talkBot});await refresh();await openChat(c.id);$('#prompt').focus();}));
}
function renderSchedules() {
  $('#schedules-view').innerHTML=`<div class="page-intro"><div><h1>Give the next step a time.</h1><p>Tasks run while FLOYDBOT is open. Results appear as conversations.</p></div><button class="primary" id="add-schedule">＋ Schedule task</button></div>${state.schedules.map(s=>`<div class="card"><div class="row end"><h2>${esc(s.name)}</h2><span class="badge">${s.enabled?'SCHEDULED':'PAUSED / FINISHED'}</span></div><p>${esc(s.prompt)}</p><p>${new Date(s.next_run*1000).toLocaleString()} · ${s.interval_minutes?'Every '+s.interval_minutes+' minutes':'Once'}</p>${s.last_error?`<p class="danger">${esc(s.last_error)}</p>`:''}<div class="actions"><button data-edit-schedule="${s.id}">Edit</button><button data-toggle-schedule="${s.id}">${s.enabled?'Pause':'Enable'}</button></div></div>`).join('')||'<div class="empty">No scheduled tasks yet.</div>'}`;
  const edit=s=>{const local=new Date((s.next_run||Date.now()/1000+3600)*1000);const date=new Date(local-local.getTimezoneOffset()*60000).toISOString().slice(0,16);dialog(`<h2>${s.id?'Edit':'Schedule'} a task</h2>${field('Task name','name',s.name||'')}${textarea('What should Floyd do?','prompt',s.prompt||'')}${field('First run','time',date,'datetime-local')}${field('Repeat every (minutes; 0 runs once)','interval_minutes',s.interval_minutes||0,'number')}<label class="field">Bot<select name="bot_id">${state.bots.map(b=>`<option value="${b.id}">${esc(b.name)}</option>`).join('')}</select></label><p>Uses your default model and workspace. Runs directly, with the same tools as chat.</p>`,d=>api('schedules',{...s,...d,mode:'chat',enabled:true,next_run:new Date(d.time).getTime()/1000}));$('#editor [name=bot_id]').value=s.bot_id||'floyd';};
  $('#add-schedule').onclick=()=>edit({});
  document.querySelectorAll('[data-edit-schedule]').forEach(b=>b.onclick=()=>edit(state.schedules.find(s=>s.id===b.dataset.editSchedule)));
  document.querySelectorAll('[data-toggle-schedule]').forEach(b=>b.onclick=safe(async()=>{const s=state.schedules.find(s=>s.id===b.dataset.toggleSchedule);await api('schedules',{...s,enabled:!s.enabled});await refresh();renderSchedules();}));
}
function renderActivity() {
  const runs=state.runs;const tokens=runs.reduce((n,r)=>n+(r.usage?.input_tokens||0)+(r.usage?.output_tokens||0),0);
  $('#activity-view').innerHTML=`<div class="page-intro"><div><h1>The work, in plain sight.</h1><p>Actual runs and reported token usage. Provider charges stay with your provider.</p></div></div><div class="metric-grid"><div class="metric"><strong>${runs.length}</strong><span>Recent runs</span></div><div class="metric"><strong>${runs.filter(r=>r.status==='complete').length}</strong><span>Completed</span></div><div class="metric"><strong>${tokens.toLocaleString()}</strong><span>Reported tokens</span></div></div>${runs.map(r=>`<div class="card"><div class="row end"><strong>${esc(state.chats.find(c=>c.id===r.chat_id)?.title||'Conversation')}</strong><span class="status-${r.status}">${esc(r.status)}</span></div><p>${esc(r.provider)} ${esc(r.model)} · ${new Date(r.started*1000).toLocaleString()} · ${r.finished?(r.finished-r.started).toFixed(1)+'s':'running'}</p>${r.error?`<p class="danger">${esc(r.error)}</p>`:''}<button data-run-chat="${r.chat_id}">Open conversation ↗</button></div>`).join('')}`;
  document.querySelectorAll('[data-run-chat]').forEach(b=>b.onclick=safe(()=>openChat(b.dataset.runChat)));
}
function renderAttachments() {$('#attachment-list').innerHTML=attachments.map((a,i)=>`<span>${esc(a.name)} <button data-remove="${i}" title="Remove attachment">×</button></span>`).join('');$('#attachment-list').querySelectorAll('button').forEach(b=>b.onclick=()=>{attachments.splice(+b.dataset.remove,1);renderAttachments();});}
document.querySelectorAll('[data-view]').forEach(b=>b.onclick=safe(async()=>{await refresh();view(b.dataset.view);}));
$('#new-chat').onclick=()=>{polling=false;view('chat');welcome();$('#prompt').focus();};
$('#connection-pill').onclick=()=>view('settings');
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
$('#bot-select').onchange=safe(async e=>{if(currentChat)await api('chat-update',{id:currentChat,bot_id:e.target.value});});
$('#archive-chat').onclick=safe(async()=>{const c=state.chats.find(c=>c.id===currentChat);await api('chat-update',{id:currentChat,archived:!c.archived});await refresh();welcome();});
$('#export-chat').onclick=safe(async()=>{const d=await api('chats/'+currentChat);const text='# '+d.chat.title+'\n\n'+d.messages.map(m=>'## '+m.role+'\n\n'+m.content).join('\n\n');const url=URL.createObjectURL(new Blob([text],{type:'text/markdown'}));const a=document.createElement('a');a.href=url;a.download=d.chat.title.replace(/[^a-z0-9 -]/gi,'').slice(0,60)+'.md';a.click();setTimeout(()=>URL.revokeObjectURL(url),1000);});
document.addEventListener('keydown',e=>{if((e.metaKey||e.ctrlKey)&&e.key==='k'){e.preventDefault();$('#new-chat').click();}});
safe(async()=>{await refresh();welcome();const running=state.runs.find(r=>r.status==='running');if(running)await openChat(running.chat_id);}) ();
