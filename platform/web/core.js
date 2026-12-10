/* Core runtime: routing, drafts, SSE, message actions, notifications, library, tasks. */
const baseRefresh = refresh;
const baseView = view;
const baseOpenFileEditor = openFileEditor;
let activeRuns = new Map();
let runSources = new Map();
let runBuffers = new Map();
let stickBottom = true;
let pendingQuestions = new Map();
let notificationTimer = null;
let searchTimer = null;

const viewNames = new Set(['dashboard','chat','files','models','bots','bot-detail','prompts','apps','logins','schedules','activity','settings','tasks','library','capabilities']);

function announce(text) {
  const node = $('#live-announcer');
  if (!node) return;
  node.textContent = '';
  requestAnimationFrame(() => { node.textContent = text; });
}

function routeFor(name, id='', tab='') {
  if (name === 'dashboard') return '#/';
  if (name === 'chat') return id ? '#/chat/' + encodeURIComponent(id) : '#/chat';
  if (name === 'bot-detail') return '#/bots/' + encodeURIComponent(id) + '/' + encodeURIComponent(tab || 'overview');
  return '#/' + name;
}

function setRoute(name, id='', tab='', replace=false) {
  const hash = routeFor(name, id, tab);
  if (location.hash === hash) return;
  try {
    if (replace) history.replaceState(null, '', hash);
    else history.pushState(null, '', hash);
  } catch { location.hash = hash; }
}

function routeParts() {
  const raw = (location.hash || '#/').replace(/^#\/?/, '');
  const parts = raw.split('/').filter(Boolean).map(decodeURIComponent);
  if (!parts.length) return {view:'dashboard'};
  if (parts[0] === 'chat') return {view:'chat', chat: parts[1] || ''};
  if (parts[0] === 'bots' && parts[1]) return {view:'bot-detail', bot: parts[1], tab: parts[2] || 'overview'};
  if (viewNames.has(parts[0])) return {view:parts[0]};
  return {view:'dashboard'};
}

let routeInFlight = null;

async function applyRoute() {
  const key = location.hash || '#/';
  if (routeInFlight === key) return;
  routeInFlight = key;
  try {
  const route = routeParts();
  if (route.view === 'chat' && route.chat) {
    const chat = state.chats.find(c => c.id === route.chat) || (await api('chats/' + encodeURIComponent(route.chat)).catch(() => null))?.chat;
    if (chat) { await openChat(chat.id, true, {route:false}); return; }
    welcome();
    return;
  }
  if (route.view === 'bot-detail' && route.bot) {
    selectedStaff = route.bot;
    staffTab = route.tab;
    view('bot-detail', {route:false}); return;
  }
  if (route.view === 'chat') { welcome(); view('chat', {route:false}); return; }
  view(route.view, {route:false});
  } finally { if (routeInFlight === key) routeInFlight = null; }
}

window.addEventListener('popstate', () => applyRoute());
window.addEventListener('hashchange', () => applyRoute());

refresh = async function() {
  await baseRefresh();
  const running = new Map();
  for (const run of state.runs || []) if (run.status === 'running' || run.status === 'waiting' || run.status === 'queued') running.set(run.id, run);
  for (const [id, run] of activeRuns) if (!running.has(id) && (run.status === 'running' || run.status === 'queued')) running.set(id, run);
  activeRuns = running;
  renderChatList();
  refreshNotifications();
  updateUnreadBadge();
  renderComputerBanner();
};

function draftKey(chatId) { return 'floydbot-draft:' + (chatId || 'new'); }
function readDraft(chatId) {
  try { return JSON.parse(localStorage.getItem(draftKey(chatId)) || 'null'); } catch { return null; }
}
function writeDraft(chatId, body, files) {
  try { localStorage.setItem(draftKey(chatId), JSON.stringify({body, attachments:files, updated:Date.now()})); } catch {}
}
let draftTimer = null, pendingDraft = null, composerEpoch = 0, chatRequest = 0, sending = false;
function saveDraftSoon() {
  pendingDraft = {chatId:currentChat, body:$('#prompt').value, files:attachments.slice()};
  clearTimeout(draftTimer);
  draftTimer = setTimeout(flushDraftSoon, 350);
}
function flushDraftSoon() {
  clearTimeout(draftTimer); draftTimer = null;
  const pending = pendingDraft; pendingDraft = null;
  if (!pending) return;
  writeDraft(pending.chatId, pending.body, pending.files);
  if (pending.chatId) api('drafts', {chat_id:pending.chatId, body:pending.body, attachments:pending.files}).catch(() => {});
}
function clearDraft(chatId) {
  try { localStorage.removeItem(draftKey(chatId)); } catch {}
  if (chatId) api('drafts', {chat_id:chatId, delete:true}).catch(() => {});
  writeDraft(chatId, '', []);
}

function renderChatList() {
  const q = $('#search').value.toLowerCase();
  const chats = (state.chats || []).filter(c => !!c.archived === archived);
  const shown = q ? chats.filter(c => c.title.toLowerCase().includes(q)) : chats;
  const viewKey = archived ? 'chats_archived_total' : 'chats_recent_total';
  const total = Number(state[viewKey]);
  const loadedCount = (state.chats || []).filter(c => !!c.archived === archived).length;
  const more = !q && Number.isFinite(total) && total > loadedCount;
  const list = shown.sort((a,b)=>(b.pinned?1:0)-(a.pinned?1:0)||b.updated-a.updated).map(c => {
    const running = [...activeRuns.values()].some(r => r.chat_id === c.id);
    return `<button data-chat="${esc(c.id)}" class="${c.id===currentChat?'active':''}"><span>${c.pinned?'<i class="pin-mark" aria-label="Pinned">●</i> ':''}${esc(c.title)}</span>${running?'<i class="chat-busy" title="Working">●</i>':''}</button>`;
  }).join('') || `<div class="subtle chat-list-empty">${q?'No matching conversations':'No conversations yet'}</div>`;
  const count = Number.isFinite(total) ? `${loadedCount} of ${total}` : `${loadedCount} loaded`;
  $('#chat-list').innerHTML = list + `<div class="chat-list-more"><small>${count}</small>${more?'<button id="load-older-chats">Load older</button>':''}</div>`;
  $('#chat-list').querySelectorAll('button[data-chat]').forEach(b => b.onclick = safe(() => openChat(b.dataset.chat)));
  if (more) $('#load-older-chats').onclick = safe(loadOlderChats);
  $('#archive-toggle').textContent = archived ? 'Recent' : 'Archive';

}

async function loadOlderChats() {
  if (loadOlderChats.busy) return;
  loadOlderChats.busy = true;
  try {
    const loaded = (state.chats || []).filter(c => !!c.archived === archived);
    const before = loaded.length ? Math.min(...loaded.map(c => c.updated)) : null;
    const data = await api('chats?limit=500&archived=' + (archived ? 1 : 0) + (before === null ? '' : '&before=' + encodeURIComponent(before)));
    const known = new Set((state.chats || []).map(c => c.id));
    const added = (data.chats || []).filter(c => !known.has(c.id));
    state.chats.push(...added);
    if (typeof data.total === 'number') state[archived ? 'chats_archived_total' : 'chats_recent_total'] = data.total;
    renderChatList();
    if (!added.length) toast('No older conversations.');
  } finally { loadOlderChats.busy = false; }
}

async function searchConversations(q) {
  try {
    const data = await api('search?q=' + encodeURIComponent(q));
    if ($('#search').value.trim() !== q) return;
    if (!data.messages?.length && !data.artifacts?.length) return;
    const results = data.messages.slice(0,8).map(m => {
      const chat = state.chats.find(c => c.id === m.chat_id);
      return `<button data-search-chat="${esc(m.chat_id)}"><span>${esc(chat?.title || 'Conversation')}</span><small>${esc(m.snippet || '')}</small></button>`;
    }).join('');
    const artifacts = (data.artifacts || []).slice(0,4).map(a => `<button data-search-artifact="${esc(a.url)}"><span>▤ ${esc(a.title || 'Artifact')}</span><small>${esc(a.mime || '')}</small></button>`).join('');
    if (results || artifacts) $('#chat-list').innerHTML = results + artifacts;
    $('#chat-list').querySelectorAll('[data-search-chat]').forEach(b => b.onclick = safe(() => openChat(b.dataset.searchChat)));
    $('#chat-list').querySelectorAll('[data-search-artifact]').forEach(b => b.onclick = () => { location.href = b.dataset.searchArtifact; });
  } catch {}
}

view = function(name, opts={}) {
  if (name === 'prompts') { selectedStaff = selectedStaff || $('#bot-select').value || 'floyd'; staffTab = 'mind'; name = 'bot-detail'; }
  const entering = name === 'chat' && !document.body.classList.contains('chat-screen');
  baseView(name);
  // A conversation is its own full screen: just you and the bot, with Back to the staff.
  document.body.classList.toggle('chat-screen', name === 'chat');
  if (entering) { const v = $('#chat-view'); v.classList.remove('screen-enter'); void v.offsetWidth; v.classList.add('screen-enter'); }
  if (name === 'bots') $('#page-title').textContent = 'My bots';
  if (name === 'tasks') renderTasks();
  if (name === 'library') renderLibrary();
  if (name === 'capabilities') { renderCapabilities(); $('#page-title').textContent = 'Capabilities'; }
  if (name === 'tasks') $('#page-title').textContent = 'Tasks';
  if (name === 'library') $('#page-title').textContent = 'Library';
  $('#sidebar-scrim').hidden = true;
  applyAppearance();
  if (opts.route !== false) {
    if (name === 'bot-detail') setRoute('bot-detail', selectedStaff || '', staffTab || 'overview');
    else setRoute(name, name === 'chat' ? (currentChat || '') : '');
  }
  updateUnreadBadge();
};

async function openChat(id, follow=true, opts={}) {
  const request = ++chatRequest;
  // Reopening the chat already on screen keeps the box as typed; a saved draft only comes back when you switch into a chat (2026-12-02).
  const switching = currentChat !== id;
  if (currentChat && currentChat !== id) {
    flushDraftSoon();
    $('#prompt').value = '';
    attachments = [];
    renderAttachments();
    syncComposerHeight();
  }
  currentChat = id;
  const typedAt = composerEpoch;
  if (['dashboard','bots','bot-detail'].includes(currentView)) chatReturnView = currentView;
  view('chat', {route:false});
  const data = await api('chats/' + encodeURIComponent(id));
  if (request !== chatRequest || currentChat !== id) return;
  $('#bot-select').value = data.chat.bot_id;
  $('#chat-workspace').textContent = data.chat.workspace || state.settings.workspace;
  $('#export-chat').hidden = false; $('#archive-chat').hidden = false;
  $('#archive-chat').textContent = data.chat.archived ? 'Restore' : 'Archive';
  const bot = state.bots.find(b => b.id === data.chat.bot_id), parent = state.bots.find(b => b.id === bot?.orchestrator_id);
  const report = (data.runs || []).find(r => r.report_id);
  const artifacts = data.artifacts || [];
  const olderButton = data.has_more ? `<button class="load-older" id="load-older">Load earlier messages</button>` : '';
  const thread = (data.messages || []).map(renderMessage).join('');
  const running = (data.runs || []).some(r => r.status === 'running' || r.status === 'waiting' || r.status === 'queued');
  $('#conversation').innerHTML = olderButton + (parent ? `<div class="team-chat-note">${botAvatar(bot,'avatar-small')} ${esc(bot.name)} · ${bot.report_only_to_orchestrator?'Reports only to':'Assigned to'} ${esc(parent.name)}. You can work with this bot directly.${report?' Latest report delivered.':''}</div>` : '')
    + (!thread && !data.has_more && !running ? renderChatIntro(bot) : '')
    + thread
    + renderArtifactStrip(artifacts);
  layoutThread(); markArrivals(id);
  window.threadData = data;
  if (typeof decorateThread === 'function') decorateThread(data);
  const run = (data.runs || [])[0];
  if (run?.error) $('#conversation').insertAdjacentHTML('beforeend', `<div class="run-error" role="alert"><strong>${esc(botDisplayName(bot))} couldn’t finish that reply.</strong><span>${esc(run.error)}</span>${run.status!=='running'&&run.status!=='waiting'?`<div class="run-error-actions"><button type="button" class="primary" data-retry-failed="${esc(run.id)}">Try again</button><button type="button" data-open-bot-model="${esc(bot?.id||'')}">Check its model</button></div>`:''}</div>`);
  if (run && run.status !== 'running' && run.status !== 'waiting') $('#conversation').insertAdjacentHTML('beforeend', `<div class="run-status">${esc(run.status)} · ${Math.max(0,(run.finished-run.started)).toFixed(1)}s${run.usage?.output_tokens?' · '+run.usage.output_tokens+' output tokens':''}</div>`);
  if (run?.resumable) {
    $('#conversation').insertAdjacentHTML('beforeend', `<div class="run-recovery"><p>This run was interrupted. Resume continues from the saved step; a tool call that was in flight is marked unknown instead of being replayed.</p><button class="primary" id="resume-run" type="button">Resume interrupted work</button></div>`);
    $('#resume-run').onclick = safe(async () => {
      $('#resume-run').disabled = true;
      await api('resume', {id: run.id});
      toast('Resuming interrupted work.');
      await openChat(currentChat);
    });
  }
  activeRun = (data.runs || []).find(r => r.status === 'running' || r.status === 'waiting') || null;
  document.querySelectorAll('[data-edit-message],[data-retry-run]').forEach(b=>b.disabled=!!activeRun);
  // While your last message is still being sent the button stays off, so a tap is never silently dropped.
  $('#send').disabled = !!activeRun || sending; $('#stop').hidden = !activeRun;
  renderChatPeer(); if (!$('#chat-history').hidden && !$('#chat-history .history-rename')) renderChatHistory();
  bindMessageActions(); bindQuestionCard();
  if (data.has_more) $('#load-older').onclick = safe(async () => {
    const older = await api('chats/' + encodeURIComponent(id) + '?limit=500&before=' + encodeURIComponent(data.before));
    if (request !== chatRequest || currentChat !== id) return;
    const holder = document.createElement('div'); holder.innerHTML = older.messages.map(renderMessage).join('');
    const first = $('#conversation').querySelector('.message');
    while (holder.firstChild) $('#conversation').insertBefore(holder.firstChild, first);
    layoutThread(); markArrivals(currentChat);
    window.threadData = {...window.threadData, messages:[...(older.messages||[]), ...(window.threadData?.messages||[])], has_more:older.has_more, before:older.before};
    if (typeof decorateThread === 'function') decorateThread(window.threadData);
    bindMessageActions();
    if (!older.has_more) $('#load-older')?.remove(); else data.before = older.before;
  });
  const draft = readDraft(id) || data.draft;
  if (draft && switching && composerEpoch === typedAt) {
    $('#prompt').value = draft.body || '';
    attachments = Array.isArray(draft.attachments) ? draft.attachments : [];
    renderAttachments();
  }
  syncComposerHeight();
  stickBottom = true; scrollBottom();
  renderChatList(); updateConnectionLabel();
  if (opts.route !== false) setRoute('chat', id);
  if (activeRun && follow) followRun(activeRun.id);
  const waiting = pendingQuestions.get(id) || (await api('questions').catch(() => ({questions:[]}))).questions.find(q => q.chat_id === id);
  if (waiting) { pendingQuestions.set(id, waiting); refreshQuestionCard(waiting); }
}

welcome = function() {
  flushDraftSoon();
  $('#prompt').value = ''; attachments = []; renderAttachments(); syncComposerHeight();
  currentChat = null; activeRun = null;
  $('#send').disabled = false; $('#stop').hidden = true;
  $('#chat-workspace').textContent = state?.settings?.workspace || '';
  $('#export-chat').hidden = true; $('#archive-chat').hidden = true;
  $('#conversation').innerHTML = `<div class="welcome"><div class="eyebrow">A LITTLE LESS FRICTION. A LOT MORE FLOYD.</div><h1>Your next idea.<br><em>Already in motion.</em></h1><p>A personal assistant that works where you do. Connect your models, bring your tools, and make something happen.</p><div class="suggestions"><button class="suggestion" data-prompt="Explore my workspace and tell me what projects are here."><span>⌘</span><strong>Build something</strong><small>Explore a project or work on code</small></button><button class="suggestion" data-prompt="Help me turn an idea into a concrete plan."><span>↗</span><strong>Think it through</strong><small>Make a plan and find your next step</small></button><button class="suggestion" data-prompt="List the files in my workspace and help me find what I need."><span>▤</span><strong>Work with my files</strong><small>Read, organize, and create locally</small></button></div><div class="workspace-strip"><span>LOCAL WORKSPACE</span> Connected to your computer</div></div>`;
  $('#conversation').querySelectorAll('[data-prompt]').forEach(b => b.onclick = () => { $('#prompt').value = b.dataset.prompt; $('#prompt').focus(); });
  attachments = [];
  const draft = readDraft(null); if (draft) { $('#prompt').value = draft.body || ''; attachments = draft.attachments || []; }
  renderAttachments();
  syncComposerHeight();
  renderChatList(); updateConnectionLabel(); renderChatPeer();
};

/* Conversation thread: iMessage-style bubbles. The bot speaks on the left, you on the right. */
let threadSeen = {chat:null, ids:new Set()};
let chatReturnView = 'dashboard';
const chatPeerBot = () => state?.bots?.find(b => b.id === (state.chats.find(c => c.id === currentChat)?.bot_id || $('#bot-select').value));
function clockTime(ts) {
  if (!ts) return '';
  return new Date(ts * 1000).toLocaleTimeString([], {hour:'numeric', minute:'2-digit'});
}
function dayKey(ts) { const d = new Date(ts * 1000); return d.getFullYear() + '-' + d.getMonth() + '-' + d.getDate(); }
function dayLabel(ts) {
  const d = new Date(ts * 1000), today = new Date(), yesterday = new Date(Date.now() - 86400000);
  if (dayKey(ts) === dayKey(today / 1000)) return 'Today';
  if (dayKey(ts) === dayKey(yesterday / 1000)) return 'Yesterday';
  const sameYear = d.getFullYear() === today.getFullYear();
  return d.toLocaleDateString([], sameYear ? {weekday:'long', month:'long', day:'numeric'} : {month:'long', day:'numeric', year:'numeric'});
}
function botDisplayName(b) { return typeof shortName === 'function' ? shortName(b) : (b?.name || 'Floyd'); }
function botRole(b) { return typeof roleFor === 'function' ? roleFor(b) : (b?.is_orchestrator ? 'Orchestrator' : 'Assistant'); }

function isImageAttachment(a) { return /^image\//.test(a?.mime || '') || /\.(png|jpe?g|gif|webp|heic|avif)$/i.test(a?.name || ''); }
function attachmentURL(a) { return a?.path ? '/api/file-download?path=' + encodeURIComponent(a.path) : ''; }
function thumbIcon(down) {
  return `<svg viewBox="0 0 20 20" width="15" height="15" aria-hidden="true" ${down?'style="transform:scaleY(-1)"':''}><path d="M6.5 9 9.6 2.8c.9 0 1.9.8 1.7 2.1L10.8 8h4.4c1 0 1.8.9 1.6 1.9l-1.1 6c-.2.8-.9 1.3-1.7 1.3H6.5V9Zm0 0H3.6v8.2h2.9" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linejoin="round"/></svg>`;
}
function renderMessage(m) {
  const created = Number(m.created) || 0;
  if (m.role === 'tool') {
    const failed = toolFailed(m.content) || m.status === 'error';
    const result = m.tool_result || {};
    return `<article class="message tool-message ${failed?'failed':''}" data-side="bot" data-created="${created}" data-message-id="${esc(m.id||'')}"><details class="tool-card"><summary><span class="tool-mark" aria-hidden="true">${failed?'✕':'✓'}</span>${failed?'Could not finish: ':''}${esc(toolLabel(m.name))}${m.status==='unknown'?' · outcome unknown':''}</summary><pre>${esc(m.content)}</pre>${result.artifact_path?`<p class="artifact-link">Saved result: <a href="/api/file-download?path=${encodeURIComponent(result.artifact_path)}" download>open artifact</a></p>`:''}</details></article>`;
  }
  const user = m.role === 'user';
  const text = String(m.content || '');
  const files = m.attachments || [];
  if (!user && !text.trim() && !m.reasoning && !files.length) return '';
  const b = state.bots.find(x => x.id === (m.bot_id || state.chats.find(c => c.id === currentChat)?.bot_id));
  const actions = user
    ? `<div class="message-actions"><button data-edit-message="${esc(m.id||'')}" data-message-text="${esc(text)}">Edit</button><button data-fork-message="${esc(m.id||'')}">Fork</button></div>`
    : `<div class="message-actions"><button data-copy-message>Copy</button>${m.tool_calls||!m.run_id?'':`<button data-retry-run="${esc(m.run_id)}" title="Ask again. The current reply is kept as an earlier version.">Retry</button>`}<button data-fork-message="${esc(m.id||'')}">Fork</button><button data-share-message="${esc(m.id||'')}">Share</button><button data-voice-speak hidden>Read aloud</button><button class="feedback" data-feedback="up" data-feedback-message="${esc(m.id||'')}" aria-pressed="false" aria-label="Good reply" title="Good reply">${thumbIcon(false)}</button><button class="feedback" data-feedback="down" data-feedback-message="${esc(m.id||'')}" aria-pressed="false" aria-label="Bad reply" title="Bad reply">${thumbIcon(true)}</button></div>`;
  const reasoning = m.reasoning ? `<details class="reasoning"><summary>Reasoning</summary><pre>${esc(m.reasoning)}</pre></details>` : '';
  const when = created ? `<time datetime="${new Date(created*1000).toISOString()}">${esc(clockTime(created))}</time>` : '';
  const label = user
    ? `<div class="message-label"><span class="sr-only">You</span>${when}${m.partial?'<span>Partial</span>':''}</div>`
    : `<div class="message-label"><span class="sender">${esc(botDisplayName(b))}</span>${when}${m.partial?'<span>Partial response</span>':''}</div>`;
  const avatar = user ? '' : `<div class="bubble-avatar" aria-hidden="true">${botAvatar(b,'avatar-small')}</div>`;
  const images = files.filter(isImageAttachment), others = files.filter(a => !isImageAttachment(a));
  const gallery = images.length ? `<div class="attachment-gallery">${images.map(a=>`<a class="attachment-thumb" href="${esc(attachmentURL(a))}" target="_blank" rel="noopener" title="${esc(a.name)}"><img src="${esc(attachmentURL(a))}" alt="${esc(a.name)}" loading="lazy"></a>`).join('')}</div>` : '';
  const bubble = text.trim() || others.length
    ? `<div class="bubble">${text.trim()?`<div class="message-content">${messageContent(text,m.role)}</div>`:''}${others.map(a=>`<small class="attachment-line">▤ ${esc(a.name)}</small>`).join('')}</div>`
    : '';
  return `<article class="message ${esc(m.role)}" data-side="${user?'user':'bot'}" data-created="${created}" data-message-id="${esc(m.id||'')}" data-run-id="${esc(m.run_id||'')}">${avatar}<div class="bubble-body">${label}${reasoning}${gallery}${bubble}${actions}</div></article>`;
}

/* Group consecutive messages, add day dividers and decide which bubble carries the tail and avatar. */
function layoutThread() {
  const root = $('#conversation'); if (!root) return;
  root.querySelectorAll(':scope > .day-divider').forEach(n => n.remove());
  const items = [...root.querySelectorAll(':scope > .message[data-side]')];
  let prev = null, prevDay = '';
  items.forEach((el, i) => {
    const created = Number(el.dataset.created) || 0;
    const day = created ? dayKey(created) : prevDay;
    if (created && day !== prevDay) {
      const divider = document.createElement('div');
      divider.className = 'day-divider'; divider.setAttribute('role', 'separator');
      divider.innerHTML = `<span>${esc(dayLabel(created))}</span>`;
      el.before(divider); prev?.classList.add('tail'); prev = null;
    }
    prevDay = day || prevDay;
    const prevCreated = Number(prev?.dataset.created) || 0;
    const continued = !!prev && prev.dataset.side === el.dataset.side && (!created || !prevCreated || created - prevCreated < 300);
    el.classList.toggle('continued', continued);
    if (prev) prev.classList.toggle('tail', !continued);
    prev = el;
    if (i === items.length - 1) el.classList.add('tail');
  });
  // Tool steps sit inside the bot's turn; the avatar belongs to the last bot bubble of each turn.
  items.forEach(el => el.classList.remove('has-avatar'));
  let turn = [];
  const flush = () => { const speaker = [...turn].reverse().find(n => !n.classList.contains('tool-message')); speaker?.classList.add('has-avatar'); turn = []; };
  items.forEach(el => { if (el.dataset.side !== 'bot' || (turn.length && !el.classList.contains('continued'))) flush(); if (el.dataset.side === 'bot') turn.push(el); });
  flush();
}

function markArrivals(chatId) {
  const ids = [...document.querySelectorAll('#conversation > .message[data-message-id]')].map(n => n.dataset.messageId).filter(Boolean);
  if (threadSeen.chat === chatId) {
    document.querySelectorAll('#conversation > .message.user[data-message-id]').forEach(n => {
      if (n.dataset.messageId && !threadSeen.ids.has(n.dataset.messageId)) n.classList.add('arrive');
    });
  }
  threadSeen = {chat:chatId, ids:new Set(ids)};
}

function renderChatPeer() {
  const peer = $('#chat-peer'); if (!peer || !state) return;
  $('#chat-view')?.classList.toggle('is-new', !currentChat);
  const bot = chatPeerBot();
  const chat = state.chats.find(c => c.id === currentChat);
  const choice = chosenModel(bot?.id, chat);
  const working = !!activeRun || [...activeRuns.values()].some(r => r.chat_id === currentChat && currentChat);
  const status = working ? 'Working on it' : (choice.provider && choice.model ? choice.model : 'Choose a model in Models & costs');
  peer.innerHTML = bot ? `<button type="button" class="peer-card" data-peer-profile="${esc(bot.id)}" title="Open ${esc(bot.name)}’s profile">${botAvatar(bot,'peer-avatar')}<span class="peer-text"><strong>${esc(botDisplayName(bot))}</strong><small class="${working?'is-working':''}">${working?'<i class="peer-pulse" aria-hidden="true"></i>':''}${esc(status)}</small></span></button>` : '';
  peer.querySelector('[data-peer-profile]')?.addEventListener('click', () => {
    if (typeof selectedStaff === 'undefined') return view('bots');
    selectedStaff = bot.id; staffTab = 'overview'; view('bot-detail');
  });
}

function starterPrompts(bot) {
  const skills = String(bot?.card_skills || '').split(/[,;\n]/).map(x => x.trim()).filter(Boolean).slice(0, 2);
  const list = skills.map(x => 'Help me with ' + x.charAt(0).toLowerCase() + x.slice(1));
  list.push('What can you help me with?', 'Look through my workspace and tell me what you find');
  return [...new Set(list)].slice(0, 3);
}
function renderChatIntro(bot) {
  const mission = bot?.card_mission || '';
  const starters = starterPrompts(bot).map(p => `<button type="button" class="starter" data-starter="${esc(p)}">${esc(p)}</button>`).join('');
  return `<div class="chat-intro">${botAvatar(bot,'intro-avatar')}<h2>${esc(bot?.name || 'Floyd')}</h2><p class="intro-role">${esc(botRole(bot))}</p>${mission?`<p class="intro-mission">${esc(mission)}</p>`:''}<div class="starters" aria-label="Ways to start">${starters}</div></div>`;
}

/* This bot's conversations, opened from the chat header. */
function renderChatHistory() {
  const panel = $('#chat-history'); if (!panel || !state) return;
  const bot = chatPeerBot();
  const chats = (state.chats || []).filter(c => c.bot_id === bot?.id && !c.archived).sort((a,b) => b.updated - a.updated);
  const when = ts => typeof timeAgo === 'function' ? timeAgo(ts) : new Date(ts*1000).toLocaleDateString();
  panel.innerHTML = `<div class="history-head"><strong>Chats with ${esc(botDisplayName(bot))}</strong><button type="button" data-history-close aria-label="Close conversations">×</button></div><button type="button" class="history-new" data-history-new><span aria-hidden="true">＋</span> New conversation</button><div class="history-list">${chats.map(c => {
    const busy = [...activeRuns.values()].some(r => r.chat_id === c.id);
    return `<button type="button" data-history-chat="${esc(c.id)}" class="${c.id===currentChat?'active':''}" ${c.id===currentChat?'aria-current="true"':''}><span>${esc(c.title || 'New conversation')}</span><small>${busy?'Working · ':''}${esc(when(c.updated))}</small></button>`;
  }).join('') || '<p class="history-empty">No earlier conversations with this bot.</p>'}</div>`;
  panel.querySelector('[data-history-close]').onclick = () => setChatHistory(false);
  panel.querySelector('[data-history-new]').onclick = safe(startChatWithPeer);
  panel.querySelectorAll('[data-history-chat]').forEach(b => b.onclick = safe(async () => { setChatHistory(false); await openChat(b.dataset.historyChat); }));
}
function setChatHistory(open) {
  const panel = $('#chat-history'); if (!panel) return;
  if (open) { renderChatHistory(); panel.style.top = ($('#chat-view .chat-toolbar')?.offsetHeight || 64) + 'px'; }
  panel.hidden = !open;
  $('#chat-history-toggle')?.setAttribute('aria-expanded', String(open));
  $('#chat-view')?.classList.toggle('history-open', open);
  if (open) (panel.querySelector('#history-search') || panel.querySelector('[data-history-new]'))?.focus();
}
async function startChatWithPeer() {
  const bot = chatPeerBot(); if (!bot) return;
  setChatHistory(false);
  if (currentChat && !document.querySelector('#conversation > .message[data-side]') && !activeRun) { $('#prompt').focus(); return; }
  const c = await api('chats', {bot_id:bot.id, ...(!currentChat && typeof pendingFor === 'function' && pendingFor(bot.id) || {})});
  window.pendingModel = null;
  await refresh(); await openChat(c.id); $('#prompt').focus();
}

/* Edit a message in place, then resend it. */
function editInPlace(button) {
  if (activeRun) { toast('Stop the current reply before editing.'); return; }
  const article = button.closest('.message'); let bubble = article?.querySelector('.bubble');
  if (!article || article.classList.contains('editing')) return;
  let added = false;
  if (!bubble) { bubble = document.createElement('div'); bubble.className = 'bubble'; (article.querySelector('.message-actions') || article.querySelector('.bubble-body').lastChild).before(bubble); added = true; }
  const original = button.dataset.messageText ?? article.querySelector('.message-content')?.innerText ?? '';
  const saved = bubble.innerHTML;
  article.classList.add('editing');
  bubble.innerHTML = `<label class="sr-only" for="edit-${esc(button.dataset.editMessage)}">Edit your message</label><textarea class="edit-box" id="edit-${esc(button.dataset.editMessage)}" rows="3">${esc(original)}</textarea><div class="edit-actions"><button type="button" data-edit-cancel>Cancel</button><button type="button" class="primary" data-edit-save>Save & resend</button></div>`;
  const box = bubble.querySelector('textarea');
  const fit = () => { box.style.height = 'auto'; box.style.height = Math.min(320, box.scrollHeight) + 'px'; };
  fit(); box.addEventListener('input', fit); box.focus(); box.setSelectionRange(box.value.length, box.value.length);
  const cancel = () => { if (added) bubble.remove(); else bubble.innerHTML = saved; article.classList.remove('editing'); };
  const save = safe(async () => {
    const content = box.value.trim(); if (!content) return toast('Write something before resending.');
    if (content === original.trim()) return cancel();
    const run = await api('message-edit', {message_id:button.dataset.editMessage, content, mode:$('#mode').value});
    await refresh(); await openChat(currentChat, false); followRun(run.id);
  });
  bubble.querySelector('[data-edit-cancel]').onclick = cancel;
  bubble.querySelector('[data-edit-save]').onclick = save;
  box.addEventListener('keydown', e => {
    if (e.key === 'Escape') { e.preventDefault(); cancel(); }
    if (e.key === 'Enter' && !e.shiftKey && !e.isComposing) { e.preventDefault(); save(); }
  });
}

function renderArtifactStrip(artifacts) {
  if (!artifacts?.length) return '';
  return `<section class="artifact-strip" aria-label="Artifacts from this conversation"><div class="section-label">ARTIFACTS <button data-open-library>Open library ↗</button></div><div class="artifact-row">${artifacts.slice(0,8).map(a=>`<a class="artifact-card" href="${esc(a.url)}"><span>${a.mime?.startsWith('image/')?'◫':a.mime==='application/pdf'?'▤':'◇'}</span><strong>${esc(a.title||'Artifact')}</strong><small>${esc(a.mime||'')}</small></a>`).join('')}</div></section>`;
}

function bindMessageActions() {
  document.querySelectorAll('[data-copy-message]').forEach(b => b.onclick = safe(async () => {
    const article = b.closest('.message'); const source = article?.querySelector('.message-content');
    const text = source ? renderedText(source) : '';
    await navigator.clipboard.writeText(text); toast('Copied.');
  }));
  document.querySelectorAll('[data-fork-message]').forEach(b => b.onclick = safe(async () => {
    if (!currentChat) return;
    const chat = await api('fork', {chat_id:currentChat, message_id:b.dataset.forkMessage});
    await refresh(); await openChat(chat.id); toast('Conversation forked.');
  }));
  document.querySelectorAll('[data-edit-message]').forEach(b => b.onclick = () => editInPlace(b));
  document.querySelectorAll('[data-retry-run]').forEach(b => b.onclick = safe(async () => {
    if (activeRun) { toast('Stop the current run before retrying.'); return; }
    if (!b.dataset.retryRun) return;
    const run = await api('retry', {id:b.dataset.retryRun});
    await refresh(); await openChat(currentChat, false); followRun(run.id);
  }));
  document.querySelectorAll('[data-open-library]').forEach(b => b.onclick = () => view('library'));
  document.querySelectorAll('[data-retry-failed]').forEach(b => b.onclick = safe(async () => {
    if (b.disabled) return;
    b.disabled = true;
    const run = await api('retry', {id:b.dataset.retryFailed});
    await refresh(); await openChat(currentChat, false); followRun(run.id);
  }));
  document.querySelectorAll('[data-open-bot-model]').forEach(b => b.onclick = () => {
    if (typeof selectedStaff === 'undefined' || !b.dataset.openBotModel) return view('models');
    selectedStaff = b.dataset.openBotModel; staffTab = 'model'; view('bot-detail');
  });
  document.querySelectorAll('[data-starter]').forEach(b => b.onclick = () => {
    $('#prompt').value = b.dataset.starter; $('#prompt').dispatchEvent(new Event('input', {bubbles:true})); $('#prompt').focus();
  });
}

async function renderQuestionCard(chatId) {
  const data = await api('questions').catch(() => ({questions:[]}));
  const question = (data.questions || []).find(q => q.chat_id === chatId);
  if (!question) return '';
  pendingQuestions.set(chatId, question);
  return `<section class="question-card" data-question-id="${esc(question.id)}"><div class="eyebrow">FLOYD IS WAITING</div><h3>${esc(question.question)}</h3><div class="row">${(question.options||[]).map(o=>`<button data-answer-option="${esc(o)}">${esc(o)}</button>`).join('')}</div><label class="field">Answer<input id="question-answer" placeholder="Type your answer"></label><button class="primary" data-answer-submit>Send answer</button></section>`;
}
function refreshQuestionCard(question) {
  const existing = document.querySelector('[data-question-id]'); if (existing) existing.remove();
  if (!question) return;
  const section = document.createElement('section'); section.className='question-card'; section.dataset.questionId=question.id; section.dataset.runId=question.run_id;
  section.innerHTML = `<div class="eyebrow">FLOYD IS WAITING</div><h3>${esc(question.question)}</h3><div class="row">${(question.options||[]).map(o=>`<button data-answer-option="${esc(o)}">${esc(o)}</button>`).join('')}</div><label class="field">Answer<input id="question-answer" placeholder="Type your answer"></label><button class="primary" data-answer-submit>Send answer</button>`;
  $('#conversation').append(section); bindQuestionCard();
}
function bindQuestionCard() {
  document.querySelectorAll('[data-answer-option]').forEach(b => b.onclick = () => { $('#question-answer').value = b.dataset.answerOption; });
  document.querySelectorAll('[data-answer-submit]').forEach(b => b.onclick = safe(async () => {
    const section = b.closest('[data-question-id]'); const answer = section.querySelector('#question-answer').value.trim();
    if (!answer) return toast('Type an answer first.');
    const runId = section.dataset.runId || activeRun?.id;
    const run = await api('answer', {id:runId, answer});
    section.remove(); pendingQuestions.delete(currentChat); await refresh(); followRun(run.id);
  }));
}

async function send() {
  if (sending) return;
  const promptText = $('#prompt').value.trim(); if (!promptText) return;
  sending = true; $('#send').disabled = true;
  const files = attachments, mode = $('#mode').value, botId = $('#bot-select').value;
  try {
    let chatId = currentChat, createdFromWelcome = false;
    if (!chatId) { const c = await api('chats', {bot_id:botId, ...((typeof pendingFor === 'function' && pendingFor(botId)) || {})}); window.pendingModel = null; chatId = c.id; currentChat = chatId; createdFromWelcome = true; }
    const run = await api('run', {chat_id:chatId, prompt:promptText, mode, attachments:files});
    if (pendingDraft && (pendingDraft.chatId === chatId || (createdFromWelcome && pendingDraft.chatId == null))) {
      clearTimeout(draftTimer); draftTimer = null; pendingDraft = null;
    }
    clearDraft(chatId);
    if (createdFromWelcome) clearDraft(null);
    if (currentChat === chatId) {
      $('#prompt').value = ''; attachments = []; renderAttachments(); syncComposerHeight();
    }
    await refresh();
    if (currentChat === chatId) { await openChat(chatId, false); followRun(run.id); }
  } catch (e) { $('#send').disabled = false; throw e; }
  finally { sending = false; if (currentChat) $('#send').disabled = !!activeRun; }
}

function ensureLive(runId) {
  let article = document.getElementById('live-' + runId);
  if (!article) {
    $('#conversation .chat-intro')?.remove();
    const bot = chatPeerBot();
    $('#conversation').insertAdjacentHTML('beforeend', `<article class="message assistant live-message arrive" data-side="bot" data-created="${Date.now()/1000}" id="live-${esc(runId)}"><div class="bubble-avatar" aria-hidden="true">${botAvatar(bot,'avatar-small')}</div><div class="bubble-body"><div class="message-label"><span class="sender">${esc(botDisplayName(bot))}</span><span class="live-status">Working</span></div><div class="reasoning live-reasoning" hidden></div><div class="bubble"><div class="typing" role="img" aria-label="${esc(botDisplayName(bot))} is typing"><i></i><i></i><i></i></div><div class="message-content"></div></div><div class="live-tools"></div></div></article>`);
    article = document.getElementById('live-' + runId);
    layoutThread(); renderChatPeer();
    if (stickBottom) scrollBottom();
  }
  return article;
}

const liveFrames = new Map();
function renderLive(runId) {
  if (liveFrames.has(runId)) return;
  const frame = typeof requestAnimationFrame === 'function' && !document.hidden ? requestAnimationFrame : (fn => setTimeout(fn, 16));
  liveFrames.set(runId, frame(() => { liveFrames.delete(runId); renderLiveNow(runId); }));
}
function renderLiveNow(runId) {
  if (currentChat && activeRuns.get(runId)?.chat_id !== currentChat) return;
  const article = ensureLive(runId); const buffer = runBuffers.get(runId) || {text:'', reasoning:'', tools:[]};
  markdownStreaming = true;
  try { article.querySelector('.message-content').innerHTML = messageContent(buffer.text, 'assistant'); }
  finally { markdownStreaming = false; }
  article.classList.toggle('has-text', !!buffer.text.trim());
  const reasoning = article.querySelector('.live-reasoning');
  reasoning.hidden = !buffer.reasoning; reasoning.innerHTML = buffer.reasoning ? `<details class="reasoning" open><summary>Reasoning</summary><pre>${esc(buffer.reasoning)}</pre></details>` : '';
  article.querySelector('.live-tools').innerHTML = buffer.tools.slice(-6).map(t => `<div class="tool-line ${t.ok===false?'failed':''}">${t.ok===false?'✕':'↳'} ${esc(t.label)}${t.status?' · '+esc(t.status):''}</div>`).join('');
  const status = article.querySelector('.live-status');
  if (status) status.textContent = buffer.error ? 'Stopped by an error' : buffer.tools.some(t => t.status === 'working') ? 'Using tools' : buffer.text ? 'Writing' : 'Working';
  if (stickBottom) scrollBottom();
}

function handleRunEvent(runId, type, data) {
  const buffer = runBuffers.get(runId) || {text:'', reasoning:'', tools:[]};
  runBuffers.set(runId, buffer);
  if (type === 'delta') buffer.text += data.text || '';
  if (type === 'reasoning_delta') buffer.reasoning += data.text || '';
  if (type === 'tool_start') buffer.tools.push({label:toolLabel(data.name), status:'working'});
  if (type === 'tool_result') {
    const last = [...buffer.tools].reverse().find(t => t.label === toolLabel(data.name) && t.status === 'working');
    if (last) { last.status = data.ok === false ? 'failed' : 'done'; last.ok = data.ok; }
    else buffer.tools.push({label:toolLabel(data.name), status:data.ok === false ? 'failed' : 'done', ok:data.ok});
    announce(toolLabel(data.name) + (data.ok === false ? ' failed.' : ' finished.'));
  }
  if (type === 'question') { pendingQuestions.set(data.chat_id, data); refreshQuestionCard(data); announce('Floyd is waiting for your answer.'); }
  if (type === 'error') { buffer.error = data.message; announce('Floyd hit an error: ' + data.message); }
  if (type === 'waiting') { activeRun = data; announce('Floyd is waiting for your answer.'); }
  if (type === 'run') {
    const run = data; if (run.status === 'running' || run.status === 'queued') activeRuns.set(runId, run);
    if (['complete','error','cancelled','interrupted'].includes(run.status)) {
      activeRuns.delete(runId);
      announce('Floyd ' + run.status + '.');
      if (run.chat_id === currentChat && currentView === 'chat') safe(async () => { await refresh(); await openChat(currentChat, false); })();
    }
  }
  if (type === 'done') {
    activeRuns.delete(runId);
    closeRunSource(runId);
    if (data?.naming && typeof watchNaming === 'function') safe(watchNaming)(runId, data.chat_id);
    if (data.chat_id === currentChat && currentView === 'chat') safe(async () => { await refresh(); await openChat(currentChat, false); })();
    else { toast('A background reply finished.'); safe(async () => { await refresh(); if (currentView === 'chat' && currentChat) await openChat(currentChat, false); })(); }
  }
  if (data?.chat_id) activeRuns.set(runId, {...(activeRuns.get(runId)||{}), chat_id:data.chat_id});
  if (currentChat && (activeRuns.get(runId)?.chat_id === currentChat || !activeRuns.get(runId)?.chat_id)) renderLive(runId);
}

function followRun(runId) {
  closeRunSource(runId);
  activeRuns.set(runId, activeRuns.get(runId) || {id:runId, chat_id:currentChat, status:'running'});
  runBuffers.set(runId, runBuffers.get(runId) || {text:'', reasoning:'', tools:[]});
  activeRun = activeRuns.get(runId);
  $('#send').disabled = true; $('#stop').hidden = false;
  ensureLive(runId);
  let lastSeq = 0;
  try {
    const source = new EventSource('/api/runs/' + encodeURIComponent(runId) + '/stream');
    runSources.set(runId, source);
    source.addEventListener('run', e => { try { handleRunEvent(runId, 'run', JSON.parse(e.data)); } catch {} });
    for (const type of ['delta','reasoning_delta','tool_start','tool_result','question','error','waiting','done']) {
      source.addEventListener(type, e => {
        // The stream sends each stored event as {seq, type, data}; the handler takes its data, as the poll path does.
        try { const event = JSON.parse(e.data); const data = event && typeof event === 'object' && 'seq' in event && 'data' in event ? event.data : event; lastSeq = Number(e.lastEventId) || lastSeq; handleRunEvent(runId, type, data); } catch {}
      });
    }
    source.onerror = () => {
      source.close(); runSources.delete(runId);
      if (!activeRuns.has(runId)) return;
      setTimeout(() => pollRun(runId, lastSeq), 700);
    };
  } catch { pollRun(runId, 0); }
}

function closeRunSource(runId) {
  if (runId) { runSources.get(runId)?.close(); runSources.delete(runId); return; }
  for (const source of runSources.values()) source.close();
  runSources.clear();
}

async function pollRun(runId, after=0) {
  if (!activeRuns.has(runId)) activeRuns.set(runId, {id:runId, chat_id:currentChat, status:'running'});
  while (runSources.has(runId) === false && activeRuns.has(runId)) {
    try {
      const data = await api('events/' + runId + '?after=' + after);
      for (const event of data.events || []) { after = event.seq; handleRunEvent(runId, event.type, event.data); }
      if (data.run) handleRunEvent(runId, 'run', data.run);
      if (data.run && ['complete','error','cancelled','interrupted'].includes(data.run.status)) {
        activeRuns.delete(runId); if (data.run.chat_id === currentChat) { await refresh(); await openChat(currentChat, false); } break;
      }
    } catch (e) { toast(e.message); }
    await new Promise(r => setTimeout(r, 700));
  }
}

async function refreshNotifications() {
  try {
    const data = await api('notifications?limit=8');
    const unread = data.unread || 0;
    const bell = $('#notification-bell'); if (!bell) return;
    bell.querySelectorAll('.notification-badge').forEach(node => node.remove());
    if (unread) bell.insertAdjacentHTML('beforeend', `<span class="badge notification-badge">${unread}</span>`);
    bell.setAttribute('aria-label', unread ? unread + ' unread notifications' : 'Notifications');
    window.__notifications = data.notifications || [];
  } catch {}
}
function updateUnreadBadge() {
  const count = [...activeRuns.values()].filter(r => r.status === 'running').length;
  const nav = document.querySelector('[data-view="chat"]'); if (!nav) return;
  nav.classList.toggle('has-active-run', count > 0);
  if (count) nav.setAttribute('aria-label', 'Conversations · ' + count + ' working'); else nav.removeAttribute('aria-label');
}
function openNotifications() {
  const items = window.__notifications || [];
  dialog(`<h2>Notifications</h2><p>Completed runs, scheduled work, and questions that need you.</p><div class="notification-list">${items.map(n=>`<button class="notification-item ${n.read?'':'unread'}" data-notification="${esc(n.id)}" ${n.chat_id?`data-notification-chat="${esc(n.chat_id)}"`:''}><strong>${esc(n.title)}</strong><small>${esc(n.body)} · ${timeAgo(n.created)}</small></button>`).join('')||'<p>Nothing yet.</p>'}</div><div class="row"><button id="notifications-read" type="button">Mark all read</button><button id="notifications-clear-read" type="button">Clear read</button><button id="notifications-clear-all" type="button" class="danger">Clear all…</button></div>`, async () => {});
  $('#editor-form [type=submit]').hidden = true;
  $('#notifications-read').onclick = safe(async () => { await api('notifications', {all:true}); refreshNotifications(); $('#editor').close(); });
  $('#notifications-clear-read').onclick = safe(async () => { await api('notifications', {clear:true, read_only:true}); await refreshNotifications(); openNotifications(); toast('Read notifications cleared.'); });
  $('#notifications-clear-all').onclick = () => {
    dialog(`<h2>Clear all notifications?</h2><p>This removes the notification list only. Conversations, runs, tasks and results are unchanged.</p>`, async () => {
      await api('notifications', {clear:true});
      await refreshNotifications();
      toast('Notifications cleared.');
    });
    $('#editor-form [type=submit]').textContent = 'Clear all';
    $('#editor-form [type=submit]').classList.add('danger-fill');
  };
  document.querySelectorAll('[data-notification-chat]').forEach(b => b.onclick = safe(async () => { await api('notifications', {id:b.dataset.notification}); $('#editor').close(); await refresh(); openChat(b.dataset.notificationChat); }));
}

async function renderTasks() {
  const data = await api('tasks');
  if (currentView !== 'tasks') return;
  $('#tasks-view').innerHTML = `<div class="page-intro"><div><h1>Tasks</h1><p>Durable work created by you or an orchestrator. Tasks survive reloads and restarts.</p></div><div class="row"><button id="clear-finished-tasks">Clear finished</button><button class="primary" id="add-task">＋ New task</button></div></div><div class="task-board">${(data.tasks||[]).map(t=>`<article class="card task-card"><div class="row end"><span class="badge">${esc(t.status)}</span><small>${timeAgo(t.updated)}</small></div><h3>${esc(t.title)}</h3><p>${esc(t.instructions||'')}</p><small>${esc(state.bots.find(b=>b.id===t.assignee_id)?.name||'Unassigned')}</small><div class="actions">${t.chat_id?`<button data-task-chat="${esc(t.chat_id)}">Open work ↗</button>`:''}${t.status==='queued'?`<button data-task-run="${esc(t.id)}">Start</button>`:''}${t.run_id&&['running','waiting'].includes(t.status)?`<button data-task-stop="${esc(t.run_id)}">Cancel</button>`:''}<button data-delete-task="${esc(t.id)}" class="danger">Delete</button></div></article>`).join('')||'<div class="empty">No tasks yet.</div>'}</div>`;
  $('#add-task').onclick = () => dialog(`<h2>New task</h2>${field('Title','title','')}${textarea('Instructions','instructions','')}<label class="field">Bot<select name="assignee_id">${state.bots.map(b=>`<option value="${esc(b.id)}">${esc(b.name)}</option>`).join('')}</select></label>`, d=>api('tasks',{...d,bot_id:d.assignee_id}));
  document.querySelectorAll('[data-task-chat]').forEach(b=>b.onclick=()=>openChat(b.dataset.taskChat));
  document.querySelectorAll('[data-task-run]').forEach(b=>b.onclick=safe(async()=>{
    const data=await api('tasks'); const task=data.tasks.find(t=>t.id===b.dataset.taskRun); if(!task)return;
    const chat=await api('chats',{bot_id:task.assignee_id}); const run=await api('run',{chat_id:chat.id,prompt:task.instructions||task.title,mode:'chat'});
    await api('tasks',{id:task.id,status:'running',chat_id:chat.id,run_id:run.id}); await refresh(); openChat(chat.id); followRun(run.id);
  }));
  $('#clear-finished-tasks').onclick = () => { dialog('<h2>Clear finished tasks?</h2><p>This permanently removes completed, failed and cancelled tasks. Queued and running tasks stay.</p>', async () => { const r=await api('tasks',{clear:'finished'}); toast(r.deleted+' task'+(r.deleted===1?'':'s')+' cleared.'); }); $('#editor-form [type=submit]').textContent='Clear finished'; $('#editor-form [type=submit]').classList.add('danger-fill'); };
  document.querySelectorAll('[data-delete-task]').forEach(b=>b.onclick=()=>{const t=data.tasks.find(t=>t.id===b.dataset.deleteTask);if(!t)return;dialog(`<h2>Delete ${esc(t.title)}?</h2><p>This permanently removes the task. Any conversation it started remains.</p>`,async()=>{await api('tasks',{id:t.id,delete:true});});$('#editor-form [type=submit]').textContent='Delete task';$('#editor-form [type=submit]').classList.add('danger-fill');});
  document.querySelectorAll('[data-task-stop]').forEach(b=>b.onclick=safe(async()=>{await api('stop',{id:b.dataset.taskStop});toast('Stopping task…');await refresh();setTimeout(()=>renderTasks(),500);}));
}

async function renderLibrary() {
  const bot = $('#library-bot')?.value || selectedStaff || '';
  const data = await api('library' + (bot ? '?bot_id=' + encodeURIComponent(bot) : ''));
  if (currentView !== 'library') return;
  const tab = window.__libraryTab || 'all';
  const list = data[tab] || data.all || [];
  $('#library-view').innerHTML = `<div class="page-intro"><div><h1>Library</h1><p>Files, pages, screenshots, and media produced by your bots.</p></div><label class="field">Bot<select id="library-bot"><option value="">All bots</option>${state.bots.map(b=>`<option value="${esc(b.id)}" ${b.id===bot?'selected':''}>${esc(b.name)}</option>`).join('')}</select></label></div><div class="row"><button data-library-tab="all" aria-pressed="${tab==='all'}">All</button><button data-library-tab="pages" aria-pressed="${tab==='pages'}">Pages</button><button data-library-tab="media" aria-pressed="${tab==='media'}">Media</button></div><div class="library-grid">${list.map(a=>`<div class="library-item"><a class="library-card" href="${esc(a.url)}"><div class="library-preview">${a.thumb_url?`<img loading="lazy" src="${esc(a.thumb_url)}" alt="">`:'<span>▤</span>'}</div><strong>${esc(a.title||'Artifact')}</strong><small>${esc(a.mime||'')}${a.bytes?' · '+Math.round(a.bytes/1024)+' KB':''}</small></a><button type="button" class="danger" data-delete-artifact="${esc(a.id)}">Delete…</button></div>`).join('')||'<div class="empty">No artifacts yet. Files written by bots and screenshots appear here.</div>'}</div>`;
  $('#library-bot').onchange = e => { selectedStaff = e.target.value; window.__libraryTab = tab; renderLibrary(); };
  document.querySelectorAll('[data-library-tab]').forEach(b=>b.onclick=()=>{window.__libraryTab=b.dataset.libraryTab;renderLibrary();});
  document.querySelectorAll('[data-delete-artifact]').forEach(b=>b.onclick=()=>deleteArtifact(list.find(a=>a.id===b.dataset.deleteArtifact)));
}

function deleteArtifact(item){
  dialog(`<h2>Delete ${esc(item.title||'this artifact')}?</h2><p>This removes the library entry and its thumbnail.${item.path?` Optionally, the original file can move to your Mac’s Trash as well.`:' The artifact has no file on disk.'}</p>${item.path?`<label class="login-choice"><input type="checkbox" name="delete_file"> Also delete <code>${esc(item.path)}</code> (files outside FloydBot’s data folder move to the Trash)</label>`:''}`,async d=>{
    const result=await api('artifact-delete',{id:item.id,confirm:true,delete_file:d.delete_file==='on'});
    toast(result.trashed_to?'Artifact deleted and file moved to Trash.':result.file_deleted?'Artifact and its managed file deleted.':result.file_kept_shared?'Artifact removed; the file is still used by another Library entry.':d.delete_file==='on'?'Artifact removed; the file was not found.':'Artifact removed from the library.');
  });
  $('#editor-form [type=submit]').textContent='Delete artifact';
  $('#editor-form [type=submit]').classList.add('danger-fill');
}

function syncComposerHeight() {
  const el = $('#prompt'); if (!el) return;
  el.style.height = 'auto'; el.style.height = Math.min(200, Math.max(24, el.scrollHeight)) + 'px';
}

function scrollBottom() {
  const el = $('#conversation'); if (!el || !stickBottom) return;
  el.scrollTop = el.scrollHeight;
}

async function uploadFiles(files) {
  const targetChat = currentChat;
  for (const file of files) {
    const chip = document.createElement('span'); chip.className='attachment-chip'; chip.textContent='Uploading '+file.name+'…';
    $('#attachment-list').append(chip);
    await new Promise((resolve, reject) => {
      const xhr = new XMLHttpRequest();
      xhr.open('POST', '/api/upload');
      for (const [name, value] of Object.entries(profileHeaders())) xhr.setRequestHeader(name, value);
      xhr.setRequestHeader('X-Filename', encodeURIComponent(file.name));
      if (currentChat) xhr.setRequestHeader('X-Chat-Id', currentChat);
      xhr.setRequestHeader('Content-Type', file.type || 'application/octet-stream');
      xhr.onload = () => {
        try {
          const data = JSON.parse(xhr.responseText);
          if (profileRefused(xhr.status, data)) throw new Error('FloydBot is on another profile now. Reloading…');
          if (xhr.status >= 400) throw new Error(data.error || 'Upload failed');
          if (currentChat !== targetChat) { chip.remove(); throw new Error('The conversation changed. Attach the file again.'); }
          attachments.push({name:data.name, path:data.path, mime:data.mime, bytes:data.bytes, artifact_id:data.artifact?.id || ''});
          composerEpoch++; saveDraftSoon();
          chip.remove(); renderAttachments(); resolve();
        } catch (e) { chip.textContent = file.name + ' failed'; reject(e); }
      };
      xhr.onerror = () => { chip.textContent = file.name + ' failed'; reject(new Error('Upload failed')); };
      xhr.send(file);
    }).catch(e => toast(e.message));
  }
}

// Replace text-only attachment input and the mid-chat bot switch.
$('#file-input').accept = 'image/*,audio/*,video/*,.pdf,.docx,.xlsx,.txt,.md,.json,.csv,.zip';
$('#file-input').onchange = e => { uploadFiles([...e.target.files]); e.target.value = ''; };
$('#attach').onclick = () => $('#file-input').click();
$('#bot-select').onchange = safe(async e => {
  const botId = e.target.value;
  if (currentChat) {
    const c = await api('chats', {bot_id:botId});
    await refresh(); await openChat(c.id); toast('Started a new conversation with this bot so the existing history keeps its model.');
  }
});
$('#bot-select').addEventListener('change', () => { if (!currentChat) renderChatPeer(); });
$('#chat-back').onclick = () => { view(chatReturnView || 'dashboard'); };
$('#chat-history-toggle').onclick = e => { e.stopPropagation(); setChatHistory($('#chat-history').hidden); };
$('#chat-new').onclick = safe(startChatWithPeer);
document.addEventListener('keydown', e => { if (e.key === 'Escape' && !$('#chat-history').hidden) { setChatHistory(false); $('#chat-history-toggle').focus(); } });
// Copy a code block from any reply, including one still streaming.
$('#conversation').addEventListener('click', e => {
  const button = e.target.closest?.('[data-copy-code]'); if (!button) return;
  const code = codeBlockText(button.closest('.code-block'));
  navigator.clipboard?.writeText(code).then(() => { button.textContent = 'Copied'; setTimeout(() => { button.textContent = 'Copy'; }, 1600); }).catch(() => toast('Copy failed. Select the code and copy it instead.'));
});
function setChatMenu(open) {
  $('#chat-more').setAttribute('aria-expanded', String(open));
  $('#chat-actions').classList.toggle('open', open);
}
$('#chat-more').onclick = e => { e.stopPropagation(); setChatMenu($('#chat-more').getAttribute('aria-expanded') !== 'true'); };
$('#chat-actions').addEventListener('click', () => setChatMenu(false));
document.addEventListener('click', e => {
  if (!e.target.closest?.('#chat-actions,#chat-more')) setChatMenu(false);
  if (!$('#chat-history').hidden && !e.target.closest?.('#chat-history,#chat-history-toggle')) setChatHistory(false);
});
document.addEventListener('keydown', e => { if (e.key === 'Escape' && $('#chat-more').getAttribute('aria-expanded') === 'true') { setChatMenu(false); $('#chat-more').focus(); } });
// On touch screens a tap on a bubble shows its Copy, Edit, Retry and Fork actions, like a long press in Messages.
$('#conversation').addEventListener('click', e => {
  if (!matchMedia('(hover: none)').matches) return;
  if (e.target.closest('a,button,details,summary,input,textarea,select')) return;
  const bubble = e.target.closest('.message .bubble'); if (!bubble) return;
  const article = bubble.closest('.message');
  const show = !article.classList.contains('show-actions');
  document.querySelectorAll('#conversation .message.show-actions').forEach(n => n.classList.remove('show-actions'));
  article.classList.toggle('show-actions', show);
});
$('#conversation').addEventListener('scroll', () => {
  const el = $('#conversation');
  stickBottom = el.scrollHeight - el.scrollTop - el.clientHeight < 90;
  const jump = $('#jump-to-latest');
  if (jump) jump.hidden = stickBottom;
});
$('#prompt').addEventListener('input', () => { composerEpoch++; saveDraftSoon(); syncComposerHeight(); });
document.addEventListener('paste', e => {
  const files = [...(e.clipboardData?.files || [])]; if (files.length) { e.preventDefault(); uploadFiles(files); }
});
document.addEventListener('dragover', e => { if (e.dataTransfer?.types?.includes('Files')) { e.preventDefault(); $('#conversation')?.classList.add('drop-target'); } });
document.addEventListener('dragleave', () => $('#conversation')?.classList.remove('drop-target'));
document.addEventListener('drop', e => {
  if (!e.dataTransfer?.files?.length) return;
  e.preventDefault(); $('#conversation')?.classList.remove('drop-target'); uploadFiles([...e.dataTransfer.files]);
});
window.addEventListener('beforeunload', () => {
  if ($('#prompt')?.value) writeDraft(currentChat, $('#prompt').value, attachments);
});
setInterval(() => { if (!document.hidden) refreshNotifications(); }, 20000);
setInterval(() => { if (!document.hidden && currentChat && !activeRun) api('chats/' + encodeURIComponent(currentChat)).then(d => { const r=(d.runs||[])[0]; if(r&&(r.status==='running'||r.status==='waiting')) followRun(r.id); }).catch(()=>{}); }, 15000);

$('#search').oninput = () => { renderChatList(); clearTimeout(searchTimer); const q = $('#search').value.trim(); if (q.length > 1) searchTimer = setTimeout(() => searchConversations(q), 250); };
$('#notification-bell').onclick = async () => { await refreshNotifications(); openNotifications(); };
$('#send').onclick = safe(send);
$('#prompt').onkeydown = e => { if (e.key === 'Enter' && !e.shiftKey && !e.isComposing) { e.preventDefault(); if (!$('#send').disabled) safe(send)(); } };
$('#jump-to-latest').onclick = () => { stickBottom = true; scrollBottom(); $('#jump-to-latest').hidden = true; };
document.addEventListener('click', e => { if (e.target?.id === 'jump-to-latest') { stickBottom = true; scrollBottom(); } });

if ('serviceWorker' in navigator) {
  navigator.serviceWorker.register('/sw.js', {updateViaCache:'none'}).catch(() => {});
}

function syncViewport() {
  const height = window.visualViewport ? window.visualViewport.height : window.innerHeight;
  document.documentElement.style.setProperty('--app-height', height + 'px');
}
syncViewport();
window.visualViewport?.addEventListener('resize', syncViewport);
window.visualViewport?.addEventListener('scroll', syncViewport);
window.addEventListener('resize', syncViewport);
window.addEventListener('online', () => document.querySelector('.offline-banner')?.remove());
window.addEventListener('offline', () => {
  if (document.querySelector('.offline-banner')) return;
  const banner = document.createElement('div'); banner.className='offline-banner'; banner.textContent='Offline. Your Mac is unreachable; drafts stay on this device.';
  document.body.append(banner);
});

async function renderBotMemory(b) {
  const content = $('#profile-content');
  content.innerHTML = '<p>Loading memory and knowledge…</p>';
  const data = await api('bot-context?id=' + encodeURIComponent(b.id));
  if (staffTab !== 'memory' || selectedStaff !== b.id) return;
  const memories = data.memories || [], docs = data.knowledge || [];
  content.innerHTML = `<div class="two-col"><section class="card"><div class="row end"><h2>Memories</h2><button class="primary" id="add-memory">＋ Remember</button></div><p>Facts suggested by a run or added by you. Only accepted memories are offered to the model, always with their source.</p><div class="memory-list">${memories.map(m=>`<article class="memory-item" data-memory="${esc(m.id)}"><div class="row end"><span class="badge">${esc(m.status)}</span><small>${esc(m.scope)} · ${esc(m.source_type)}</small></div><p>${esc(m.text)}</p><div class="actions"><button data-memory-accept>Accept</button><button data-memory-reject>Reject</button><button data-memory-promote>Promote to team</button><button data-memory-delete>Delete</button></div></article>`).join('')||'<p class="empty">No memories yet. A bot can save one with the remember tool.</p>'}</div></section><section class="card"><div class="row end"><h2>Knowledge</h2><div class="row"><button id="add-knowledge-file">Add file</button><button id="add-knowledge-folder">Add folder</button><button id="add-knowledge-url">Add URL</button></div></div><p>Local files are extracted, chunked, and cited. Nothing is uploaded to a third party.</p><div class="knowledge-list">${docs.map(d=>`<article class="knowledge-item" data-knowledge="${esc(d.id)}"><strong>${esc(d.title)}</strong><small>${esc(d.mime||'')} · ${d.bytes||0} bytes · ${timeAgo(d.updated)}</small><p class="subtle">${esc(d.source)}</p><div class="actions"><button data-knowledge-delete>Remove</button></div></article>`).join('')||'<p class="empty">No knowledge documents yet.</p>'}</div></section></div>`;
  const addMemory = $('#add-memory'); if (!addMemory) return;
  addMemory.onclick = () => dialog(`<h2>Add a memory for ${esc(b.name)}</h2>${textarea('Fact','text','')}<label class="field">Scope<select name="scope"><option value="bot">This bot</option><option value="team">Shared team memory</option></select></label>`, d => api('memories', {...d, bot_id:b.id, status:'accepted', source_type:'owner'}));
  const update = (id, changes) => api('memories', {id, ...changes}).then(() => renderBotMemory(b));
  document.querySelectorAll('[data-memory]').forEach(item => {
    const id = item.dataset.memory;
    item.querySelector('[data-memory-accept]').onclick = safe(() => update(id, {status:'accepted'}));
    item.querySelector('[data-memory-reject]').onclick = safe(() => update(id, {status:'rejected'}));
    item.querySelector('[data-memory-promote]').onclick = safe(() => api('memory-promote', {id, scope:'team'}).then(() => renderBotMemory(b)));
    item.querySelector('[data-memory-delete]').onclick = safe(() => api('memory-delete', {id}).then(() => renderBotMemory(b)));
  });
  document.querySelectorAll('[data-knowledge]').forEach(item => {
    item.querySelector('[data-knowledge-delete]').onclick = safe(() => api('knowledge-delete', {id:item.dataset.knowledge}).then(() => renderBotMemory(b)));
  });
  if ($('#add-knowledge-file')) $('#add-knowledge-file').onclick = () => pickMacPath({title:'Add a knowledge file', kind:'file', onChoose:async path => { const result=await api('knowledge', {bot_id:b.id, path}); toast(result.documents.length+' knowledge document added.'); renderBotMemory(b); }});
  if ($('#add-knowledge-folder')) $('#add-knowledge-folder').onclick = () => pickMacPath({title:'Add a knowledge folder', kind:'folder', onChoose:async path => { const result=await api('knowledge', {bot_id:b.id, path}); const skipped=(result.skipped||[]).length; toast(result.documents.length+' knowledge document'+(result.documents.length===1?'':'s')+' added.'+(skipped?' '+skipped+' file'+(skipped===1?' was':'s were')+' skipped: no readable text.':'')); renderBotMemory(b); }});
  if ($('#add-knowledge-url')) $('#add-knowledge-url').onclick = () => dialog(`<h2>Add a web page to knowledge</h2>${field('Address','url','https://','url')}${field('Title (optional)','title','')}`, d => api('knowledge', {...d, bot_id:b.id}));
}

async function renderCapabilities() {
  const view = $('#capabilities-view');
  view.innerHTML = '<p>Checking native capabilities…</p>';
  const status = await api('native-status');
  const computer = await api('computer-status');
  if (currentView !== 'capabilities') return;
  const p = status.permissions || {};
  const yes = value => value ? '<span class="status-complete">Granted</span>' : '<span class="status-error">Not granted</span>';
  const toolList = Object.entries(status.tools || {}).map(([name, ok]) => `<span class="badge">${esc(name)} · ${ok?'ready':'missing'}</span>`).join('');
  view.innerHTML = `<div class="page-intro"><div><h1>Capabilities & permissions</h1><p>Native tools run on this Mac under your account. macOS grants are the only gate; FloydBot does not add per-action approvals.</p></div><span class="badge">${status.available?'NATIVE HELPER READY':'HELPER UNAVAILABLE'}</span></div>
    <div class="card"><h2>macOS permissions</h2><p>Accessibility and Screen Recording are required for computer use. Full Disk Access is required to read Messages.</p><div class="permission-row"><span>Accessibility</span>${yes(p.accessibility)}<a class="primary" href="x-apple.systempreferences:com.apple.preference.security?Privacy_Accessibility">Open Settings</a></div><div class="permission-row"><span>Screen Recording</span>${yes(p.screen_recording)}<a class="primary" href="x-apple.systempreferences:com.apple.preference.security?Privacy_ScreenCapture">Open Settings</a></div><div class="permission-row"><span>Messages database</span><span class="subtle">Needs Full Disk Access for the service Python process</span><a class="primary" href="x-apple.systempreferences:com.apple.preference.security?Privacy_AllFiles">Open Settings</a></div><div class="permission-row"><span>Automation (Mail, Messages, Notes, Calendar)</span><span class="subtle">macOS prompts on first use</span><a class="primary" href="x-apple.systempreferences:com.apple.preference.security?Privacy_Automation">Open Settings</a></div><div class="row"><button id="cap-request">Request Accessibility & Screen Recording</button><button id="cap-warmup">Trigger read-only permission prompts</button><span class="subtle">Mail, Notes, Calendar, Reminders, Contacts, Messages</span></div><div id="cap-warmup-results" role="status"></div></div>
    <div class="card"><h2>Computer control</h2><p>${computer.stop?'The stop switch is on. Computer actions are blocked.':'The stop switch is clear. A visible action log is kept in Activity.'}</p><div class="row"><button id="cap-stop" class="primary">Stop computer control</button><button id="cap-clear">Clear stop switch</button><button id="cap-screenshot">Test screenshot</button></div><p class="subtle">Last action: ${esc(computer.state?.action||'none')} · ${computer.state?.updated?timeAgo(computer.state.updated):'never'}</p></div>
    <div class="card"><h2>Local toolchain</h2><p>Helper: <code>${esc(status.helper||'')}</code></p><p>Service interpreter: <code>${esc(status.executable||'')}</code></p><p>${esc(status.error||'')}</p><div class="row">${toolList}</div><p class="subtle">Tools: Spotlight, clipboard, Shortcuts, screenshots and ScreenCaptureKit capture, notifications, Mail, Messages, Calendar, Reminders, Contacts, Notes, OCR, PDF text, Apple Speech/whisper, and computer click/type/key/scroll.</p></div>`;
  $('#cap-request').onclick = safe(async () => { const result = await api('native-request', {}); toast(result.note || 'Permission prompt requested.'); setTimeout(() => renderCapabilities(), 1200); });
  $('#cap-warmup').onclick = safe(async () => {
    const box = $('#cap-warmup-results'); box.textContent = 'Requesting read-only access…';
    const data = await api('native-warmup', {});
    box.innerHTML = Object.entries(data.checks || {}).map(([name, r]) => `<div class="permission-row"><span>${esc(name)}</span><span class="${r.ok?'status-complete':'status-error'}">${r.ok?'granted':'not granted'}</span><small>${esc(r.error||'')}</small></div>`).join('') + `<p class="subtle">${esc(data.note||'')}</p>`;
  });
  $('#cap-stop').onclick = safe(async () => { await api('computer-stop', {}); toast('Computer control stopped.'); renderCapabilities(); });
  $('#cap-clear').onclick = safe(async () => { await api('computer-start', {}); toast('Stop switch cleared.'); renderCapabilities(); });
  $('#cap-screenshot').onclick = safe(async () => { const result = await api('native-test', {tool:'mac_screen_capture'}); toast(result.ok ? 'Screen capture succeeded.' : result.error); renderCapabilities(); });
}

function renderComputerBanner() {
  let banner = document.querySelector('.computer-banner');
  const active = state?.computer_state?.active;
  if (!active) { banner?.remove(); return; }
  if (!banner) {
    banner = document.createElement('div'); banner.className = 'computer-banner';
    banner.innerHTML = '<span>Computer control active</span><button type="button">Stop</button>';
    document.body.append(banner);
    banner.querySelector('button').onclick = safe(async () => { await api('computer-stop', {}); toast('Computer control stopped.'); await refresh(); });
  }
  banner.querySelector('span').textContent = 'Computer control active · ' + (state.computer_state.action || 'working');
}

openFileEditor = function(path, content) {
  if (content !== undefined) { baseOpenFileEditor(path, content); addVersionButton(path); return; }
  safe(async () => {
    const meta = await api('file?path=' + encodeURIComponent(path));
    if (!meta.binary) return baseOpenFileEditor(meta.path, meta.content);
    $('#file-editor').innerHTML = `<div class="card"><div class="row end"><h2>${esc(meta.path.split('/').pop())}</h2><button id="close-binary">Close</button></div>${binaryPreview(meta)}<p class="subtle">${esc(meta.mime||'')}${meta.bytes?' · '+meta.bytes.toLocaleString()+' bytes':''}</p><a class="primary" href="${esc(meta.download)}" download>Download to this device ↓</a></div>`;
    $('#file-editor').scrollIntoView({behavior:'smooth',block:'start'});
    $('#close-binary').onclick = () => { $('#file-editor').innerHTML = ''; };
    addVersionButton(path);
  })();
};
function addVersionButton(path) {
  const card = $('#file-editor .card'); if (!card || card.querySelector('#file-versions-button')) return;
  const row = card.querySelector('.row') || card;
  row.insertAdjacentHTML('beforeend', '<button type="button" id="file-versions-button">Version history</button>');
  $('#file-versions-button').onclick = safe(async () => {
    const data = await api('versions?path=' + encodeURIComponent(path));
    const box = card.querySelector('#file-versions') || document.createElement('div');
    box.id = 'file-versions';
    box.innerHTML = `<h3>Version history</h3>${(data.versions||[]).map(v=>`<div class="version-row"><span>${new Date(v.created*1000).toLocaleString()}</span><small>${v.bytes||0} bytes</small><button data-restore-version="${esc(v.id)}">Restore</button></div>`).join('')||'<p class="subtle">No earlier versions yet.</p>'}`;
    if (!box.isConnected) card.append(box);
    box.querySelectorAll('[data-restore-version]').forEach(b=>b.onclick=safe(async()=>{await api('restore-version',{id:b.dataset.restoreVersion});toast('Version restored. The newer content is saved as another version.'); const meta=await api('file?path='+encodeURIComponent(path)); if(!meta.binary)baseOpenFileEditor(meta.path,meta.content); addVersionButton(path);}));
  });
}

function binaryPreview(meta) {
  const url = meta.download || ('/api/file-download?path=' + encodeURIComponent(meta.path));
  if ((meta.mime||'').startsWith('image/')) return `<img class="binary-preview" src="${esc(url)}" alt="${esc(meta.path)}">`;
  if ((meta.mime||'').startsWith('audio/')) return `<audio controls src="${esc(url)}"></audio>`;
  if ((meta.mime||'').startsWith('video/')) return `<video controls src="${esc(url)}"></video>`;
  return `<p>This file is not text. Download it to open in its app.</p>`;
}
