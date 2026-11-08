async function renderBotMind(b) {
  const content = $('#profile-content');
  content.innerHTML = '<p>Loading saved notes…</p>';
  try {
    const data = await api('bot-context?id=' + encodeURIComponent(b.id));
    const job = (state.heartbeats || []).find(j => j.id === b.id) || {};
    if (staffTab !== 'mind' || selectedStaff !== b.id) return;
    const labels = {
      identity: ['Identity', 'Name, role and background.'],
      soul: ['Soul', 'Personality, values and voice.'],
      user: ['About you', 'Preferences and context the bot should remember.'],
      tools: ['Tool notes', 'How to use your setup.'],
      bootstrap: ['First-run setup', 'Read until the first successful run. Editing this restarts setup.'],
      boot: ['Startup routine', 'Read on the first run after the service restarts.'],
      heartbeat: ['Recurring work', 'What to check and continue while you are away.'],
      memory: ['Memory', 'Durable notes shared across this bot’s conversations.']
    };
    content.innerHTML = '<div class="mind-layout"><form id="bot-mind-form" class="card"><h2>What makes ' + esc(shortName(b)) + ' tick.</h2><p>Edit any layer. Each bot keeps its own notes and skills.</p>' +
      Object.entries(labels).map(([key, [title, hint]]) => '<details class="prompt-layer"><summary>' + title + '<small>' + hint + '</small></summary>' + textarea(title, key, data.layers[key] || '') + '</details>').join('') +
      '<details class="prompt-layer"><summary>Skill folders<small>Skills are read when needed.</small></summary>' + textarea('Skill folder paths, one per line', 'skill_paths', (b.skill_paths || []).join('\n')) + '<p>' + data.skills.length + ' skills found.</p><small>Saved in ' + esc(data.directory) + '</small></details><button class="primary">Save mind & memory</button></form>' +
      '<form id="bot-routine-form" class="card routine-controls"><h2>Work while you’re away.</h2><label class="login-choice"><input type="checkbox" name="enabled" ' + (job.enabled ? 'checked' : '') + '> Continuous work</label><p>Runs with this page closed, while your Mac is awake and connected. Uses the model you selected.</p><label class="field">Check every (minutes)<input type="number" name="interval_minutes" min="0.01" step="any" value="' + (job.interval_minutes || 30) + '"></label>' +
      field('Workspace (blank uses your default)', 'workspace', job.workspace || '') +
      '<div class="row"><button class="primary">Save routine</button><button type="button" id="check-now">Check now</button><button type="button" id="pause-routine">Pause</button></div><p role="status">' +
      (job.enabled ? 'On · next check ' + new Date(job.next_run * 1000).toLocaleString() : 'Continuous work is off.') + '</p>' +
      (job.last_error ? '<p class="error">' + esc(job.last_error) + '</p>' : '') +
      (job.last_chat_id ? '<button type="button" data-open-chat="' + esc(job.last_chat_id) + '">View last check-in ↗</button>' : '') + '</form></div>';
    $('#bot-mind-form').onsubmit = safe(async e => {
      e.preventDefault();
      const form = Object.fromEntries(new FormData(e.target)), skill_paths = form.skill_paths;
      delete form.skill_paths;
      // Only changed layers are saved, so editing memory does not rerun bootstrap.
      const changed = Object.fromEntries(Object.entries(form).filter(([k,v]) => v !== data.layers[k]));
      await api('bot-context', {id: b.id, layers: changed, skill_paths});
      await refresh(); toast('Mind and memory saved.'); renderBotMind(state.bots.find(x => x.id === b.id));
    });
    $('#bot-routine-form').onsubmit = safe(async e => {
      e.preventDefault();
      const d = Object.fromEntries(new FormData(e.target));
      await api('autonomy', {bot_id: b.id, ...d, enabled: e.target.elements.enabled.checked});
      await refresh(); renderBotMind(b); toast('Routine saved.');
    });
    $('#pause-routine').onclick = safe(async () => {
      await api('autonomy', {bot_id: b.id, enabled: false});
      await refresh(); renderBotMind(b); toast('Continuous work paused.');
    });
    $('#check-now').onclick = safe(async () => {
      const run = await api('heartbeat-run', {bot_id: b.id});
      if (run.waiting) { toast('This bot is already working.'); return; }
      await refresh(); await openChat(run.chat_id);
    });
    bindStaffActions(content);
  } catch(e) { content.textContent = e.message; }
}
