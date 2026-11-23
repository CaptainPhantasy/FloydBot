/* Standard connections use the same controls in both presentations. */
function renderConnectedApps() {
  renderZapierConnections();
  const intro=$('#apps-view .page-intro');
  intro.insertAdjacentHTML('beforeend','<div class="row"><button id="browse-skills">Skills library</button><button id="browse-plugins">Browse plugins</button><button id="import-bundle">Import plugin bundle</button><button id="add-mcp" class="primary">＋ Add connection</button></div>');
  $('#browse-skills').onclick=()=>browseSkills();
  $('#add-mcp').onclick=()=>editConnection();
  $('#browse-plugins').onclick=()=>browsePlugins();
  $('#import-bundle').onclick=safe(()=>pickMacPath({title:'Choose an MCP plugin bundle (.mcpb)',kind:'file',onChoose:path=>setupPluginPackage({name:'Local bundle',title:'Plugin bundle'},{registryType:'mcpb',identifier:path})}));
  const records=state.mcp_connections||[];
  $('#apps-view').insertAdjacentHTML('beforeend',`<h2>Other connections</h2><p>Connect a service or a tool on your Mac. Choose which bots use it.</p><div class="zapier-connections">${records.map(c=>`<article class="card"><div class="zapier-card-heading"><h3>${esc(c.name)}</h3><span class="connection-state ${c.enabled&&!c.error?'connected':''}">${c.error?'Needs attention':c.enabled?'Connected':'Paused'}</span></div><p>${esc(c.error||`${c.tool_count} tools · ${c.resource_count} resources · ${c.prompt_count} prompts`)}</p><p class="subtle">${esc(c.host)}</p><div class="row"><button data-mcp-edit="${esc(c.id)}">Settings</button><button data-mcp-check="${esc(c.id)}">Refresh</button><button data-mcp-toggle="${esc(c.id)}">${c.enabled?'Pause':'Resume'}</button><button data-mcp-assign="${esc(c.id)}">Choose bots</button><button data-mcp-delete="${esc(c.id)}">Delete…</button></div><details><summary>Available tools</summary>${c.actions.map(a=>`<p><strong>${esc(a.title)}</strong><br>${esc(a.description)}</p>`).join('')||'<p>This connection provides resources or prompts instead of tools.</p>'}</details><div class="provider-staff"><span>USED BY</span>${state.bots.filter(b=>(b.mcp_connection_ids||[]).includes(c.id)).map(b=>`<button data-mcp-bot="${esc(b.id)}">${botAvatar(b,'avatar-small')}${esc(shortName(b))}</button>`).join('')||'<span>No bots selected. Choose bots to start using this connection.</span>'}</div></article>`).join('')||'<div class="card"><p>Add a connection or browse the public library to get started.</p></div>'}</div>`);
  renderInstalledSkills();
  const record=id=>records.find(c=>c.id===id);
  document.querySelectorAll('[data-mcp-edit]').forEach(b=>b.onclick=()=>editConnection(record(b.dataset.mcpEdit)));
  document.querySelectorAll('[data-mcp-check]').forEach(b=>b.onclick=safe(async()=>{b.disabled=true;b.textContent='Checking…';try{await api('mcp-check',{id:b.dataset.mcpCheck});}finally{await refresh();renderConnectedApps();}}));
  document.querySelectorAll('[data-mcp-toggle]').forEach(b=>b.onclick=safe(async()=>{const c=record(b.dataset.mcpToggle);await api('mcp-toggle',{id:c.id,enabled:!c.enabled});await refresh();renderConnectedApps();}));
  document.querySelectorAll('[data-mcp-assign]').forEach(b=>b.onclick=()=>assignConnection(record(b.dataset.mcpAssign)));
  document.querySelectorAll('[data-mcp-delete]').forEach(b=>b.onclick=()=>deleteConnection(record(b.dataset.mcpDelete)));
  document.querySelectorAll('[data-mcp-bot]').forEach(b=>b.onclick=()=>{selectedStaff=b.dataset.mcpBot;staffTab='apps';view('bot-detail');});
}

function deleteConnection(connection) {
  dialog(`<h2>Delete ${esc(connection.name)}?</h2><p>This removes the connection, its saved sign-in from this Mac’s Keychain, and its choices from every bot. Tools that depend on it will stop working. This cannot be undone.</p>`,async()=>{
    await api('mcp-connection-delete',{id:connection.id,confirm:true});
    await refresh();renderConnectedApps();toast('Connection deleted.');
  });
  $('#editor-form [type=submit]').textContent='Delete connection';
  $('#editor-form [type=submit]').classList.add('danger-fill');
}

function assignConnection(connection) {
  dialog(`<h2>Bots using ${esc(connection.name)}</h2><p>Selected bots can use this connection in chats, team tasks, and routines.</p>${state.bots.map(b=>`<label class="login-choice"><input name="bot" type="checkbox" value="${esc(b.id)}" ${(b.mcp_connection_ids||[]).includes(connection.id)?'checked':''}> ${esc(b.name)}</label>`).join('')}`,async()=>{
    const selected=[...$('#editor-form').querySelectorAll('[name=bot]:checked')].map(b=>b.value);
    for(const b of state.bots){const before=b.mcp_connection_ids||[],after=before.filter(id=>id!==connection.id);if(selected.includes(b.id))after.push(connection.id);if(JSON.stringify(before)!==JSON.stringify(after))await api('bots',{id:b.id,mcp_connection_ids:after});}
    toast('Bot choices saved.');
  });
  $('#editor-form [type=submit]').textContent='Save bot choices';
}

function editConnection(connection={}, seed={}) {
  const transport=seed.transport||connection.transport||'http';
  const changed=new Set();
  dialog(`<h2>${connection.id?'Connection settings':'Add connection'}</h2><p>Use the address or setup instructions supplied by the tool’s publisher.</p>${field('Name','name',connection.name||seed.name||'')}
    <label class="field">Connection type<select name="transport"><option value="http">Remote server</option><option value="stdio">Program on this Mac</option><option value="sse">Older remote server (SSE)</option></select></label>
    <div id="mcp-remote"><label class="field">Sign-in method<select name="authentication"><option value="key">Access key or no sign-in</option><option value="oauth">Sign in with the service</option></select></label><label class="field">Server address<input name="url" type="password" autocomplete="new-password" placeholder="${connection.id?'Leave blank to keep saved address':'https://example.com/mcp'}" value="${esc(seed.url||'')}"></label><label class="field">Access key, if required<input name="token" type="password" autocomplete="new-password" placeholder="${connection.id?'Leave blank to keep saved key':'Paste the key from this service'}"></label></div>
    <div id="mcp-local">${field('Program','command',seed.command||'')}<button type="button" id="mcp-browse-program">Browse programs</button>${textarea('Arguments (JSON list)','args',JSON.stringify(seed.args||[]))}${textarea('Environment variables (JSON object)','env',JSON.stringify(seed.env||{},null,2))}${field('Working folder, optional','cwd',seed.cwd||'')}</div>
    <details><summary>Import setup or add request headers</summary><p>Paste the connection’s JSON setup from its publisher.</p>${textarea('JSON setup','setup','')}<button type="button" id="mcp-import-json">Use this setup</button>${textarea('Request headers (JSON object)','headers','{}')}</details><p id="mcp-save-status" role="status">Connection details are saved in this Mac’s Keychain.</p>`,async data=>{
      const status=$('#mcp-save-status'),button=$('#editor-form [type=submit]');button.textContent='Connecting…';status.textContent='Loading the connection’s available tools…';
      const payload={...data,...(connection.id?{id:connection.id}:{}),source:seed.source||connection.source||{}};
      if(connection.id)for(const key of ['args','env','headers'])if(!changed.has(key))delete payload[key];
      if(connection.id)for(const key of ['url','command','cwd'])if(!payload[key])delete payload[key];
      delete payload.setup;
      try{const result=payload.authentication==='oauth'?await signInConnection(payload,status):await api('mcp-connection',payload);toast(`${result.name} connected. Choose bots to use it.`);}
      catch(e){status.textContent=e.message;throw e;}finally{button.textContent='Connect & save';}
    });
  const form=$('#editor-form'),toggle=()=>{$('#mcp-remote').hidden=form.elements.transport.value==='stdio';$('#mcp-local').hidden=form.elements.transport.value!=='stdio';};
  form.addEventListener('input',e=>changed.add(e.target.name));
  form.elements.authentication.value=connection.authentication||seed.authentication||'key';
  form.elements.transport.value=transport;form.elements.transport.onchange=toggle;toggle();
  $('#mcp-browse-program').onclick=safe(async()=>{await pickMacPath({title:'Choose the connection’s program',kind:'executable',start:'/opt/homebrew/bin',onChoose:path=>{form.elements.command.value=path;}});});
  $('#mcp-import-json').onclick=safe(()=>{const parsed=JSON.parse(form.elements.setup.value);const c=parsed.mcpServers?Object.values(parsed.mcpServers)[0]:parsed;if(!c)throw Error('No connection found in that setup.');for(const key of ['command','cwd','url'])if(c[key]){form.elements[key].value=c[key];changed.add(key);}for(const key of ['args','env','headers'])if(c[key]){form.elements[key].value=JSON.stringify(c[key],null,2);changed.add(key);}form.elements.transport.value=c.command?'stdio':c.type==='sse'?'sse':'http';toggle();toast('Setup loaded. Check the details, then connect.');});
  $('#editor-form [type=submit]').textContent='Connect & save';
}

function browsePlugins() {
  dialog(`<h2>Plugin library</h2><p>Find tools in the public MCP Registry. Add one, then choose the bots that use it.</p><div class="row"><label class="field">Search tools<input id="plugin-search" placeholder="Files, calendar, search…"></label><button type="button" id="plugin-find">Search</button></div><div id="plugin-results" role="status"></div><button type="button" id="plugin-more" hidden>Load more</button>`,async()=>{});
  $('#editor-form [type=submit]').hidden=true;
  let cursor='',entries=[];
  const load=safe(async(more=false)=>{const out=$('#plugin-results');if(!more){entries=[];out.textContent='Finding tools…';}$('#plugin-find').disabled=true;
    try{const data=await api('plugin-catalog?search='+encodeURIComponent($('#plugin-search').value)+'&cursor='+encodeURIComponent(more?cursor:''));entries.push(...data.servers.map(x=>x.server));cursor=data.metadata?.nextCursor||'';
      out.innerHTML=entries.map((s,i)=>`<article class="card"><h3>${esc(s.title||s.name)}</h3><p>${esc(s.description)}</p><p class="subtle">${esc(s.name)} · ${esc(s.version)}</p>${s.websiteUrl||s.repository?.url?`<a href="${esc(s.websiteUrl||s.repository.url)}" target="_blank" rel="noopener noreferrer">Publisher & setup instructions ↗</a>`:''}<div class="row">${(s.remotes||[]).map((r,j)=>`<button type="button" data-plugin-remote="${i}:${j}">Connect remote server</button>`).join('')}${(s.packages||[]).map((p,j)=>`<button type="button" data-plugin-package="${i}:${j}">Set up ${esc(p.registryType)} package</button>`).join('')}</div></article>`).join('')||'<p>No tools found. Try another search or add the connection directly.</p>';
      $('#plugin-more').hidden=!cursor;
      out.querySelectorAll('[data-plugin-remote]').forEach(b=>b.onclick=()=>{const[i,j]=b.dataset.pluginRemote.split(':').map(Number),s=entries[i],r=s.remotes[j];$('#editor').close();setupPluginRemote(s,r);});
      out.querySelectorAll('[data-plugin-package]').forEach(b=>b.onclick=safe(async()=>{const[i,j]=b.dataset.pluginPackage.split(':').map(Number);$('#editor').close();await setupPluginPackage(entries[i],entries[i].packages[j]);}));
    }finally{$('#plugin-find').disabled=false;}
  });
  $('#plugin-find').onclick=()=>load();$('#plugin-search').onkeydown=e=>{if(e.key==='Enter'){e.preventDefault();load();}};$('#plugin-more').onclick=()=>load(true);
}

function setupPluginRemote(server,remote){
  const variables=Object.entries(remote.variables||{}),headers=remote.headers||[];
  if(!variables.length&&!headers.length){editConnection({}, {name:server.title||server.name,transport:remote.type==='sse'?'sse':'http',url:remote.url,source:{name:server.name,version:server.version}});return;}
  dialog(`<h2>Connect ${esc(server.title||server.name)}</h2><p>${esc(server.description||'')}</p>${field('Connection name','name',server.title||server.name)}${variables.map(([name,v],i)=>`<label class="field">${esc(v.description||name)}<input name="variable_${i}" value="${esc(v.default||'')}" ${v.isRequired?'required':''}></label>`).join('')}${headers.map((v,i)=>`<label class="field">${esc(v.description||v.name)}<input name="header_${i}" type="${v.isSecret?'password':'text'}" value="${esc(v.default||'')}" ${v.isRequired?'required':''} autocomplete="off"></label>`).join('')}<label class="field">Sign-in method<select name="authentication"><option value="key">Access key or no sign-in</option><option value="oauth">Sign in with the service</option></select></label><p id="remote-status" role="status"></p>`,async data=>{
    let url=remote.url;variables.forEach(([name],i)=>{url=url.replaceAll('{'+name+'}',encodeURIComponent(data['variable_'+i]));});
    const payload={name:data.name,transport:remote.type==='sse'?'sse':'http',url,headers:Object.fromEntries(headers.filter((v,i)=>data['header_'+i]).map(v=>[v.name,data['header_'+headers.indexOf(v)]])),authentication:data.authentication,source:{name:server.name,version:server.version}};
    const status=$('#remote-status');status.textContent='Connecting…';try{const result=data.authentication==='oauth'?await signInConnection(payload,status):await api('mcp-connection',payload);toast(result.name+' connected. Choose bots to use it.');}catch(e){status.textContent=e.message;throw e;}
  });$('#editor-form [type=submit]').textContent='Connect & save';
}

async function setupPluginPackage(server,pkg) {
  let prepared=null;
  if(pkg.registryType==='mcpb'){
    toast('Opening plugin bundle…');prepared=await api('plugin-prepare',{package:pkg});
    server={...server,title:prepared.manifest.display_name||prepared.manifest.name,description:prepared.manifest.description};
  }
  const argumentsList=[...(pkg.runtimeArguments||[]),...(pkg.packageArguments||[])];
  const variables=pkg.environmentVariables||[],settings=Object.entries(prepared?.manifest.user_config||{});
  dialog(`<h2>Set up ${esc(server.title||server.name)}</h2><p>${esc(server.description||'')}</p>${field('Connection name','name',server.title||server.name)}${argumentsList.map((a,i)=>a.value?`<p>${esc(a.description||a.name||a.value)}</p>${Object.entries(a.variables||{}).map(([key,v],j)=>`<label class="field">${esc(v.description||key)}<input name="argvar_${i}_${j}" value="${esc(v.default||'')}" ${v.isRequired?'required':''}></label>${v.format==='filepath'?`<button type="button" data-plugin-folder="argvar_${i}_${j}">Choose folder on this Mac</button>`:''}`).join('')}`:`<label class="field">${esc(a.name||a.valueHint||'Setting')}${a.isRepeated?`<textarea name="arg_${i}" ${a.isRequired?'required':''}>${esc(a.default||'')}</textarea><small>One value per line.</small>`:`<input name="arg_${i}" value="${esc(a.default||'')}" ${a.isRequired?'required':''}>`}<small>${esc(a.description||'')}</small></label>${/director|folder|path/i.test(a.name||a.valueHint||'')?`<button type="button" data-plugin-folder="arg_${i}">Choose folder on this Mac</button>`:''}`).join('')}${variables.map((v,i)=>`<label class="field">${esc(v.name)}<input name="env_${i}" type="${v.isSecret?'password':'text'}" value="${esc(v.default||'')}" ${v.isRequired?'required':''} autocomplete="off"><small>${esc(v.description||'')}</small></label>`).join('')}${settings.map(([key,v],i)=>`<label class="field">${esc(v.title||key)}${v.type==='boolean'?`<input type="checkbox" name="setting_${i}" ${v.default?'checked':''}>`:v.multiple?`<textarea name="setting_${i}" ${v.required?'required':''}>${esc((Array.isArray(v.default)?v.default:[v.default||'']).join('\n'))}</textarea>`:`<input name="setting_${i}" type="${v.sensitive?'password':v.type==='number'?'number':'text'}" value="${esc(v.default??'')}" ${v.required?'required':''}>`}<small>${esc(v.description||'')}${v.multiple?' One item per line.':''}</small></label>${['directory','file'].includes(v.type)?`<button type="button" data-plugin-folder="setting_${i}" data-kind="${v.type==='directory'?'folder':'file'}" ${v.multiple?'data-multiple="true"':''}>Choose ${v.type==='directory'?'folder':'file'} on this Mac</button>`:''}`).join('')}<p class="subtle">${esc(pkg.identifier)} · ${esc(pkg.version||prepared?.manifest.version||'latest')}</p><p id="package-status" role="status">This plugin runs when a bot uses it and closes when the work finishes.</p>`,async data=>{
    const environment=Object.fromEntries(variables.filter((v,i)=>data['env_'+i]).map(v=>[v.name,data['env_'+variables.indexOf(v)]]));
    const user_config=Object.fromEntries(settings.map(([key,v],i)=>[key,v.type==='boolean'?$('#editor-form').elements['setting_'+i].checked:data['setting_'+i]]));
    const status=$('#package-status'),button=$('#editor-form [type=submit]');button.textContent='Connecting…';status.textContent='Installing the publisher’s package and loading its tools…';
    try{const result=await api('plugin-connect',{name:data.name,server,package:pkg,arguments:argumentsList.map((a,i)=>a.value??data['arg_'+i]??a.default??''),environment,user_config,argument_variables:Object.fromEntries(argumentsList.map((a,i)=>[String(i),Object.fromEntries(Object.entries(a.variables||{}).map(([key,v],j)=>[key,data['argvar_'+i+'_'+j]??v.default??'']))])),prepared:prepared?.directory});toast(result.name+' connected. Choose bots to use it.');}
    catch(e){status.textContent=e.message;throw e;}finally{button.textContent='Connect & save';}
  });
  document.querySelectorAll('[data-plugin-folder]').forEach(b=>b.onclick=safe(()=>pickMacPath({title:'Choose a '+(b.dataset.kind||'folder')+' for this connection',kind:b.dataset.kind||'folder',onChoose:path=>{const input=$('#editor-form').elements[b.dataset.pluginFolder];input.value=b.dataset.multiple&&input.value?input.value+'\n'+path:path;}})));
  $('#editor-form [type=submit]').textContent='Connect & save';
}

async function signInConnection(payload,status){
  let flow=await api('mcp-oauth-start',payload),cancelled=false,shown='';
  const editor=$('#editor'),stop=()=>{cancelled=true;api('mcp-oauth-cancel',{id:flow.id}).catch(()=>{});};
  editor.addEventListener('close',stop,{once:true});
  try{
    while(!cancelled){
      if(flow.status==='error')throw Error(flow.error);
      if(flow.status==='complete')return flow.connection;
      if(flow.authorization_url&&shown!==flow.authorization_url){
        shown=flow.authorization_url;status.replaceChildren();
        const text=document.createElement('p');text.textContent='Sign in with this service, then return here. FloydBot will finish connecting.';
        const link=document.createElement('a');link.href=flow.authorization_url;link.target='_blank';link.rel='noopener noreferrer';link.className='primary';link.textContent='Open service sign-in ↗';status.append(text,link);
      }else if(!flow.authorization_url)status.textContent='Preparing service sign-in…';
      await new Promise(r=>setTimeout(r,700));
      flow=await api('mcp-oauth-status?id='+encodeURIComponent(flow.id));
    }
    throw Error('Sign-in cancelled.');
  }finally{editor.removeEventListener('close',stop);if(flow.status!=='complete'&&!cancelled)stop();}
}
