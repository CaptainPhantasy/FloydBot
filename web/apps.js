/* Owner-managed app connections. Model selection is independent. */
function renderZapierConnections() {
  const connections=state.zapier||[];
  $('#apps-view').innerHTML=`<div class="page-intro"><div><div class="eyebrow">YOUR APPS, IN THE CONVERSATION</div><h1>Connected apps</h1><p>Let your bots work with the apps you use every day.</p></div><button id="connect-zapier" class="primary">＋ Connect Zapier</button></div>
    <div class="card zapier-intro"><div class="zapier-mark" aria-hidden="true">✳</div><div><h2>Zapier</h2><p>Mail, calendars, documents, projects, and thousands of other apps.</p><div class="app-examples"><span>Gmail</span><span>Google Drive</span><span>Calendar</span><span>GitHub</span><span>Notion</span></div><p class="subtle">Connect your server once. Choose each bot’s connections in its profile. Zapier keeps your app sign-ins.</p><a href="https://mcp.zapier.com/" target="_blank" rel="noopener noreferrer">Open Zapier ↗</a></div></div>
    <div class="zapier-connections">${connections.map(c=>`<article class="card" data-zapier-card="${esc(c.id)}"><div class="zapier-card-heading"><div><h2>${esc(c.name)}</h2><p class="${c.error?'error':'subtle'}">${c.error?esc(c.error):c.enabled?'Connected · '+c.tool_count+' available tools':'Disconnected · settings saved'}</p></div><span class="connection-state ${c.enabled&&!c.error?'connected':''}">${c.error?'Needs attention':c.enabled?'Connected':'Paused'}</span></div><p class="subtle">${esc(c.host)} · Last checked ${new Date(c.checked_at*1000).toLocaleString()}</p><div class="row"><button data-check-zapier="${esc(c.id)}">Refresh tools</button><button data-edit-zapier="${esc(c.id)}">Connection settings</button><button data-toggle-zapier="${esc(c.id)}">${c.enabled?'Disconnect':'Reconnect'}</button><button data-delete-zapier="${esc(c.id)}">Delete…</button></div><details class="zapier-tool-list"><summary>${c.tool_count} available tools</summary><p class="subtle">Some Zapier servers provide discovery tools that find app actions when you ask.</p>${c.actions.map(a=>`<div><strong>${esc(a.title)}</strong><p>${esc(a.description)}</p></div>`).join('')}</details><div class="provider-staff"><span>USED BY</span>${state.bots.filter(b=>c.enabled&&(b.zapier_connection_ids==null||b.zapier_connection_ids.includes(c.id))).map(b=>`<button data-apps-bot="${esc(b.id)}">${botAvatar(b,'avatar-small')}${esc(shortName(b))}</button>`).join('')||'<small>No bots assigned</small>'}</div></article>`).join('')||'<div class="card empty"><h2>Bring your apps along.</h2><p>Connect Zapier to give your bots tools for your existing accounts.</p><button id="first-zapier">Connect Zapier</button></div>'}</div>
    <p class="subtle">Connection checks only discover tools. App actions use your Zapier plan’s task allowance; those charges are separate from model costs. <a href="https://docs.zapier.com/mcp/overview/usage" target="_blank" rel="noopener noreferrer">Zapier usage details ↗</a></p>`;
  $('#connect-zapier').onclick=()=>editZapier();if($('#first-zapier'))$('#first-zapier').onclick=()=>editZapier();
  document.querySelectorAll('[data-edit-zapier]').forEach(el=>el.onclick=()=>editZapier(connections.find(c=>c.id===el.dataset.editZapier)));
  document.querySelectorAll('[data-check-zapier]').forEach(el=>el.onclick=safe(async()=>{el.disabled=true;el.textContent='Checking…';try{await api('zapier-check',{id:el.dataset.checkZapier});await refresh();renderConnectedApps();toast('Zapier connected. Available tools refreshed.');}catch(e){await refresh();renderConnectedApps();throw e;}}));
  document.querySelectorAll('[data-toggle-zapier]').forEach(el=>el.onclick=safe(async()=>{const c=connections.find(c=>c.id===el.dataset.toggleZapier);await api('zapier-toggle',{id:c.id,enabled:!c.enabled});await refresh();renderConnectedApps();toast(c.enabled?'Zapier disconnected. Saved settings retained.':'Zapier reconnected.');}));
  document.querySelectorAll('[data-delete-zapier]').forEach(el=>el.onclick=()=>deleteZapier(connections.find(c=>c.id===el.dataset.deleteZapier)));
  document.querySelectorAll('[data-apps-bot]').forEach(el=>el.onclick=()=>{selectedStaff=el.dataset.appsBot;staffTab='apps';view('bot-detail');});
}

function deleteZapier(connection) {
  dialog(`<h2>Delete ${esc(connection.name)}?</h2><p>This removes the Zapier connection, its saved token from this Mac’s Keychain, and its choices from every bot. Sign-ins managed by Zapier are unchanged. This cannot be undone.</p>`,async()=>{
    await api('zapier-delete',{id:connection.id,confirm:true});
    await refresh();renderConnectedApps();toast('Zapier connection deleted.');
  });
  $('#editor-form [type=submit]').textContent='Delete connection';
  $('#editor-form [type=submit]').classList.add('danger-fill');
}

function editZapier(connection={}) {
  dialog(`<h2>${connection.id?'Zapier connection':'Connect Zapier'}</h2><p>Open your Zapier server’s Settings and copy its connection token or connection URL.</p><a href="https://mcp.zapier.com/" target="_blank" rel="noopener noreferrer">Open Zapier setup ↗</a>
    <label class="field">Connection name<input name="name" required value="${esc(connection.name||'My Zapier')}"></label>
    <label class="field">Connection token<input name="token" type="password" autocomplete="new-password" placeholder="${connection.id?'Leave blank to keep the saved token':'Paste your Zapier token'}"></label>
    <details><summary>Server URL or full connection URL</summary><label class="field">Server URL<input name="server_url" type="password" autocomplete="new-password" placeholder="${connection.id?'Leave blank to keep saved URL':'https://mcp.zapier.com/api/v1/connect'}"></label><p>Use this for a full connection URL containing a token, or an older Zapier server URL.</p></details>
    <p class="subtle">Saved in this Mac’s Keychain. The token is never shown to bots or returned to the page. Connecting checks available tools without running app actions.</p><p id="zapier-save-status" role="status"></p>`,async data=>{
      const button=$('#editor-form [type=submit]');button.disabled=true;button.textContent='Connecting…';$('#zapier-save-status').textContent='Checking Zapier and loading its tools…';
      try{await api('zapier',{...data,...(connection.id?{id:connection.id}:{}),enabled:true});$('#editor-form').reset();await refresh();view('apps');toast('Zapier connected. Your bots can now use its tools.');}
      catch(error){$('#zapier-save-status').textContent=error.message;throw error;}
      finally{button.disabled=false;button.textContent='Connect & save';}
    });
  $('#editor-form [type=submit]').textContent='Connect & save';
}

function renderBotApps(bot) {
  const connections=state.zapier||[];
  $('#profile-content').innerHTML=`<form id="bot-apps" class="card"><h2>Apps for ${esc(shortName(bot))}</h2><p>Choose which connections this bot uses in conversations, delegated work, and routines.</p><label class="login-choice"><input type="checkbox" name="all_connections" ${bot.zapier_connection_ids==null?'checked':''}> Use all my connected Zapier servers</label><div id="bot-app-choices">${connections.map(c=>`<label class="login-choice"><input type="checkbox" name="connection" value="${esc(c.id)}" ${bot.zapier_connection_ids==null||bot.zapier_connection_ids.includes(c.id)?'checked':''}> ${esc(c.name)} <small>${c.enabled?c.tool_count+' tools':'Disconnected'}</small></label>`).join('')||'<p>No Zapier servers connected yet.</p>'}</div><h3>Other connections</h3>${(state.mcp_connections||[]).map(c=>`<label class="login-choice"><input type="checkbox" name="mcp_connection" value="${esc(c.id)}" ${(bot.mcp_connection_ids||[]).includes(c.id)?'checked':''}> ${esc(c.name)} <small>${c.enabled?c.tool_count+' tools':'Paused'}</small></label>`).join('')||'<p>No other connections yet. Add one in Connected apps.</p>'}<div class="row"><button class="primary">Save app choices</button><button type="button" id="manage-bot-apps">Manage connections ↗</button></div><p class="subtle">These choices do not change this bot’s model, provider, or reporting relationship.</p></form>`;
  const form=$('#bot-apps'),toggle=()=>{form.querySelectorAll('[name=connection]').forEach(el=>el.disabled=form.elements.all_connections.checked);};toggle();form.elements.all_connections.onchange=toggle;
  $('#manage-bot-apps').onclick=()=>view('apps');
  form.onsubmit=safe(async e=>{e.preventDefault();const ids=form.elements.all_connections.checked?null:[...form.querySelectorAll('[name=connection]:checked')].map(el=>el.value);await api('bots',{id:bot.id,zapier_connection_ids:ids,mcp_connection_ids:[...form.querySelectorAll('[name=mcp_connection]:checked')].map(el=>el.value)});await refresh();renderBotApps(state.bots.find(b=>b.id===bot.id));toast('App choices saved.');});
}
