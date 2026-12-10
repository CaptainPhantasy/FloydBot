/* Canonical Markdown files, with unsaved drafts retained while switching files or views. */
const promptDrafts = new Map();
let selectedPromptFile = 'bot:agent';
const promptHints = {
  agent:'Mission and bot-specific operating rules.', instructions:'Instructions for how this bot works.',
  identity:'Name, role, and background.', soul:'Personality, values, and voice.',
  user:'What this bot should know about you.', tools:'Notes about using tools and your setup.',
  bootstrap:'Used until this bot completes its first successful run. Editing it starts setup again.',
  boot:'Used on this bot’s first run after the service starts.', heartbeat:'The task for recurring check-ins.',
  memory:'Durable notes read into the bot’s working context.', rules:'Your shared operating instructions.'
};
async function renderBotMind(b) {
  const content = $('#profile-content'), scrollTop = $('#bot-detail-view').scrollTop;
  content.innerHTML = '<p>Loading Markdown files…</p>';
  try {
    const data = await api('bot-context?id=' + encodeURIComponent(b.id));
    if (staffTab !== 'mind' || selectedStaff !== b.id) return;
    const keyFor = f => (f.scope === 'shared' ? 'shared' : b.id) + ':' + f.key;
    const savedFor = f => (f.scope === 'shared' ? data.shared_layers : data.layers)[f.key] || '';
    const chosen = () => data.files.find(f => f.scope + ':' + f.key === selectedPromptFile) || data.files[0];
    content.innerHTML = `<div class="prompt-workspace"><div class="prompt-intro"><div><h2>Prompt files</h2><p>Real Markdown files, used by the bot. Shared files apply to every bot.</p></div><label class="field">Bot<select id="prompt-bot">${state.bots.map(x=>`<option value="${esc(x.id)}">${esc(x.name)}</option>`).join('')}</select></label></div><div class="prompt-files-layout"><aside class="prompt-file-list" aria-label="Markdown files"><h3>This bot</h3><div id="bot-file-buttons"></div><h3>Shared by every bot</h3><div id="shared-file-buttons"></div></aside><form id="prompt-file-form" class="prompt-file-editor"><div class="prompt-editor-heading"><div><h3 id="prompt-filename"></h3><p id="prompt-file-purpose"></p></div><button class="primary" id="save-prompt-files">Save changes</button></div><p id="prompt-file-timing" class="subtle"></p><label class="field prompt-markdown-label"><span id="prompt-editor-label">Markdown</span><textarea id="prompt-markdown" spellcheck="false" aria-label="Markdown file contents"></textarea></label><p id="prompt-save-status" role="status"></p><p id="prompt-run-status"></p><details class="prompt-file-location"><summary>File on this Mac</summary><code id="prompt-file-path"></code></details></form></div><div class="prompt-support"><details class="card"><summary>Instructions for a new conversation</summary><p>Always-loaded files are held steady for that conversation. Saved edits apply to new conversations; memory, startup, and check-in files follow their shown timing.</p><pre>${esc(data.preview)}</pre></details>${data.last_run?`<details class="card"><summary>Instructions used by the last run · ${esc(data.last_run.status)}</summary><button type="button" data-open-chat="${esc(data.last_run.chat_id)}">Open that conversation ↗</button><pre>${esc((data.last_run.system_prompt||'')+'\n\n'+(data.last_run.working_context||'')+'\n\nTask:\n'+(data.last_run.task_prompt||''))}</pre></details>`:''}<form id="prompt-skills" class="card"><h3>Skills</h3><button type="button" id="bot-skill-library">Choose from library</button><p>${data.skills.length} skills found. Only their descriptions are listed; full skills are read when needed.</p>${textarea('Folder paths, one per line','skill_paths',(b.skill_paths||[]).join('\n'))}<button class="primary">Save skill folders</button></form></div></div>`;
    const botChoice=$('#prompt-bot');botChoice.value=b.id;botChoice.onchange=()=>{selectedStaff=botChoice.value;renderStaffDetail();};
    const draw=()=>{
      for(const scope of ['bot','shared']){
        $('#'+(scope==='bot'?'bot':'shared')+'-file-buttons').innerHTML=data.files.filter(f=>f.scope===scope).map(f=>`<button type="button" data-prompt-file="${f.scope}:${f.key}" aria-pressed="${f.scope+':'+f.key===selectedPromptFile}"><strong>${esc(f.filename)}${promptDrafts.has(keyFor(f))?' •':''}</strong><small>${esc(scope==='shared'&&f.key==='user'?'About you · shared':scope==='shared'&&f.key==='tools'?'Environment & tools · shared':promptHints[f.key])}</small></button>`).join('');
      }
      document.querySelectorAll('[data-prompt-file]').forEach(button=>button.onclick=()=>{selectedPromptFile=button.dataset.promptFile;draw();if(matchMedia('(max-width:800px)').matches)$('#prompt-file-form').scrollIntoView({block:'start'});});
      const f=chosen();
      $('#prompt-filename').textContent=(f.scope==='shared'?'global/':'')+f.filename;
      $('#prompt-file-purpose').textContent=f.scope==='shared'?'Edit once. Every bot inherits this file.':promptHints[f.key];
      $('#prompt-file-timing').textContent='Used: '+f.timing+'.';
      $('#prompt-editor-label').textContent=f.filename+' · Markdown';
      $('#prompt-markdown').value=promptDrafts.get(keyFor(f))??savedFor(f);
      $('#prompt-file-path').textContent=f.path;
      $('#prompt-save-status').textContent=promptDrafts.has(keyFor(f))?'Unsaved changes':'Saved on your Mac';
      const last=data.last_run,used=last?.prompt_files.find(x=>x.scope===f.scope&&x.key===f.key);
      $('#prompt-run-status').textContent=!last?'No recorded run yet. Start a conversation to use these files.':!used?.included?'Not included in the last run. Timing: '+f.timing+'.':used.sha256!==f.sha256?'The last run used an older version. This saved version is ready for a new conversation.':last.status==='complete'?'The last completed run used this saved version.':'This version was prepared for the last run ('+last.status+').';
    };
    if(!data.files.some(f=>f.scope+':'+f.key===selectedPromptFile))selectedPromptFile='bot:agent';
    draw();
    $('#prompt-markdown').oninput=e=>{const f=chosen();if(e.target.value===savedFor(f))promptDrafts.delete(keyFor(f));else promptDrafts.set(keyFor(f),e.target.value);$('#prompt-save-status').textContent=promptDrafts.has(keyFor(f))?'Unsaved changes':'Saved on your Mac';const button=document.querySelector('[data-prompt-file="'+f.scope+':'+f.key+'"] strong');button.textContent=f.filename+(promptDrafts.has(keyFor(f))?' •':'');};
    $('#prompt-file-form').onsubmit=safe(async e=>{
      e.preventDefault();const layers={},shared_layers={};
      for(const f of data.files)if(promptDrafts.has(keyFor(f)))(f.scope==='shared'?shared_layers:layers)[f.key]=promptDrafts.get(keyFor(f));
      const result=await api('bot-context',{id:b.id,layers,shared_layers});
      for(const f of data.files){const sent=(f.scope==='shared'?shared_layers:layers)[f.key];if(sent===undefined)continue;if((f.scope==='shared'?result.shared_layers:result.layers)[f.key]!==sent)throw new Error(f.filename+' did not save. Your draft is retained.');if(promptDrafts.get(keyFor(f))===sent)promptDrafts.delete(keyFor(f));}
      await refresh();toast('Prompt files saved. New conversations use the updated instructions.');await renderBotMind(state.bots.find(x=>x.id===b.id));if(matchMedia('(max-width:800px)').matches)$('#prompt-file-form').scrollIntoView({block:'start'});
    });
    $('#bot-skill-library').onclick=()=>browseSkills(b);
    $('#prompt-skills').onsubmit=safe(async e=>{e.preventDefault();await api('bot-context',{id:b.id,skill_paths:e.target.elements.skill_paths.value});await refresh();toast('Skill folders saved.');renderBotMind(state.bots.find(x=>x.id===b.id));});
    bindStaffActions(content);
    $('#bot-detail-view').scrollTop=scrollTop;
  } catch(e) {content.textContent=e.message;}
}

async function renderBotRoutine(b) {
 const content=$('#profile-content'),job=(state.heartbeats||[]).find(j=>j.id===b.id)||{};
 content.innerHTML = '<form id="bot-routine-form" class="card routine-controls"><h2>Work while you’re away.</h2><label class="login-choice"><input type="checkbox" name="enabled" ' + (job.enabled ? 'checked' : '') + '> Continuous work</label><p>Runs with this page closed, while your Mac is awake and connected. Uses the model you selected.</p><label class="field">Check every (minutes)<input type="number" name="interval_minutes" min="0.01" step="any" value="' + (job.interval_minutes || 30) + '"></label>' +
      field('Workspace (blank uses your default)', 'workspace', job.workspace || '') +
      '<div class="row"><button class="primary">Save routine</button><button type="button" id="check-now">Check now</button><button type="button" id="pause-routine">Pause</button></div><p role="status">' +
      (job.enabled ? 'On · next check ' + new Date(job.next_run * 1000).toLocaleString() : 'Continuous work is off.') + '</p>' +
      (job.last_error ? '<p class="error">' + esc(job.last_error) + '</p>' : '') +
      (job.last_chat_id ? '<button type="button" data-open-chat="' + esc(job.last_chat_id) + '">View last check-in ↗</button>' : '') + '</form>';

 content.insertAdjacentHTML('afterbegin','<div class="card"><h2>Recurring work</h2><p>HEARTBEAT.md contains this bot’s check-in task.</p><button id="edit-heartbeat-file">Edit HEARTBEAT.md ↗</button></div>');
 $('#edit-heartbeat-file').onclick=()=>{selectedPromptFile='bot:heartbeat';staffTab='mind';renderStaffDetail();};
    $('#bot-routine-form').onsubmit = safe(async e => {
      e.preventDefault();
      const d = Object.fromEntries(new FormData(e.target));
      await api('autonomy', {bot_id: b.id, ...d, enabled: e.target.elements.enabled.checked});
      await refresh(); renderBotRoutine(b); toast('Routine saved.');
    });
    $('#pause-routine').onclick = safe(async () => {
      await api('autonomy', {bot_id: b.id, enabled: false});
      await refresh(); renderBotRoutine(b); toast('Continuous work paused.');
    });
    $('#check-now').onclick = safe(async () => {
      const run = await api('heartbeat-run', {bot_id: b.id});
      if (run.waiting) { toast('This bot is already working.'); return; }
      await refresh(); await openChat(run.chat_id);
    });

 bindStaffActions(content);
}
