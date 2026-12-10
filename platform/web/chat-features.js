/* Chat features on each bot's screen (2026-11-30): model switch, versions, reply cost, feedback,
   local sharing, voice hooks for an owner-connected voice MCP, search, pins, renaming,
   the command palette and keyboard shortcuts. Loaded after core.js. */
const isMac = /Mac|iPhone|iPad/.test(navigator.platform || navigator.userAgent || '');
const modKey = isMac ? '⌘' : 'Ctrl';
const voiceCache = new Map();
const cssq = value => (window.CSS?.escape ? window.CSS.escape(value) : String(value).replace(/["\\\]\[]/g, '\\$&'));
let mediaRecorder = null, recordedChunks = [];
function pendingFor(botId) {
  const p = window.pendingModel;
  return p && botId && p.bot_id === botId ? {provider_id:p.provider_id, model:p.model} : null;
}

/* ---------- Header: the bot, and its model as a switch ---------- */
function modelChoices() {
  const list = [];
  for (const p of state?.providers || []) for (const model of modelNames(p)) list.push({provider_id:p.id, model, label:p.name + ' · ' + model});
  return list;
}
renderChatPeer = function() {
  const peer = $('#chat-peer'); if (!peer || !state) return;
  $('#chat-view')?.classList.toggle('is-new', !currentChat);
  const bot = chatPeerBot();
  const chat = state.chats.find(c => c.id === currentChat);
  const pending = !chat ? pendingFor(bot?.id) : null;
  const choice = chosenModel(bot?.id, chat || pending);
  const working = !!activeRun || [...activeRuns.values()].some(r => r.chat_id === currentChat && currentChat);
  const modelLabel = choice.provider && choice.model ? choice.model : 'Choose a model';
  const own = !!(chat?.provider_id || pending);
  peer.innerHTML = bot ? `<button type="button" class="peer-card" data-peer-profile="${esc(bot.id)}" title="Open ${esc(bot.name)}’s profile">${botAvatar(bot,'peer-avatar')}<span class="peer-text"><strong>${esc(botDisplayName(bot))}</strong><small class="${working?'is-working':''}">${working?'<i class="peer-pulse" aria-hidden="true"></i>Working on it':esc(botRole(bot))}</small></span></button><button type="button" class="model-switch ${own?'is-custom':''}" id="model-switch" aria-haspopup="true" aria-expanded="false" title="${esc(choice.provider ? choice.provider.name + ' · ' + choice.model : 'Choose a model')}"><span>${esc(modelLabel)}</span><i aria-hidden="true">▾</i></button>` : '';
  peer.querySelector('[data-peer-profile]')?.addEventListener('click', () => {
    if (typeof selectedStaff === 'undefined') return view('bots');
    selectedStaff = bot.id; staffTab = 'overview'; view('bot-detail');
  });
  peer.querySelector('#model-switch')?.addEventListener('click', e => { e.stopPropagation(); setChatMenu(false); toggleModelMenu(); });
  refreshVoice(bot);
};
function toggleModelMenu(force) {
  let menu = $('#model-menu');
  const open = force ?? !(menu && !menu.hidden);
  if (!open) { if (menu) menu.hidden = true; $('#model-switch')?.setAttribute('aria-expanded', 'false'); return; }
  if (!menu) { menu = document.createElement('div'); menu.id = 'model-menu'; menu.className = 'model-menu'; menu.setAttribute('role', 'group'); menu.setAttribute('aria-label', 'Model for this conversation'); $('#chat-view').append(menu); }
  const bot = chatPeerBot(), chat = state.chats.find(c => c.id === currentChat);
  const base = chosenModel(bot?.id, null);
  const pending = !chat ? pendingFor(bot?.id) : null;
  const current = chat?.provider_id ? chat.provider_id + '\n' + chat.model : pending ? pending.provider_id + '\n' + pending.model : '';
  const choices = modelChoices();
  menu.innerHTML = `<div class="model-menu-head">Model for this conversation</div><button type="button" data-pick-model="" aria-pressed="${!current}"><strong>${esc(botDisplayName(bot))}’s model</strong><small>${esc(base.provider ? base.provider.name + ' · ' + base.model : 'Not chosen yet')}</small></button>${choices.map(c => `<button type="button" data-pick-model="${esc(c.provider_id + '\n' + c.model)}" aria-pressed="${current === c.provider_id + '\n' + c.model}"><strong>${esc(c.model)}</strong><small>${esc(c.label.split(' · ')[0])}</small></button>`).join('') || ''}<button type="button" class="model-menu-manage" data-manage-models>Add or manage models</button>`;
  const rect = $('#model-switch')?.getBoundingClientRect(), host = $('#chat-view').getBoundingClientRect();
  if (rect) { menu.style.top = (rect.bottom - host.top + 6) + 'px'; menu.style.left = Math.max(8, Math.min(rect.left - host.left, host.width - 300)) + 'px'; }
  menu.hidden = false; $('#model-switch')?.setAttribute('aria-expanded', 'true');
  menu.querySelectorAll('[data-pick-model]').forEach(b => b.onclick = safe(async () => { toggleModelMenu(false); await pickModel(b.dataset.pickModel); }));
  menu.querySelector('[data-manage-models]').onclick = () => { toggleModelMenu(false); view('models'); };
  (menu.querySelector('[aria-pressed="true"]') || menu.querySelector('button'))?.focus();
}
async function pickModel(value) {
  const [provider_id, model] = value ? value.split('\n') : ['', ''];
  if (currentChat) {
    await api('chat-update', {id:currentChat, provider_id, model});
    await refresh();
  } else window.pendingModel = value ? {bot_id:chatPeerBot()?.id, provider_id, model} : null;
  renderChatPeer(); updateConnectionLabel();
  toast(value ? 'This conversation now uses ' + model + '.' : 'This conversation uses the bot’s own model.');
}
document.addEventListener('click', e => { if (!e.target.closest?.('#model-menu,#model-switch')) toggleModelMenu(false); });
document.addEventListener('keydown', e => { if (e.key === 'Escape' && $('#model-menu') && !$('#model-menu').hidden) { toggleModelMenu(false); $('#model-switch')?.focus(); } });

/* ---------- Thread decorations: cost, feedback, versions, voice ---------- */
function formatTokens(n) { return n >= 10000 ? (n / 1000).toFixed(1).replace(/\.0$/, '') + 'k' : String(n); }
function usageLine(run) {
  const u = run.usage || {}, parts = [];
  if (u.input_tokens || u.output_tokens) parts.push(formatTokens(u.input_tokens || 0) + ' in · ' + formatTokens(u.output_tokens || 0) + ' out');
  if (typeof u.cost_usd === 'number') parts.push('$' + (u.cost_usd < 0.01 ? u.cost_usd.toFixed(4) : u.cost_usd.toFixed(2)) + (u.unknown_cost_requests ? '+' : ''));
  else if (u.unknown_cost_requests) parts.push('cost unknown');
  if (run.finished && run.started) parts.push(Math.max(0, run.finished - run.started).toFixed(1) + 's');
  if (run.model) parts.push(run.model);
  return parts.join(' · ');
}
function decorateThread(data) {
  const root = $('#conversation'); if (!root || !data) return;
  // Cost and tokens under the last reply of each run.
  root.querySelectorAll('.reply-meta').forEach(n => n.remove());
  for (const run of data.runs || []) {
    const replies = [...root.querySelectorAll(`.message.assistant[data-run-id="${cssq(run.id)}"]`)];
    const last = replies.at(-1); if (!last || run.status === 'running' || run.status === 'waiting') continue;
    const line = usageLine(run); if (!line) continue;
    last.querySelector('.bubble-body')?.insertAdjacentHTML('beforeend', `<div class="reply-meta" title="Tokens, estimated cost and time for this reply">${esc(line)}</div>`);
  }
  if (root.querySelector('.reply-meta')) root.querySelectorAll(':scope > .run-status').forEach(n => { if (/^complete\b/.test(n.textContent)) n.remove(); });
  // Feedback you gave earlier.
  const feedback = data.feedback || {};
  root.querySelectorAll('[data-feedback]').forEach(b => b.setAttribute('aria-pressed', String(feedback[b.dataset.feedbackMessage] === b.dataset.feedback)));
  // Versions: a retry or an edit keeps the earlier reply as a version you can flip back to.
  root.querySelectorAll('.version-switch').forEach(n => n.remove());
  const messages = data.messages || [], groups = new Map();
  for (const b of data.branches || []) { if (!groups.has(b.anchor_id)) groups.set(b.anchor_id, []); groups.get(b.anchor_id).push(b); }
  for (const [anchor, list] of groups) {
    const at = anchor ? messages.findIndex(m => m.id === anchor) : (data.has_more ? -2 : -1);
    if (at === -2 || (anchor && at === -1)) continue;
    const first = messages[at + 1]; if (!first) continue;
    const versions = [...list.map(b => ({id:b.id, t:b.first_created})), {id:'', t:Number(first.created)}].sort((a, b) => a.t - b.t);
    const pos = versions.findIndex(v => !v.id);
    const article = root.querySelector(`.message[data-message-id="${cssq(first.id)}"]`); if (!article) continue;
    const prev = versions[pos - 1], next = versions[pos + 1];
    article.querySelector('.bubble-body')?.insertAdjacentHTML('beforeend', `<div class="version-switch" role="group" aria-label="Versions of this turn"><button type="button" data-version="${esc(prev?.id||'')}" ${prev?'':'disabled'} aria-label="Earlier version">‹</button><span>${pos + 1} / ${versions.length}</span><button type="button" data-version="${esc(next?.id||'')}" ${next?'':'disabled'} aria-label="Later version">›</button></div>`);
  }
  root.querySelectorAll('[data-version]').forEach(b => b.onclick = safe(async () => {
    if (!b.dataset.version) return;
    if (activeRun) return toast('Stop the current reply before switching versions.');
    await api('branch-switch', {chat_id:currentChat, branch_id:b.dataset.version});
    await openChat(currentChat, false);
  }));
  root.querySelectorAll('[data-feedback]').forEach(b => b.onclick = safe(async () => {
    const on = b.getAttribute('aria-pressed') === 'true';
    await api('message-feedback', {message_id:b.dataset.feedbackMessage, value:on ? '' : b.dataset.feedback});
    b.closest('.message-actions').querySelectorAll('[data-feedback]').forEach(x => x.setAttribute('aria-pressed', String(!on && x === b)));
    if (window.threadData) { window.threadData.feedback = {...(window.threadData.feedback || {}), [b.dataset.feedbackMessage]: on ? '' : b.dataset.feedback}; }
    toast(on ? 'Feedback cleared.' : b.dataset.feedback === 'up' ? 'Marked as a good reply.' : 'Marked as a bad reply.');
  }));
  root.querySelectorAll('[data-share-message]').forEach(b => b.onclick = e => { e.stopPropagation(); openShareMenu(b, b.closest('.message')); });
  root.querySelectorAll('[data-voice-speak]').forEach(b => b.onclick = safe(() => readAloud(b.closest('.message'))));
  applyVoice();
}

/* ---------- Sharing stays on your devices: Markdown to the clipboard or a self-contained HTML file ---------- */
function messageMarkdown(article) {
  const id = article?.dataset.messageId;
  const m = (window.threadData?.messages || []).find(x => x.id === id);
  return m ? String(m.content || '') : (article?.querySelector('.message-content')?.innerText || '');
}
async function allMessages() {
  const d = window.threadData; if (!d?.chat) return [];
  let messages = [...(d.messages || [])], more = d.has_more, before = d.before;
  while (more && before != null) {
    const page = await api('chats/' + encodeURIComponent(d.chat.id) + '?limit=500&before=' + encodeURIComponent(before));
    messages = [...(page.messages || []), ...messages]; more = page.has_more; before = page.before;
  }
  return messages.filter(m => m.role !== 'tool' && String(m.content || '').trim());
}
async function conversationMarkdown() {
  const d = window.threadData; if (!d) return '';
  const bot = state.bots.find(b => b.id === d.chat.bot_id);
  return '# ' + (d.chat.title || 'Conversation') + '\n\n' + (await allMessages())
    .map(m => '**' + (m.role === 'user' ? 'You' : (bot?.name || 'Bot')) + '**\n\n' + m.content).join('\n\n---\n\n') + '\n';
}
async function exportConversation() {
  exportHTML(window.threadData?.chat?.title || 'Conversation', await allMessages());
  toast('Saved a web page to your downloads.');
}
function exportHTML(title, items) {
  const bot = state.bots.find(b => b.id === window.threadData?.chat?.bot_id);
  const rows = items.map(m => `<section class="${m.role === 'user' ? 'you' : 'bot'}"><h3>${esc(m.role === 'user' ? 'You' : (bot?.name || 'Bot'))}${m.created ? ' · ' + esc(new Date(m.created * 1000).toLocaleString()) : ''}</h3><div class="body">${m.role === 'user' ? '<p>' + esc(m.content).replace(/\n/g, '<br>') + '</p>' : renderMarkdown(m.content)}</div></section>`).join('\n');
  const css = 'body{font:16px/1.55 -apple-system,BlinkMacSystemFont,"Segoe UI",sans-serif;max-width:760px;margin:40px auto;padding:0 18px;color:#1f2620;background:#f7f5ef}h1{font:400 28px Georgia,serif}section{margin:18px 0;padding:14px 18px;border-radius:16px;background:#fff;border:1px solid #e3ddcf}section.you{background:#7a3a22;color:#fff6ea;border-color:#7a3a22;margin-left:15%}section.you h3{color:#f3d7c4}h3{margin:0 0 6px;font-size:13px;color:#7a6c55;font-weight:600}pre{background:#1d221e;color:#e8e3d6;padding:12px;border-radius:10px;overflow:auto}code{font-family:ui-monospace,Menlo,monospace;font-size:14px}.code-head{display:none}.katex-html{display:none}.diff-line{display:block}.diff-add{background:#dff1d8;color:#1f4d14}.diff-del{background:#f7dcd6;color:#6e1d10}.diff-hunk{color:#6a5bd1}.hljs-keyword,.hljs-built_in{color:#e7b77a}.hljs-string{color:#a7c98a}.hljs-comment{color:#8e978a;font-style:italic}.hljs-number,.hljs-literal{color:#e59e8c}.hljs-title,.hljs-function{color:#9cc3e5}table{border-collapse:collapse}td,th{border:1px solid #ddd;padding:6px 9px}footer{margin:30px 0;color:#8a8170;font-size:13px}';
  const html = `<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>${esc(title)}</title><style>${css}</style></head><body><h1>${esc(title)}</h1>${rows}<footer>Saved from FloydBot on ${esc(new Date().toLocaleString())}.</footer></body></html>`;
  const url = URL.createObjectURL(new Blob([html], {type:'text/html'}));
  const a = document.createElement('a'); a.href = url; a.download = (title || 'conversation').replace(/[^\w\- ]+/g, '').trim().slice(0, 60) + '.html';
  document.body.append(a); a.click(); a.remove(); setTimeout(() => URL.revokeObjectURL(url), 2000);
}
async function copyText(text, done) {
  try { await navigator.clipboard.writeText(await text); toast(done); } catch { toast('Copy failed. Use Download instead.'); }
}
function openShareMenu(anchor, article) {
  closeShareMenu();
  const menu = document.createElement('div'); menu.className = 'share-menu'; menu.id = 'share-menu'; menu.setAttribute('role', 'menu');
  menu.innerHTML = `<button type="button" role="menuitem" data-share="md">Copy as Markdown</button><button type="button" role="menuitem" data-share="html">Download as a web page</button>`;
  const host = $('#chat-view'); host.append(menu);
  const r = anchor.getBoundingClientRect(), h = host.getBoundingClientRect();
  menu.style.top = Math.min(r.bottom - h.top + 4, h.height - 110) + 'px';
  menu.style.left = Math.max(8, Math.min(r.left - h.left, h.width - 220)) + 'px';
  const m = (window.threadData?.messages || []).find(x => x.id === article?.dataset.messageId);
  menu.querySelector('[data-share="md"]').onclick = () => { closeShareMenu(); copyText(article ? messageMarkdown(article) : conversationMarkdown(), 'Copied as Markdown.'); };
  menu.querySelector('[data-share="html"]').onclick = safe(async () => { closeShareMenu(); if (article && m) { exportHTML((window.threadData?.chat?.title || 'Reply') + ' (reply)', [m]); toast('Saved a web page to your downloads.'); } else await exportConversation(); });
  menu.querySelector('button').focus();
}
function closeShareMenu() { $('#share-menu')?.remove(); }
document.addEventListener('click', e => { if (!e.target.closest?.('#share-menu,[data-share-message],#share-chat')) closeShareMenu(); });
document.addEventListener('keydown', e => { if (e.key === 'Escape') closeShareMenu(); });

/* ---------- Voice hooks: they light up only when a connected MCP server offers voice tools ---------- */
async function refreshVoice(bot) {
  if (!bot) return applyVoice();
  const key = bot.id + ':' + JSON.stringify((state.mcp_connections || []).map(c => [c.id, c.enabled, c.tool_count])) + JSON.stringify(bot.mcp_connection_ids || []);
  if (voiceCache.get(bot.id)?.key === key) return applyVoice();
  voiceCache.set(bot.id, {key, speak:null, listen:null});
  try {
    const status = await api('voice', {bot_id:bot.id, action:'status'});
    voiceCache.set(bot.id, {key, ...status});
  } catch {}
  applyVoice();
}
function applyVoice() {
  const v = voiceCache.get(chatPeerBot()?.id) || {};
  const mic = $('#voice-mic');
  if (mic) { mic.hidden = !v.listen; if (v.listen) mic.title = 'Dictate with ' + v.listen.connection; }
  document.querySelectorAll('#conversation [data-voice-speak]').forEach(b => { b.hidden = !v.speak; if (v.speak) b.title = 'Read aloud with ' + v.speak.connection; });
}
async function readAloud(article) {
  const bot = chatPeerBot(); const text = messageMarkdown(article);
  toast('Reading aloud…');
  const result = await api('voice', {bot_id:bot.id, action:'speak', text});
  if (result.audio && /^audio\/[\w.+-]+$/.test(result.audio.mime || '')) {
    const blobURL = typeof URL.createObjectURL === 'function';
    const url = blobURL ? URL.createObjectURL(new Blob([Uint8Array.from(atob(result.audio.data), c => c.charCodeAt(0))], {type:result.audio.mime}))
      : 'data:' + result.audio.mime + ';base64,' + result.audio.data;
    const audio = new Audio(url);
    if (blobURL) audio.onended = audio.onerror = () => URL.revokeObjectURL(url);
    await audio.play();
  }
  else if (result.text) toast(result.text.slice(0, 160));
}
async function toggleDictation() {
  const mic = $('#voice-mic');
  if (mediaRecorder && mediaRecorder.state === 'recording') { mediaRecorder.stop(); return; }
  if (!navigator.mediaDevices?.getUserMedia || typeof MediaRecorder === 'undefined') return toast('This browser cannot record audio.');
  const stream = await navigator.mediaDevices.getUserMedia({audio:true});
  const release = () => stream.getTracks().forEach(t => t.stop());
  const chatId = currentChat, botId = chatPeerBot()?.id;
  recordedChunks = [];
  try {
    mediaRecorder = new MediaRecorder(stream);
    mediaRecorder.ondataavailable = e => { if (e.data.size) recordedChunks.push(e.data); };
    mediaRecorder.onstop = safe(async () => {
      release();
      mic.classList.remove('recording'); mic.setAttribute('aria-pressed', 'false'); mic.setAttribute('aria-label', 'Dictate');
      const type = mediaRecorder.mimeType || 'audio/webm';
      const blob = new Blob(recordedChunks, {type});
      const saved = await new Promise((resolve, reject) => {
        const xhr = new XMLHttpRequest(); xhr.open('POST', '/api/upload');
        for (const [name, value] of Object.entries(profileHeaders())) xhr.setRequestHeader(name, value);
        xhr.setRequestHeader('X-Filename', encodeURIComponent('dictation.' + (type.includes('mp4') ? 'm4a' : 'webm')));
        if (chatId) xhr.setRequestHeader('X-Chat-Id', chatId);
        xhr.setRequestHeader('X-Purpose', 'dictation');
        xhr.setRequestHeader('Content-Type', type);
        xhr.onload = () => { try { const d = JSON.parse(xhr.responseText); if (profileRefused(xhr.status, d)) throw new Error('FloydBot is on another profile now. Reloading…'); xhr.status >= 400 ? reject(new Error(d.error || 'Upload failed')) : resolve(d); } catch (e) { reject(e); } };
        xhr.onerror = () => reject(new Error('Upload failed')); xhr.send(blob);
      });
      toast('Transcribing…');
      const result = await api('voice', {bot_id:botId, action:'listen', path:saved.path, discard:true});
      if (currentChat !== chatId || chatPeerBot()?.id !== botId) return toast('Dictation finished, but you moved to another conversation, so the text was not added.');
      const box = $('#prompt'); box.value = (box.value ? box.value.trimEnd() + ' ' : '') + (result.text || '').trim();
      box.dispatchEvent(new Event('input', {bubbles:true})); box.focus();
    });
    mediaRecorder.start();
  } catch (error) { release(); mediaRecorder = null; throw error; }
  mic.classList.add('recording'); mic.setAttribute('aria-pressed', 'true'); mic.setAttribute('aria-label', 'Stop dictation');
}
$('#voice-mic')?.addEventListener('click', () => safe(toggleDictation)());

/* ---------- Chats drawer: search, pin and rename this bot's conversations ---------- */
let historyQuery = '', historySearchTimer = null, historyHitsBot = null;
renderChatHistory = function() {
  const panel = $('#chat-history'); if (!panel || !state) return;
  const bot = chatPeerBot();
  const q = historyQuery.trim().toLowerCase();
  const chats = (state.chats || []).filter(c => c.bot_id === bot?.id && !c.archived && (!q || (c.title || '').toLowerCase().includes(q)))
    .sort((a, b) => (b.pinned ? 1 : 0) - (a.pinned ? 1 : 0) || b.updated - a.updated);
  const when = ts => typeof timeAgo === 'function' ? timeAgo(ts) : new Date(ts * 1000).toLocaleDateString();
  const row = c => {
    const busy = [...activeRuns.values()].some(r => r.chat_id === c.id);
    return `<div class="history-row ${c.id===currentChat?'active':''}"><button type="button" data-history-chat="${esc(c.id)}" class="${c.id===currentChat?'active':''}" ${c.id===currentChat?'aria-current="true"':''}><span>${c.pinned?'<i class="pin-mark" aria-label="Pinned">●</i> ':''}${esc(c.title || 'New conversation')}</span><small>${busy?'Working · ':''}${esc(when(c.updated))}</small></button><div class="history-tools"><button type="button" data-history-pin="${esc(c.id)}" aria-pressed="${!!c.pinned}" title="${c.pinned?'Unpin':'Pin'}">${c.pinned?'Unpin':'Pin'}</button><button type="button" data-history-rename="${esc(c.id)}" title="Rename">Rename</button></div></div>`;
  };
  const head = panel.querySelector('.history-head');
  if (!head) {
    panel.innerHTML = `<div class="history-head"><strong></strong><button type="button" data-history-close aria-label="Close conversations">×</button></div><label class="history-search"><span class="sr-only">Search conversations with this bot</span><input id="history-search" type="search" placeholder="Search these chats" autocomplete="off"></label><button type="button" class="history-new" data-history-new><span aria-hidden="true">＋</span> New conversation</button><div class="history-list"></div><div class="history-hits"></div>`;
    panel.querySelector('[data-history-close]').onclick = () => setChatHistory(false);
    panel.querySelector('[data-history-new]').onclick = safe(startChatWithPeer);
    const input = panel.querySelector('#history-search');
    input.value = historyQuery;
    input.addEventListener('input', () => { historyQuery = input.value; renderChatHistory(); clearTimeout(historySearchTimer); historySearchTimer = setTimeout(() => searchBotMessages(input.value), 250); });
  }
  panel.querySelector('.history-head strong').textContent = 'Chats with ' + botDisplayName(bot);
  if (historyHitsBot !== (bot?.id || null)) { historyHitsBot = bot?.id || null; panel.querySelector('.history-hits').innerHTML = ''; if (historyQuery.trim().length >= 2) searchBotMessages(historyQuery); }
  const pinned = chats.filter(c => c.pinned), rest = chats.filter(c => !c.pinned);
  panel.querySelector('.history-list').innerHTML = (pinned.length ? '<div class="history-group">Pinned</div>' + pinned.map(row).join('') + (rest.length ? '<div class="history-group">Recent</div>' : '') : '') + rest.map(row).join('')
    || `<p class="history-empty">${q ? 'No chat titles match. Message matches appear below.' : 'No earlier conversations with this bot.'}</p>`;
  panel.querySelectorAll('[data-history-chat]').forEach(b => b.onclick = safe(async () => { setChatHistory(false); await openChat(b.dataset.historyChat); }));
  panel.querySelectorAll('[data-history-pin]').forEach(b => b.onclick = safe(async e => { e.stopPropagation(); const c = state.chats.find(x => x.id === b.dataset.historyPin); await api('chat-update', {id:c.id, pinned:!c.pinned}); await refresh(); renderChatHistory(); }));
  panel.querySelectorAll('[data-history-rename]').forEach(b => b.onclick = e => { e.stopPropagation(); renameInline(b.closest('.history-row'), b.dataset.historyRename); });
};
function renameInline(rowEl, chatId) {
  const chat = state.chats.find(c => c.id === chatId); if (!chat || !rowEl) return;
  rowEl.innerHTML = `<form class="history-rename"><label class="sr-only" for="rename-${esc(chatId)}">Conversation name</label><input id="rename-${esc(chatId)}" value="${esc(chat.title || '')}" maxlength="120"><button type="submit" class="primary">Save</button><button type="button" data-cancel>Cancel</button></form>`;
  const form = rowEl.querySelector('form'), input = form.querySelector('input');
  input.focus(); input.select();
  form.querySelector('[data-cancel]').onclick = e => { e.stopPropagation(); renderChatHistory(); };
  form.onsubmit = safe(async e => {
    e.preventDefault(); const title = input.value.trim(); if (!title) return toast('Give the conversation a name.');
    await api('chat-update', {id:chatId, title}); await refresh(); renderChatHistory(); renderChatPeer(); toast('Renamed.');
  });
  input.addEventListener('keydown', e => { if (e.key === 'Escape') { e.preventDefault(); e.stopPropagation(); renderChatHistory(); } });
}
async function searchBotMessages(q) {
  const hits = $('#chat-history .history-hits'); if (!hits) return;
  if (q.trim().length < 2) { hits.innerHTML = ''; return; }
  const bot = chatPeerBot();
  const data = await api('search?q=' + encodeURIComponent(q.trim()) + '&bot_id=' + encodeURIComponent(bot?.id || '')).catch(() => ({messages:[]}));
  if (historyQuery !== q || chatPeerBot()?.id !== bot?.id) return;
  const mine = (data.messages || []).filter(m => (m.bot_id ?? state.chats.find(c => c.id === m.chat_id)?.bot_id) === bot?.id).slice(0, 12);
  const titleOf = m => m.chat_title || state.chats.find(c => c.id === m.chat_id)?.title || 'Conversation';
  hits.innerHTML = mine.length ? '<div class="history-group">In messages</div>' + mine.map(m => `<button type="button" class="history-hit" data-hit-chat="${esc(m.chat_id)}" data-hit-message="${esc(m.id)}"><span>${esc(titleOf(m))}</span><small>${esc(m.snippet || '')}</small></button>`).join('') : '<p class="history-empty">No messages match.</p>';
  hits.querySelectorAll('[data-hit-chat]').forEach(b => b.onclick = safe(async () => {
    const chatId = b.dataset.hitChat, find = () => document.querySelector(`#conversation .message[data-message-id="${cssq(b.dataset.hitMessage)}"]`);
    setChatHistory(false); await openChat(chatId);
    // An older match: load earlier pages of this conversation until it is on screen.
    let target = find();
    while (!target && currentChat === chatId && $('#load-older')?.onclick) { await $('#load-older').onclick(); target = find(); if (!target && !window.threadData?.has_more) break; }
    if (target && currentChat === chatId) { stickBottom = false; target.scrollIntoView({block:'center'}); target.classList.add('flash'); setTimeout(() => target.classList.remove('flash'), 2200); }
  }));
}
function openChatSearch() {
  if (currentView !== 'chat') return openPalette('');
  setChatHistory(true); const input = $('#history-search'); input?.focus(); input?.select();
}

/* ---------- Conversation-level actions in the header menu ---------- */
(() => {
  const actions = $('#chat-actions'); if (!actions || $('#share-chat')) return;
  actions.insertAdjacentHTML('afterbegin', `<button type="button" id="pin-chat">Pin</button><button type="button" id="share-chat">Share</button>`);
  $('#pin-chat').onclick = safe(async () => { const c = state.chats.find(x => x.id === currentChat); if (!c) return; await api('chat-update', {id:c.id, pinned:!c.pinned}); await refresh(); toast(c.pinned ? 'Unpinned.' : 'Pinned to the top of your chats.'); syncPinButton(); });
  $('#share-chat').onclick = e => { e.stopPropagation(); setChatMenu(false); openShareMenu($('#chat-more').offsetParent ? $('#chat-more') : $('#share-chat'), null); };
})();
function syncPinButton() { const c = state?.chats?.find(x => x.id === currentChat); if ($('#pin-chat')) $('#pin-chat').textContent = c?.pinned ? 'Unpin' : 'Pin'; }

/* ---------- Command palette ---------- */
const navTargets = [['dashboard','Home'],['bots','My bots'],['models','Models & costs'],['apps','Connected apps'],['settings','Settings & connections'],['files','Files & drives'],['tasks','Tasks'],['schedules','Scheduled tasks'],['library','Library'],['activity','Activity'],['capabilities','Capabilities']];
function paletteItems() {
  const items = [], bot = chatPeerBot(), inChat = currentView === 'chat';
  const add = (group, label, run, hint = '', keys = '') => items.push({group, label, run, hint, keys});
  if (bot) add('Actions', 'New conversation with ' + botDisplayName(bot), startChatWithPeer, '', modKey + ' ⇧ O');
  add('Actions', 'Search conversations', openChatSearch, 'Titles and messages', modKey + ' ⇧ F');
  if (activeRun) add('Actions', 'Stop the reply', () => $('#stop').click(), '', 'Esc');
  if (inChat && currentChat) {
    const c = state.chats.find(x => x.id === currentChat);
    add('Actions', 'Rename this conversation', () => $('#rename-chat').click());
    add('Actions', c?.pinned ? 'Unpin this conversation' : 'Pin this conversation', () => $('#pin-chat').click());
    add('Actions', 'Copy conversation as Markdown', () => copyText(conversationMarkdown(), 'Copied as Markdown.'));
    add('Actions', 'Download conversation as a web page', exportConversation);
    add('Actions', 'Edit your last message', editLastMessage, '', '↑');
    add('Actions', 'Copy the last reply', copyLastReply, '', modKey + ' ⇧ C');
  }
  add('Actions', 'Keyboard shortcuts', openShortcuts, '', modKey + ' /');
  add('Actions', document.documentElement.dataset.interface === 'text' ? 'Switch to Visual view' : 'Switch to Text view', () => setInterface(document.documentElement.dataset.interface === 'text' ? 'visual' : 'text'));
  if (inChat && bot) {
    add('Models', 'Use ' + botDisplayName(bot) + '’s own model', () => pickModel(''), chosenModel(bot.id, null).model || '');
    for (const m of modelChoices()) add('Models', 'Use ' + m.model, () => pickModel(m.provider_id + '\n' + m.model), m.label.split(' · ')[0]);
  }
  for (const b of state.bots) add('Bots', 'Chat with ' + b.name, async () => { const recent = state.chats.filter(c => c.bot_id === b.id && !c.archived).sort((x, y) => y.updated - x.updated)[0]; const c = recent || await api('chats', {bot_id:b.id}); await refresh(); await openChat(c.id); $('#prompt').focus(); }, botRole(b));
  for (const c of [...state.chats].filter(c => !c.archived).sort((a, b) => (b.pinned ? 1 : 0) - (a.pinned ? 1 : 0) || b.updated - a.updated)) add('Conversations', c.title || 'New conversation', () => openChat(c.id), (state.bots.find(b => b.id === c.bot_id)?.name || '') + (c.pinned ? ' · pinned' : ''));
  for (const [target, label] of navTargets) add('Go to', label, () => view(target));
  return items;
}
function fuzzyScore(query, text) {
  if (!query) return 1;
  const q = query.toLowerCase(), t = text.toLowerCase();
  const direct = t.indexOf(q); if (direct >= 0) return 1000 - direct * 2 - t.length * 0.01 + (direct === 0 || /\W/.test(t[direct - 1]) ? 200 : 0);
  let score = 0, ti = 0, streak = 0;
  for (const ch of q) {
    const found = t.indexOf(ch, ti); if (found < 0) return -1;
    streak = found === ti ? streak + 1 : 0;
    score += 10 + streak * 6 + (found === 0 || /\W/.test(t[found - 1]) ? 8 : 0) - (found - ti) * 0.5;
    ti = found + 1;
  }
  return score;
}
let paletteState = null;
function openPalette(initial = '') {
  closePalette();
  const overlay = document.createElement('div');
  overlay.id = 'palette'; overlay.className = 'palette-overlay';
  overlay.innerHTML = `<div class="palette" role="dialog" aria-modal="true" aria-label="Command palette"><label class="palette-input"><span class="sr-only">Search commands, chats, bots and models</span><input id="palette-input" type="text" placeholder="Search chats, bots, models and actions" autocomplete="off" role="combobox" aria-expanded="true" aria-controls="palette-list" aria-autocomplete="list"><kbd>Esc</kbd></label><div class="palette-list" id="palette-list" role="listbox"></div><div class="palette-foot"><span>↑ ↓ to move · Enter to choose</span><span>${modKey} / for shortcuts</span></div></div>`;
  document.body.append(overlay);
  paletteState = {items:paletteItems(), index:0, results:[], returnFocus:document.activeElement};
  const input = overlay.querySelector('#palette-input');
  input.value = initial;
  const draw = () => {
    const q = input.value.trim();
    paletteState.results = paletteState.items.map(item => ({item, score:Math.max(fuzzyScore(q, item.label), fuzzyScore(q, item.group + ' ' + item.label + ' ' + item.hint) - 40)}))
      .filter(r => r.score >= 0).sort((a, b) => q ? b.score - a.score : 0).slice(0, q ? 40 : 60).map(r => r.item);
    paletteState.index = Math.min(paletteState.index, Math.max(0, paletteState.results.length - 1));
    let lastGroup = '';
    overlay.querySelector('#palette-list').innerHTML = paletteState.results.map((item, i) => {
      const head = item.group !== lastGroup ? `<div class="palette-group" role="presentation">${esc(item.group)}</div>` : ''; lastGroup = item.group;
      return head + `<div class="palette-item ${i === paletteState.index ? 'active' : ''}" role="option" id="palette-opt-${i}" aria-selected="${i === paletteState.index}" data-index="${i}"><span>${esc(item.label)}</span>${item.hint ? `<small>${esc(item.hint)}</small>` : ''}${item.keys ? `<kbd>${esc(item.keys)}</kbd>` : ''}</div>`;
    }).join('') || '<p class="palette-empty">Nothing matches. Try a bot, a chat title or an action.</p>';
    if (paletteState.results.length) input.setAttribute('aria-activedescendant', 'palette-opt-' + paletteState.index); else input.removeAttribute('aria-activedescendant');
    overlay.querySelector('.palette-item.active')?.scrollIntoView?.({block:'nearest'});
    overlay.querySelectorAll('.palette-item').forEach(el => { el.onmousemove = () => { if (paletteState.index !== +el.dataset.index) { paletteState.index = +el.dataset.index; draw(); } }; el.onclick = () => choose(+el.dataset.index); });
  };
  const choose = i => { const item = paletteState?.results[i]; if (!item) return; closePalette(false); safe(async () => item.run())(); };
  input.addEventListener('input', () => { paletteState.index = 0; draw(); });
  input.addEventListener('keydown', e => {
    if (e.isComposing || e.keyCode === 229) return;
    if (e.key === 'ArrowDown') { e.preventDefault(); paletteState.index = Math.min(paletteState.results.length - 1, paletteState.index + 1); draw(); }
    else if (e.key === 'ArrowUp') { e.preventDefault(); paletteState.index = Math.max(0, paletteState.index - 1); draw(); }
    else if (e.key === 'Enter') { e.preventDefault(); choose(paletteState.index); }
    else if (e.key === 'Escape') { e.preventDefault(); e.stopPropagation(); closePalette(); }
    else if (e.key === 'Tab') e.preventDefault();
  });
  overlay.addEventListener('mousedown', e => { if (e.target === overlay) closePalette(); });
  draw(); input.focus();
}
function closePalette(restore = true) {
  const overlay = $('#palette'); if (!overlay) return;
  const focus = paletteState?.returnFocus; overlay.remove(); paletteState = null;
  if (restore && focus?.focus) focus.focus();
}
function openShortcuts() {
  closePalette(false);
  const rows = [[modKey + ' K','Command palette'],[modKey + ' ⇧ O','New conversation with this bot'],[modKey + ' ⇧ F','Search conversations'],['Enter','Send'],['⇧ Enter','New line'],['Esc','Stop the reply, or close a menu'],['↑','Edit your last message (empty message box)'],[modKey + ' ⇧ C','Copy the last reply'],[modKey + ' /','These shortcuts']];
  dialog(`<h2>Keyboard shortcuts</h2><dl class="shortcut-list">${rows.map(([k, v]) => `<div><dt><kbd>${esc(k)}</kbd></dt><dd>${esc(v)}</dd></div>`).join('')}</dl>`, async () => {});
  $('#editor-form [type=submit]').textContent = 'Done';
  $('#editor-form').onsubmit = e => { e.preventDefault(); $('#editor').close(); };
}
function editLastMessage() {
  const last = [...document.querySelectorAll('#conversation > .message.user [data-edit-message]')].at(-1);
  if (!last) return toast('There is no message of yours to edit yet.');
  last.closest('.message').scrollIntoView({block:'center'}); editInPlace(last);
}
function copyLastReply() {
  const last = [...document.querySelectorAll('#conversation > .message.assistant:not(.live-message)')].at(-1);
  if (!last) return toast('There is no reply to copy yet.');
  copyText(messageMarkdown(last), 'Copied the last reply.');
}
function overlayOpen() {
  return !!($('#palette') || $('#share-menu') || ($('#model-menu') && !$('#model-menu').hidden) || !$('#chat-history')?.hidden
    || $('#chat-actions')?.classList.contains('open') || document.querySelector('#conversation .message.editing') || document.querySelector('dialog[open]'));
}
function typingIn(target) {
  return !!target && target.id !== 'prompt' && (target.isContentEditable || /^(INPUT|TEXTAREA|SELECT)$/.test(target.tagName || ''));
}
window.addEventListener('keydown', e => {
  if (e.isComposing || e.keyCode === 229) return;
  if (document.querySelector('dialog[open]')) return;
  const mod = isMac ? e.metaKey : e.ctrlKey, key = (e.key || '').toLowerCase();
  if (mod && !e.shiftKey && key === 'k') { e.preventDefault(); $('#palette') ? closePalette() : openPalette(); return; }
  if (mod && e.shiftKey && key === 'o') { e.preventDefault(); currentView === 'chat' && chatPeerBot() ? safe(startChatWithPeer)() : $('#new-chat').click(); return; }
  if (mod && e.shiftKey && key === 'f') { e.preventDefault(); openChatSearch(); return; }
  if (mod && e.shiftKey && key === 'c' && currentView === 'chat') { e.preventDefault(); copyLastReply(); return; }
  if (mod && (key === '/' || key === '?')) { e.preventDefault(); openShortcuts(); return; }
  if (e.key === 'Escape' && !mod && currentView === 'chat' && activeRun && !overlayOpen() && !typingIn(e.target)) { e.preventDefault(); $('#stop').click(); return; }
  if (e.key === 'ArrowUp' && !mod && !e.shiftKey && e.target?.id === 'prompt' && !e.target.value && currentView === 'chat' && !activeRun) { e.preventDefault(); editLastMessage(); }
}, true);

async function watchNaming(runId, chatId) {
  for (let i = 0; i < 40; i++) {
    await new Promise(r => setTimeout(r, 1500));
    const data = await api('chats/' + encodeURIComponent(chatId) + '?limit=1').catch(() => null);
    if (!data) return;
    if (!(data.runs || []).find(r => r.id === runId)?.naming) {
      await refresh();
      if (currentView === 'chat' && currentChat === chatId) await openChat(chatId, false);
      return;
    }
  }
}

/* Pin state and voice follow the conversation. */
const baseOpenChatForFeatures = openChat;
openChat = async function(...args) { window.pendingModel = null; const result = await baseOpenChatForFeatures(...args); syncPinButton(); return result; };
/* The new-chat key shows the platform's own modifier. */
document.querySelectorAll('#new-chat kbd').forEach(k => { k.textContent = modKey + ' ⇧ O'; });

/* Attachments in the message box: pictures show as thumbnails. */
renderAttachments = function() {
  const list = $('#attachment-list'); if (!list) return;
  list.innerHTML = attachments.map((a, i) => isImageAttachment(a) && a.path
    ? `<span class="attachment-chip-image"><img src="${esc(attachmentURL(a))}" alt=""><span>${esc(a.name)}</span><button data-remove="${i}" title="Remove attachment" aria-label="Remove ${esc(a.name)}">×</button></span>`
    : `<span>${esc(a.name)} <button data-remove="${i}" title="Remove attachment" aria-label="Remove ${esc(a.name)}">×</button></span>`).join('');
  list.querySelectorAll('[data-remove]').forEach(b => b.onclick = () => { attachments.splice(+b.dataset.remove, 1); renderAttachments(); if (typeof saveDraftSoon === 'function') { composerEpoch++; saveDraftSoon(); } });
};
