/* First-run setup, who-is-using-FloydBot, and the account menu.
   Standalone on purpose: it runs before the app starts and only talks to /api. Every name it shows
   goes in as text, never as HTML. Switching or signing in ends with a full reload, so the app always
   starts clean on the profile that was chosen. */
(() => {
const LINKS = {
  download: 'https://tailscale.com/download',
  ios: 'https://apps.apple.com/app/tailscale/id1470499037',
  android: 'https://play.google.com/store/apps/details?id=com.tailscale.ipn',
  dns: 'https://login.tailscale.com/admin/dns'
};
const NS = 'http://www.w3.org/2000/svg';
const ICONS = {
  check: 'M4.5 10.5l3.5 3.5 7.5-8', caret: 'M5 8l5 5 5-5', close: 'M5 5l10 10M15 5L5 15',
  copy: 'M7 7V4.5h8.5V13H13M4.5 7H13v8.5H4.5z', out: 'M8 5h7v7M15 5l-8 8'
};

function h(tag, props, ...kids) {
  const node = document.createElement(tag);
  for (const [key, value] of Object.entries(props || {})) {
    if (value == null || value === false) continue;
    if (key === 'class') node.className = value;
    else if (key === 'text') node.textContent = value;
    else if (key.startsWith('on')) node.addEventListener(key.slice(2), value);
    else node.setAttribute(key, value === true ? '' : value);
  }
  node.append(...kids.flat(Infinity).filter(kid => kid != null && kid !== false));
  return node;
}
function icon(name, size = 18) {
  const svg = document.createElementNS(NS, 'svg'), path = document.createElementNS(NS, 'path');
  svg.setAttribute('viewBox', '0 0 20 20'); svg.setAttribute('width', size); svg.setAttribute('height', size);
  svg.setAttribute('aria-hidden', 'true'); svg.setAttribute('focusable', 'false'); svg.setAttribute('class', 'onb-icon');
  for (const [k, v] of Object.entries({d: ICONS[name], fill: 'none', stroke: 'currentColor', 'stroke-width': '1.7', 'stroke-linecap': 'round', 'stroke-linejoin': 'round'})) path.setAttribute(k, v);
  svg.append(path);
  return svg;
}
const link = (href, text, cls = 'onb-btn') => h('a', {class: cls, href, target: '_blank', rel: 'noopener noreferrer'}, text, icon('out', 16));
const initial = name => (String(name || '?').trim()[0] || '?').toUpperCase();
const plural = (n, one, many) => n + ' ' + (n === 1 ? one : many);

async function request(path, data, method) {
  const response = await fetch(path, {method: method || (data === undefined ? 'GET' : 'POST'),
    headers: profileHeaders(data === undefined ? {} : {'Content-Type': 'application/json'}), body: data === undefined ? undefined : JSON.stringify(data)});
  let body = {};
  try { body = await response.json(); } catch { /* an empty or non-JSON reply */ }
  if (!response.ok) {
    if (profileRefused(response.status, body)) throw Object.assign(new Error('FloydBot is on another profile now. Reloading…'), {status: response.status, body});
    const message = body.error === 'signed_out' ? 'Your session ended. Open FloydBot again to sign in.' : body.error || 'Something went wrong. Try again.';
    throw Object.assign(new Error(message), {status: response.status, body});
  }
  return body;
}
/* Other tabs share this browser's session cookie: when this page moves it to another profile (or signs out), they are told at once.
   The message is the profile now in use ('' when signed out); a tab already on it has nothing to reload for. */
const SESSION_KEY = 'floydbot-session';
const channel = typeof BroadcastChannel === 'function' ? new BroadcastChannel(SESSION_KEY) : null;
const heardSession = profile => { if (profile !== boundProfile) profileChanged(); };
if (channel) channel.onmessage = event => heardSession(event.data);
else addEventListener('storage', event => { if (event.key === SESSION_KEY && event.newValue) heardSession(event.newValue.split('|')[0]); });
function announceSession() {
  if (channel) channel.postMessage(boundProfile);
  else try { localStorage.setItem(SESSION_KEY, boundProfile + '|' + Date.now()); } catch { /* storage unavailable: the server still refuses stale pages */ }
}
async function instance(path, data, method) {
  const body = await request('/api/instance/' + path, data, method);
  if (path === 'session') { bindProfile(body.session); announceSession(); }   // this page follows its own switch, e.g. a new user's setup
  return body;
}
const api = (path, data) => request('/api/' + path, data);

let account = null, overlay = null, sessionChanged = false;   // once the session changes, the page behind must reload before it is used again
const describe = s => {
  const user = s.session && s.users.find(u => u.id === s.session.user_id) || null;
  return {users: s.users, session: s.session, user, profile: user && user.profiles.find(p => p.id === s.session.profile_id) || null, first: s.onboarding_needed};
};
// With one user, no passcode and one profile the server signs the browser in by itself, so signing out would do nothing.
const lone = a => a.users.length === 1 && !a.users[0].has_passcode && a.users[0].profiles.length === 1;

/* ------------------------------------------------------------------ QR */
function qrNode(text) {
  if (typeof qrcode !== 'function') return null;
  const code = qrcode(0, 'M'); code.addData(text); code.make();
  const count = code.getModuleCount(), quiet = 4;
  let d = '';
  for (let r = 0; r < count; r++) for (let c = 0; c < count; c++) if (code.isDark(r, c)) d += 'M' + (c + quiet) + ' ' + (r + quiet) + 'h1v1h-1z';
  const size = count + quiet * 2, svg = document.createElementNS(NS, 'svg'), tile = document.createElementNS(NS, 'rect'), modules = document.createElementNS(NS, 'path');
  svg.setAttribute('viewBox', '0 0 ' + size + ' ' + size); svg.setAttribute('class', 'onb-qr-code'); svg.setAttribute('role', 'img');
  svg.setAttribute('aria-label', 'QR code for ' + text);
  for (const [k, v] of Object.entries({width: size, height: size, fill: '#ffffff'})) tile.setAttribute(k, v);
  modules.setAttribute('d', d); modules.setAttribute('fill', '#14110d'); modules.setAttribute('shape-rendering', 'crispEdges');
  svg.append(tile, modules);
  return svg;
}

/* ------------------------------------------------------------ the shell */
const FLOWS = {
  first: ['welcome', 'user', 'profile', 'connection', 'phone', 'done'],
  'add-user': ['intro-user', 'user', 'profile', 'connection', 'phone', 'done'],
  'add-profile': ['who', 'profile-name', 'done'],
  rerun: ['welcome', 'connection', 'phone', 'done'],
  pick: ['pick']
};
const NAMES = {welcome: 'Welcome', 'intro-user': 'A new user', user: 'Your user', profile: 'Your profile', connection: 'Model connection', phone: 'Phone access',
  done: 'Done', who: 'Which user', 'profile-name': 'Profile name'};

function mount(mode, options = {}) {
  closeOverlay(true);
  document.querySelector('.startup-status')?.remove();
  const f = {mode, ids: FLOWS[mode], index: Math.max(0, FLOWS[mode].indexOf(options.start)), trail: [], data: {profile: 'Main', user: {name: '', passcode: '', confirm: ''}},
    options, opener: options.opener || document.activeElement, direction: 'forward', token: 0};
  f.closable = !!options.closable;
  f.wizard = mode !== 'pick';
  const live = h('p', {class: 'sr-only', role: 'status', 'aria-live': 'polite'});
  const count = h('p', {class: 'onb-count'});
  const bar = h('i');
  const stage = h('div', {class: 'onb-stage'});
  const actions = h('div', {class: 'onb-actions'});
  const status = h('div', {class: 'onb-status'});   // errors and notices sit above the buttons, so they are in view on a long step
  const steps = h('ol', {class: 'onb-steps', 'aria-label': 'Setup steps'});
  const close = f.closable ? h('button', {type: 'button', class: 'onb-close', 'aria-label': 'Close', onclick: () => closeOverlay()}, icon('close')) : null;
  const rail = h('aside', {class: 'onb-rail'},
    h('div', {class: 'onb-brand'}, h('span', {class: 'onb-mark', 'aria-hidden': 'true', text: 'FL'}), h('span', {class: 'onb-brand-name'}, 'FLOYD’S LABS', h('small', {text: 'FLOYDBOT'}))),
    h('p', {class: 'onb-rail-title', text: {first: 'First-run setup', 'add-user': 'Add a user', 'add-profile': 'Add a profile', rerun: 'Run setup again', pick: 'Sign in'}[mode]}),
    f.wizard ? steps : h('p', {class: 'onb-rail-note', text: 'Each person has their own bots, chats and files. Choose who is using FloydBot on this computer.'}),
    h('p', {class: 'onb-rail-foot', text: 'Everything you set up here stays on this computer.'}));
  const root = h('div', {class: 'onb', role: 'dialog', 'aria-modal': 'true', 'data-mode': mode},
    h('div', {class: 'onb-scene', 'aria-hidden': 'true'}),
    h('div', {class: 'onb-shell'}, rail, h('section', {class: 'onb-main'},
      h('div', {class: 'onb-top'}, h('div', {class: 'onb-progress-wrap'}, count, h('div', {class: 'onb-progress', 'aria-hidden': 'true'}, bar)), close), stage, status, actions)),
    live);
  Object.assign(f, {root, live, count, bar, stage, status, actions, steps});
  overlay = f;
  for (const node of [...document.body.children]) if (node !== root && !node.inert) { node.inert = true; (f.inerted ||= []).push(node); }
  document.body.append(root);
  root.addEventListener('keydown', event => { if (event.key === 'Escape' && f.closable) closeOverlay(); });
  f.go = (id, direction = 'forward') => { if (direction === 'forward') f.trail.push(f.index); f.index = f.ids.indexOf(id); f.direction = direction; return render(f); };
  f.jump = (id, error) => { f.trail = f.trail.slice(0, f.trail.indexOf(f.ids.indexOf(id))); f.error = error || ''; return f.go(id, 'back'); };
  f.next = () => f.go(f.ids[f.index + 1]);
  f.back = () => {
    if (f.trail.length) { f.index = f.trail.pop(); f.direction = 'back'; return render(f); }
    if (options.backTo) options.backTo();
  };
  render(f);
  return f;
}

function closeOverlay(quiet) {
  const f = overlay;
  if (!f) return;
  overlay = null; f.token++;
  f.cleanup?.();
  f.root.remove();
  for (const node of f.inerted || []) node.inert = false;
  if (!quiet && sessionChanged) { location.reload(); return; }
  if (!quiet && f.opener && document.contains(f.opener)) f.opener.focus();
}

async function render(f) {
  const token = ++f.token, id = f.ids[f.index];
  f.cleanup?.(); f.cleanup = null;
  f.id = id;
  f.root.style.setProperty('--p', f.wizard ? (f.index / (f.ids.length - 1)).toFixed(3) : 0);       // how lit the room is
  f.root.style.setProperty('--q', f.wizard ? ((f.index + 1) / f.ids.length).toFixed(3) : 0);       // the progress bar
  let out;
  try { out = await STEPS[id](f); }
  catch (error) { out = {title: 'This step could not load.', lead: error.message, primary: {label: 'Try again', run: () => render(f)}, error: true}; }
  if (token !== f.token || overlay !== f) return;
  f.out = out;
  f.count.textContent = f.wizard ? 'Step ' + (f.index + 1) + ' of ' + f.ids.length : '';
  f.count.hidden = !f.wizard;
  f.steps.replaceChildren(...f.ids.map((step, i) => h('li', {'data-state': i < f.index ? 'done' : i === f.index ? 'current' : 'todo', 'aria-current': i === f.index ? 'step' : null},
    h('span', {class: 'onb-step-mark', 'aria-hidden': 'true'}, i < f.index ? icon('check', 15) : String(i + 1)),
    h('span', {class: 'onb-step-name'}, NAMES[step], h('span', {class: 'sr-only', text: i < f.index ? ' (done)' : i === f.index ? ' (current step)' : ' (not yet)'})))));
  const title = h('h1', {class: 'onb-title', id: 'onb-title', tabindex: '-1', text: out.title});
  const alert = h('p', {class: 'onb-error', role: 'alert', hidden: true});
  const notice = h('p', {class: 'onb-notice', role: 'status', hidden: true});
  f.fail = message => { alert.textContent = message || ''; alert.hidden = !message; if (message) notice.hidden = true; };
  f.say = message => { notice.textContent = message || ''; notice.hidden = !message; if (message) alert.hidden = true; };
  const panel = h('div', {class: 'onb-panel', 'data-direction': f.direction, 'data-wide': out.wide ? 'true' : null},
    out.eyebrow ? h('p', {class: 'onb-eyebrow', text: out.eyebrow}) : null, title,
    out.lead ? h('p', {class: 'onb-lead', text: out.lead}) : null, out.body ? h('div', {class: 'onb-body'}, out.body) : null);
  f.root.setAttribute('aria-labelledby', 'onb-title');
  f.stage.replaceChildren(panel);
  f.status.replaceChildren(alert, notice);
  f.stage.scrollTop = 0;
  const buttons = [];
  if (f.trail.length || f.options.backTo) buttons.push(h('button', {type: 'button', class: 'onb-btn ghost', onclick: () => f.back()}, 'Back'));
  if (out.secondary) buttons.push(h('button', {type: 'button', class: 'onb-btn', onclick: () => out.secondary.run()}, out.secondary.label));
  buttons.push(h('span', {class: 'onb-grow'}));
  let primary = null;
  if (out.primary) {
    primary = h('button', {type: 'button', class: 'onb-btn primary', disabled: out.primary.disabled, onclick: async () => {
      if (primary.disabled || primary.dataset.busy) return;
      primary.dataset.busy = 'true'; primary.setAttribute('aria-busy', 'true'); f.fail('');
      try { await out.primary.run(); } catch (error) { f.fail(error.message); } finally { delete primary.dataset.busy; primary.removeAttribute('aria-busy'); }
    }}, out.primary.label);
    buttons.push(primary);
  }
  f.primary = primary;
  f.actions.replaceChildren(...buttons);
  f.actions.hidden = !buttons.some(b => b.tagName === 'BUTTON');
  f.live.textContent = (f.wizard ? 'Step ' + (f.index + 1) + ' of ' + f.ids.length + ': ' : '') + out.title;
  if (out.after) out.after();
  title.focus({preventScroll: true});
}

/* ----------------------------------------------------------- form bits */
function field(label, name, value, options = {}) {
  const input = h(options.multiline ? 'textarea' : 'input', {id: 'onb-' + name, name, type: options.type || 'text', value: options.multiline ? null : value, autocomplete: options.autocomplete || 'off',
    placeholder: options.placeholder, maxlength: options.max, required: options.required, 'aria-describedby': options.hint ? 'onb-' + name + '-hint' : null, spellcheck: options.spell === false ? 'false' : null,
    inputmode: options.inputmode, autocapitalize: options.capitalize});
  const wrap = h('div', {class: 'onb-field', 'data-field': name}, h('label', {for: 'onb-' + name, text: label}), input,
    options.hint ? h('p', {class: 'onb-hint', id: 'onb-' + name + '-hint', text: options.hint}) : null);
  if (options.onInput) input.addEventListener('input', () => options.onInput(input.value, input));
  return wrap;
}
const inputOf = wrap => wrap.querySelector('input,textarea');
function submitOnEnter(form, f) { form.addEventListener('submit', event => { event.preventDefault(); f.primary?.click(); }); return form; }

/* ---------------------------------------------------------------- steps */
async function createUser(f) {
  const {name, passcode} = f.data.user, profileName = f.data.profile.trim();
  const user = await instance('users', {name, passcode: passcode || null, profile: profileName});
  const profile = user.profiles[0];
  await instance('session', {user_id: user.id, profile_id: profile.id, passcode: passcode || undefined});
  sessionChanged = true;
  f.created = {user, profile};
  f.who = {user, profile};
  account = describe(await instance('state'));
}

const STEPS = {
  welcome(f) {
    if (f.mode === 'rerun') {
      const who = account.user.name + ' · ' + account.profile.name;
      return {eyebrow: 'SETUP', title: 'Set up again for ' + account.user.name + '.',
        lead: 'You are signed in as ' + who + '. Nothing you have is deleted. Revisit your model connections and phone access.',
        primary: {label: 'Continue', run: () => f.next()}};
    }
    return {eyebrow: 'FIRST RUN', title: 'Welcome to FloydBot.',
      lead: 'This computer is ready to set up. It takes about two minutes, and everything you make stays here.',
      body: h('ol', {class: 'onb-outline'}, ['Create your user and a first profile.', 'Connect a model, or use one that someone shares with you.', 'Optionally, open FloydBot from your phone through Tailscale.'].map(text => h('li', {text}))),
      primary: {label: 'Get started', run: () => f.next()}};
  },

  'intro-user'(f) {
    return {eyebrow: 'ADD A USER', title: 'Add a new user.',
      lead: 'Each user has their own profiles, bots and files, and an optional passcode. When you finish, FloydBot opens as the new user. Switch back any time from the account menu.',
      primary: {label: 'Continue', run: () => f.next()}};
  },

  user(f) {
    if (f.created) return {eyebrow: 'YOUR USER', title: 'Your user is created.', lead: f.created.user.name + (f.created.user.has_passcode ? ', with a passcode.' : ', without a passcode.'), primary: {label: 'Continue', run: () => f.next()}};
    const data = f.data.user, taken = name => account.users.some(u => u.name.toLowerCase() === name.trim().toLowerCase());
    const confirm = field('Type the passcode again', 'confirm', data.confirm, {type: 'password', autocomplete: 'new-password', max: 200, onInput: value => { data.confirm = value; }});
    const passcode = field('Passcode (optional)', 'passcode', data.passcode, {type: 'password', autocomplete: 'new-password', max: 200,
      hint: 'A passcode keeps other people on this computer out of your profile. Leave it empty if only you use this computer.',
      onInput: value => { data.passcode = value; confirm.hidden = !value; }});
    confirm.hidden = !data.passcode;
    const name = field('Your name', 'name', data.name, {autocomplete: 'name', max: 60, required: true, capitalize: 'words', onInput: value => { data.name = value; }});
    const form = submitOnEnter(h('form', {class: 'onb-form', novalidate: true}, name, passcode, confirm), f);
    return {eyebrow: 'YOUR USER', title: 'Create your user.', lead: 'This is the name on your profile. It is how you sign back in.', body: form,
      after: () => { if (f.error) f.fail(f.error); f.error = ''; },
      primary: {label: 'Continue', run: () => {
        if (!data.name.trim()) { inputOf(name).focus(); throw new Error('Enter your name.'); }
        if (data.name.trim().length > 60) throw new Error('That name is too long. Use 60 characters or fewer.');
        if (taken(data.name)) { inputOf(name).focus(); throw new Error('A user called ' + data.name.trim() + ' already exists. Choose another name, or sign in as that user.'); }
        if (data.passcode !== data.confirm) { inputOf(confirm).focus(); throw new Error('The two passcodes do not match.'); }
        return f.next();
      }}};
  },

  profile(f) {
    if (f.created) return {eyebrow: 'YOUR PROFILE', title: 'Your profile is ready.', lead: f.created.profile.name + ' is where your bots, chats and files live.', primary: {label: 'Continue', run: () => f.next()}};
    const input = field('Profile name', 'profile', f.data.profile, {max: 60, required: true, hint: 'A profile holds your bots, chats and files. Most people start with one called Main. You can add more later, such as one for work.', onInput: value => { f.data.profile = value; }});
    return {eyebrow: 'YOUR PROFILE', title: 'Name your first profile.', lead: 'You can switch between profiles from the account menu.', body: submitOnEnter(h('form', {class: 'onb-form', novalidate: true}, input), f),
      primary: {label: 'Create my user', run: async () => {
        if (!f.data.profile.trim()) { inputOf(input).focus(); throw new Error('Enter a name for the profile.'); }
        try { await createUser(f); } catch (error) {
          if (/user/i.test(error.message) && !/profile/i.test(error.message)) return f.jump('user', error.message);
          throw error;
        }
        return f.next();
      }}};
  },

  async connection(f) {
    const [state, sharing] = await Promise.all([api('state'), instance('sharing')]);
    const mine = state.providers.filter(p => p.mine !== false), shared = sharing.shared_with_me;
    const hasDefault = !!(state.settings.provider_id && state.settings.model);
    const have = mine.length + shared.length > 0;
    const data = f.data.connection ||= {choice: have ? 'keep' : 'add', form: {kind: 'openai', name: '', base_url: 'https://api.openai.com/v1', model: ''}};
    f.data.connectionName ||= [...mine.map(p => p.name), ...shared.map(p => p.name + ' (shared by ' + p.owner_name + ')')].join(', ');
    const defaults = {openai: 'https://api.openai.com/v1', anthropic: 'https://api.anthropic.com/v1', ollama: 'http://127.0.0.1:11434'};
    const names = {openai: 'My API', anthropic: 'Anthropic', ollama: 'Ollama'};
    const choice = (value, title, hint, disabled) => h('label', {class: 'onb-choice', 'data-disabled': disabled ? 'true' : null},
      h('input', {type: 'radio', name: 'connection-choice', value, checked: data.choice === value, disabled, onchange: () => { data.choice = value; sync(); }}),
      h('span', {class: 'onb-choice-text'}, h('strong', {text: title}), h('small', {text: hint})));
    const known =h('div', {class: 'onb-known'}, have ? [
      h('p', {class: 'onb-eyebrow', text: 'ALREADY CONNECTED'}),
      h('ul', {class: 'onb-plain'}, mine.map(p => h('li', {text: p.name})), shared.map(p => h('li', {text: p.name + ' · shared by ' + p.owner_name})))] : null);
    const kind = h('select', {id: 'onb-kind', name: 'kind', onchange: event => {
      const previous = form.elements.kind.dataset.last || 'openai', value = event.target.value;
      if (form.elements.base_url.value === defaults[previous] || !form.elements.base_url.value) form.elements.base_url.value = defaults[value];
      if (!form.elements.name.value || form.elements.name.value === names[previous]) form.elements.name.value = names[value];
      event.target.dataset.last = value;
    }}, h('option', {value: 'openai', text: 'OpenAI-compatible (OpenAI, xAI, OpenRouter, custom)'}), h('option', {value: 'anthropic', text: 'Anthropic-compatible'}), h('option', {value: 'ollama', text: 'Ollama'}));
    kind.value = data.form.kind; kind.dataset.last = data.form.kind;
    const form = h('form', {class: 'onb-form onb-subform', novalidate: true, 'aria-label': 'New model connection'},
      field('Connection name', 'name', data.form.name, {placeholder: 'My OpenAI account', max: 60, onInput: v => { data.form.name = v; }}),
      h('div', {class: 'onb-field'}, h('label', {for: 'onb-kind', text: 'API format'}), kind),
      field('API base address', 'base_url', data.form.base_url, {type: 'url', spell: false, hint: 'OpenAI-compatible addresses usually end in /v1. Ollama uses http://127.0.0.1:11434.', onInput: v => { data.form.base_url = v; }}),
      field('Model name (optional)', 'model', data.form.model, {spell: false, hint: 'Leave this empty and FloydBot imports the models this connection offers.', onInput: v => { data.form.model = v; }}),
      field('API key', 'api_key', '', {type: 'password', autocomplete: 'new-password', hint: 'Saved securely on this computer. Leave empty for a server that needs no key.'}));
    form.addEventListener('input', event => { if (event.target.name === 'kind') data.form.kind = event.target.value; });
    form.addEventListener('change', event => { if (event.target.name === 'kind') data.form.kind = event.target.value; });
    const sharedList = h('div', {class: 'onb-subform'}, shared.length ? [
      h('p', {class: 'onb-hint', text: 'These connections are owned by other people here. You can use them but not change them.'}),
      h('ul', {class: 'onb-plain onb-shared'}, shared.map(p => {
        const record = state.providers.find(x => x.id === p.id) || {}, pick = [record.model, ...(record.models || []), ...(record.catalog || []).map(m => m.id)].filter(Boolean)[0];
        return h('li', {}, h('span', {}, h('strong', {text: p.name}), h('small', {text: 'Shared by ' + p.owner_name})),
          h('button', {type: 'button', class: 'onb-btn', disabled: !pick, 'aria-label': 'Use ' + p.name, onclick: async event => {
            event.target.disabled = true;
            try { await api('default-model', {provider_id: p.id, model: pick}); f.data.connectionName = p.name + ' (shared by ' + p.owner_name + ')'; f.say(p.name + ' is now your default model.'); }
            catch (error) { f.fail(error.message); } finally { event.target.disabled = false; }
          }}, 'Use this one'));
      }))] : h('p', {class: 'onb-hint', text: 'Nobody has shared a connection with you yet. When someone does, it appears here and in Models & costs.'}));
    const panels = {add: form, shared: sharedList};
    const choices = h('fieldset', {class: 'onb-choices'}, h('legend', {class: 'sr-only', text: 'How to connect a model'}),
      choice('add', 'Add a connection now', 'Use your own account or a local server.'),
      choice('shared', 'Use one shared with me', shared.length ? plural(shared.length, 'connection is', 'connections are') + ' shared with you.' : 'None shared with you yet.', !shared.length),
      choice('keep', have ? 'Keep what I have' : 'Skip for now', have ? 'Change nothing. Manage connections later in Models & costs.' : 'You can add a connection later in Models & costs.'));
    const wrap = h('div', {}, known, choices, form, sharedList);
    const sync = () => {
      for (const [key, node] of Object.entries(panels)) node.hidden = data.choice !== key;
      if (f.primary) f.primary.textContent = data.choice === 'add' ? 'Save connection and continue' : 'Continue';
    };
    return {eyebrow: 'MODEL CONNECTION', title: 'Connect a model.', lead: 'Bots need a model to think with. You choose the provider and the model.', body: wrap, wide: true,
      after: sync,
      primary: {label: 'Continue', run: async () => {
        sync();
        if (data.choice !== 'add') return f.next();
        const entries = Object.fromEntries(new FormData(form));
        for (const key of ['name', 'base_url']) if (!String(entries[key] || '').trim()) { form.elements[key].focus(); throw new Error(key === 'name' ? 'Give the connection a name.' : 'Enter the API base address.'); }
        f.say('Saving and importing models…');
        const saved = await api('providers', {name: entries.name.trim(), kind: entries.kind, base_url: entries.base_url.trim(), model: entries.model.trim(),
          api_key: entries.api_key || undefined, ...(entries.kind === 'ollama' ? {include_cloud: true} : {})});
        const first = entries.model.trim() || (saved.catalog || [])[0]?.id || (saved.models || [])[0];
        if (!hasDefault && first) await api('default-model', {provider_id: saved.id, model: first});
        f.data.connectionName = saved.name;
        if (saved.catalog_error) {   // saved, so a second press must continue rather than add it again
          data.choice = 'keep'; wrap.querySelector('input[value=keep]').checked = true; sync();
          f.fail('Saved ' + saved.name + ', but its model list could not be loaded: ' + saved.catalog_error + ' Fix it later in Models & costs, or continue.');
          return;
        }
        f.data.connection = null;
        return f.next();
      }}};
  },

  phone(f) { return phoneStep(f); },

  done(f) {
    const profileLine = account.user.name + ' · ' + account.profile.name;
    const rows = f.mode === 'add-profile' ? [['Profile', f.who.profile.name + ' for ' + f.who.user.name]] : [
      ['Signed in as', profileLine],
      ['Model', f.data.connectionName || 'Not connected yet. Add one in Models & costs.'],
      ['Phone', f.data.tail?.address || 'Not set up. Run setup again from the account menu.']];
    const reopen = f.mode === 'rerun';
    return {eyebrow: 'DONE', title: f.mode === 'add-profile' ? 'The profile is added.' : reopen ? 'Setup is up to date.' : 'You’re set up.',
      lead: f.mode === 'add-profile' ? 'FloydBot opens on the new profile. Your other profiles are unchanged.' : 'You can run setup again at any time from the account menu or from Settings.',
      body: h('dl', {class: 'onb-summary'}, rows.map(([k, v]) => h('div', {}, h('dt', {text: k}), h('dd', {text: v})))),
      primary: {label: reopen ? 'Back to FloydBot' : 'Open FloydBot', run: () => { location.reload(); return new Promise(() => {}); }}};
  },

  who(f) {
    const users = account.users, choice = f.data.pick ||= {id: account.user?.id || (users.length === 1 ? users[0].id : '')};
    const needs = id => { const u = users.find(x => x.id === id); return !!u?.has_passcode && account.user?.id !== id; };
    const code = field('Passcode', 'who-passcode', '', {type: 'password', autocomplete: 'current-password', onInput: value => { f.data.whoPasscode = value; }});
    const sync = () => { code.hidden = !needs(choice.id); };
    const list = h('fieldset', {class: 'onb-choices'}, h('legend', {class: 'sr-only', text: 'Which user is this profile for'}), users.map(u => h('label', {class: 'onb-choice'},
      h('input', {type: 'radio', name: 'who', value: u.id, checked: choice.id === u.id, onchange: () => { choice.id = u.id; sync(); }}),
      h('span', {class: 'onb-choice-text'}, h('strong', {text: u.name}), h('small', {text: plural(u.profiles.length, 'profile', 'profiles') + (u.has_passcode ? ' · has a passcode' : '')})))));
    return {eyebrow: 'ADD A PROFILE', title: 'Which user is this profile for?', lead: 'A profile is a separate set of bots, chats and files for one user.', body: h('div', {}, list, code),
      after: () => { sync(); if (f.error) f.fail(f.error); f.error = ''; },
      primary: {label: 'Continue', run: () => {
        if (!choice.id) throw new Error('Choose a user.');
        if (needs(choice.id) && !f.data.whoPasscode) { inputOf(code).focus(); throw new Error('Enter ' + users.find(u => u.id === choice.id).name + '’s passcode to add a profile.'); }
        return f.next();
      }}};
  },

  'profile-name'(f) {
    const user = account.users.find(u => u.id === f.data.pick.id);
    const input = field('Profile name', 'profile', f.data.newProfile || '', {max: 60, required: true, placeholder: 'Work', onInput: value => { f.data.newProfile = value; }});
    return {eyebrow: 'ADD A PROFILE', title: 'Name the new profile.', lead: 'It will belong to ' + user.name + '. Your other profiles are not changed.', body: submitOnEnter(h('form', {class: 'onb-form', novalidate: true}, input), f),
      primary: {label: 'Add profile', run: async () => {
        const name = (f.data.newProfile || '').trim();
        if (!name) { inputOf(input).focus(); throw new Error('Enter a name for the profile.'); }
        const passcode = f.data.whoPasscode || undefined;
        let made;
        try { made = await instance('users/' + encodeURIComponent(user.id) + '/profiles', {name, passcode}); }
        catch (error) { if (error.status === 403) { f.data.whoPasscode = ''; return f.jump('who', error.message); } throw error; }
        await instance('session', {user_id: user.id, profile_id: made.id, passcode});
        sessionChanged = true;
        account = describe(await instance('state'));
        f.who = {user: made.user, profile: {id: made.id, name: made.name}};
        return f.next();
      }}};
  },

  pick(f) {
    const users = account.users;
    const list = h('ul', {class: 'onb-people'}, users.map(u => {
      const current = account.user?.id === u.id;
      return h('li', {}, h('button', {type: 'button', class: 'onb-person', 'aria-label': u.name + ', ' + plural(u.profiles.length, 'profile', 'profiles') + (u.has_passcode ? ', passcode required' : ''), onclick: () => choose(f, u)},
        h('span', {class: 'onb-avatar', 'aria-hidden': 'true', text: initial(u.name)}),
        h('span', {class: 'onb-person-text'}, h('strong', {text: u.name}), h('small', {text: plural(u.profiles.length, 'profile', 'profiles') + (u.has_passcode ? ' · passcode' : '') + (current ? ' · you are here' : '')})),
        icon('caret', 16)));
    }));
    // Only someone already signed in may add a user, so from the signed-out picker "Add a new user" first signs in (then: 'add-user').
    const adding = f.options.then === 'add-user';
    const back = () => mount('pick', f.options);
    const more = adding ? null : h('div', {class: 'onb-more'},
      h('button', {type: 'button', class: 'onb-btn', onclick: () => account.session
        ? mount('add-user', {...f.options, backTo: back})
        : mount('pick', {...f.options, then: 'add-user', backTo: back})}, 'Add a new user'),
      h('button', {type: 'button', class: 'onb-btn', onclick: () => mount('add-profile', {...f.options, backTo: back})}, 'Add a profile for an existing user'));
    if (adding) return {eyebrow: 'ADD A USER', title: 'Sign in to add a user.', lead: 'Only someone who is already here can add a new user. Choose yourself, and enter your passcode if you have one.', body: list, wide: true};
    return {eyebrow: f.options.closable ? 'SWITCH' : 'WELCOME BACK', title: 'Who’s using FloydBot?', lead: 'Choose your user. Each person has their own bots, chats and files.', body: h('div', {}, list, more), wide: true};
  },

  'pick-profile'(f) {
    const user = f.data.user;
    return {eyebrow: 'SIGN IN', title: 'Which profile, ' + user.name + '?', lead: 'Profiles keep bots, chats and files apart.',
      body: h('ul', {class: 'onb-people'}, user.profiles.map(p => h('li', {}, h('button', {type: 'button', class: 'onb-person', onclick: () => enter(f, user, p),
        'aria-label': p.name + (account.profile?.id === p.id && account.user?.id === user.id ? ', current profile' : '')},
        h('span', {class: 'onb-avatar', 'aria-hidden': 'true', text: initial(p.name)}),
        h('span', {class: 'onb-person-text'}, h('strong', {text: p.name}), h('small', {text: account.profile?.id === p.id && account.user?.id === user.id ? 'You are here' : ''})), icon('caret', 16)))))};
  },

  passcode(f) {
    const {user, profile} = f.data.target;
    const input = field('Passcode', 'signin-passcode', '', {type: 'password', autocomplete: 'current-password', required: true});
    return {eyebrow: 'SIGN IN', title: 'Enter ' + user.name + '’s passcode.', lead: f.options.then ? 'This confirms it is you before a new user is added.' : 'To open ' + profile.name + '.', body: submitOnEnter(h('form', {class: 'onb-form', novalidate: true}, input), f),
      after: () => { inputOf(input).focus(); },
      primary: {label: 'Sign in', run: async () => {
        const value = inputOf(input).value;
        if (!value) { inputOf(input).focus(); throw new Error('Enter the passcode.'); }
        try { await signIn(f, user, profile, value); } catch (error) { inputOf(input).select(); throw error; }
      }}};
  }
};
FLOWS.pick = ['pick', 'pick-profile', 'passcode'];
Object.assign(NAMES, {pick: 'Choose a user', 'pick-profile': 'Choose a profile', passcode: 'Passcode'});

async function signIn(f, user, profile, passcode) {
  await instance('session', {user_id: user.id, profile_id: profile.id, passcode: passcode || undefined});
  if (f.options.then) {   // signed in only to be allowed to go on (adding a user): carry on, without a reload
    sessionChanged = true;
    account = describe(await instance('state'));
    return mount(f.options.then, {closable: true});   // closing it opens the app as the user who just signed in
  }
  location.reload();
  return new Promise(() => {});
}
function choose(f, user) {
  f.data.user = user;
  if (user.profiles.length > 1) return f.go('pick-profile');
  return enter(f, user, user.profiles[0]);
}
async function enter(f, user, profile) {
  f.data.target = {user, profile};
  if (user.has_passcode && account.user?.id !== user.id) return f.go('passcode');
  f.say('Signing in…');
  try { await signIn(f, user, profile); } catch (error) { f.fail(error.message); }
}

/* ----------------------------------------------------------- phone step */
function phoneStep(f) {
  const manual = f.data.manual ||= {install: false, signin: false};
  const body = h('div', {class: 'onb-phone'});
  const live = h('p', {class: 'sr-only', role: 'status', 'aria-live': 'polite'});
  let tail = f.data.tail || null, failure = null, busy = false, problem = null, copied = false, reading = false;
  const summary = t => !t ? 'Could not read Tailscale.' : !t.installed ? 'Tailscale is not installed on this computer yet.' : !t.signed_in ? 'Tailscale is installed but not signed in.' :
    t.mapped ? 'Phone access is on.' : 'Tailscale is signed in. Phone access is off.';
  async function read(announce) {
    if (reading) return;
    reading = true;
    try { tail = f.data.tail = await instance('tailscale'); failure = null; } catch (error) { failure = error; }
    reading = false;
    draw();
    if (announce) live.textContent = failure ? failure.message : 'Checked. ' + summary(tail);
  }
  async function turnOn() {
    busy = true; problem = null; draw();
    try { tail = f.data.tail = await instance('tailscale', {}); live.textContent = 'Phone access is on.'; }
    catch (error) { problem = error; }
    busy = false; draw();
  }
  function task(n, state, title, detail, extra) {
    const word = {done: 'Done', current: 'Next', waiting: 'Waiting', phone: 'On your phone'}[state];
    return h('li', {class: 'onb-task', 'data-state': state === 'phone' ? 'current' : state, 'data-task': n},
      h('span', {class: 'onb-task-mark', 'aria-hidden': 'true'}, state === 'done' ? icon('check', 16) : String(['install', 'signin', 'enable', 'app', 'phone-signin', 'open'].indexOf(n) + 1)),
      h('div', {class: 'onb-task-body'}, h('div', {class: 'onb-task-head'}, h('h3', {tabindex: '-1', 'data-key': 'task-' + n, text: title}), h('span', {class: 'onb-task-state', text: word})),
        detail ? h('p', {text: detail}) : null, state === 'current' || state === 'phone' ? extra : null));
  }
  function draw() {
    const held = body.contains(document.activeElement) ? document.activeElement.dataset.key : null;
    paint();
    if (held) (body.querySelector('[data-key="' + held + '"]') || body.querySelector('.onb-task[data-state=current] h3'))?.focus({preventScroll: true});
  }
  function paint() {
    const t = tail || {installed: false, signed_in: false, mapped: false};
    const order = ['install', 'signin', 'enable', 'app', 'phone-signin', 'open'];
    const done = {install: t.installed, signin: t.installed && t.signed_in, enable: t.signed_in && t.mapped, app: manual.install, 'phone-signin': manual.signin, open: false};
    let seen = false;
    const state = Object.fromEntries(order.map(id => {
      if (done[id] && !seen) return [id, 'done'];
      if (!seen) { seen = true; return [id, ['app', 'phone-signin'].includes(id) ? 'phone' : 'current']; }
      return [id, 'waiting'];
    }));
    const check = (key, label) => h('label', {class: 'onb-check'}, h('input', {type: 'checkbox', 'data-key': 'check-' + key, checked: manual[key], onchange: event => { manual[key] = event.target.checked; draw(); }}), label);
    const rows = [
      task('install', state.install, 'Install Tailscale on this computer', state.install === 'done' ? 'Tailscale is installed.' : 'Tailscale makes a private network between your devices. Install it, then come back and press Check again.',
        link(LINKS.download, 'Download Tailscale', 'onb-btn primary')),
      task('signin', state.signin, 'Sign in to Tailscale on this computer',
        state.signin === 'done' ? 'Signed in.' + (t.dns_name ? ' This computer is ' + t.dns_name + '.' : '') :
        !t.installed ? 'Install Tailscale first.' : !t.reachable ? 'Tailscale is installed but not running. Open the Tailscale app, then press Check again.' :
        t.backend_state === 'Stopped' ? 'Tailscale is turned off. Open it and turn it on, then press Check again.' : 'Open Tailscale and sign in, then press Check again.',
        t.login_url ? link(t.login_url, 'Open the Tailscale sign-in page', 'onb-btn primary') : null),
      task('enable', state.enable, 'Turn on phone access',
        state.enable === 'done' ? 'Phone access is on. Only devices signed in to your Tailscale account can open it.' :
        'This runs Tailscale Serve for FloydBot on this computer. It stays private to your Tailscale devices and is never public on the internet.',
        h('div', {class: 'onb-stack'},
          h('button', {type: 'button', class: 'onb-btn primary', 'data-key': 'enable', disabled: busy, 'aria-busy': busy ? 'true' : null, onclick: turnOn}, busy ? 'Turning on…' : 'Turn on phone access'),
          t.https_certificates === false ? h('p', {class: 'onb-hint'}, 'Your tailnet has not turned on HTTPS certificates yet, which phone access needs. ', link(LINKS.dns, 'Open Tailscale DNS settings', 'onb-inline')) : null,
          problem ? h('p', {class: 'onb-error', role: 'alert'}, problem.message + ' ', problem.body?.url ? link(problem.body.url, 'Open this Tailscale page', 'onb-inline') : null) : null)),
      task('app', state.app, 'Install the Tailscale app on your phone', 'Do this on your phone.',
        h('div', {class: 'onb-stack'}, h('div', {class: 'onb-links'}, link(LINKS.ios, 'App Store (iPhone, iPad)'), link(LINKS.android, 'Google Play (Android)')), check('install', 'I installed it'))),
      task('phone-signin', state['phone-signin'], 'Sign in on your phone with the same account', 'Use the same Tailscale account you used on this computer. A different account cannot reach it.',
        check('signin', 'I signed in on my phone')),
      task('open', state.open, 'Open FloydBot on your phone', 'Scan the code with your phone’s camera, or type the address.', null)
    ];
    const address = h('div', {class: 'onb-qr', 'data-ready': t.mapped ? 'true' : 'false'}, t.mapped ? [
      h('p', {class: 'onb-eyebrow', text: 'YOUR PHONE ADDRESS'}),
      qrNode(t.address) || null,
      h('p', {class: 'onb-address'}, h('code', {text: t.address})),
      h('div', {class: 'onb-links'}, h('button', {type: 'button', class: 'onb-btn', 'data-key': 'copy', onclick: async () => { try { await navigator.clipboard.writeText(t.address); copied = true; live.textContent = 'Address copied.'; } catch { live.textContent = 'Select the address and copy it.'; } draw(); }}, icon('copy', 16), copied ? 'Copied' : 'Copy address')),
      t.funnel ? h('p', {class: 'onb-error', role: 'note'}, 'This address is also open to the public internet through Tailscale Funnel. FloydBot did not turn that on and will not change it. Turn it off in Tailscale if you did not mean to share it.') : null,
      h('p', {class: 'onb-hint', text: 'On an iPhone, open it in Safari, then use Share and Add to Home Screen to keep it like an app.'})] : [
      h('p', {class: 'onb-eyebrow', text: 'YOUR PHONE ADDRESS'}),
      h('p', {class: 'onb-hint', text: 'The address and a QR code appear here as soon as phone access is on.'})]);
    const bar = h('div', {class: 'onb-phone-bar'}, h('p', {class: 'onb-hint', text: failure ? failure.message : t.dns_name ? 'This computer: ' + t.dns_name : 'Tailscale has not reported this computer yet.'}),
      h('button', {type: 'button', class: 'onb-btn', 'data-key': 'check', disabled: reading, onclick: () => read(true)}, reading ? 'Checking…' : 'Check again'));
    body.replaceChildren(bar, h('div', {class: 'onb-phone-grid'}, h('ol', {class: 'onb-tasks'}, rows), address), live);
    if (f.primary) f.primary.textContent = t.mapped ? 'Continue' : 'Skip for now';
  }
  const recheck = () => { if (document.visibilityState === 'visible' && overlay === f && f.id === 'phone') read(false); };
  document.addEventListener('visibilitychange', recheck);
  window.addEventListener('focus', recheck);
  f.cleanup = () => { document.removeEventListener('visibilitychange', recheck); window.removeEventListener('focus', recheck); };
  return read(false).then(() => ({eyebrow: 'PHONE ACCESS', title: 'Open FloydBot on your phone.', lead: 'Optional. Tailscale links your phone and this computer privately, so FloydBot works on your phone without opening anything to the internet.',
    body, wide: true, after: () => { draw(); }, primary: {label: tail?.mapped ? 'Continue' : 'Skip for now', run: () => f.next()}}));
}

/* --------------------------------------------------------- account menu */
function setupAccount() {
  const button = document.getElementById('account-button'), chip = document.getElementById('account-chip');
  if (!button || !account.user) return;
  const names = {user: account.user.name, profile: account.profile?.name || ''};
  for (const [id, value] of [['account-avatar', initial(names.user)], ['account-user', names.user], ['account-profile', names.profile + ' profile'], ['account-chip-initial', initial(names.user)]]) {
    const node = document.getElementById(id); if (node) node.textContent = value;
  }
  button.setAttribute('aria-label', 'Account: ' + names.user + ', ' + names.profile + ' profile');
  chip?.setAttribute('aria-label', 'Account: ' + names.user + ', ' + names.profile + ' profile');
  const action = fn => () => { closeMenu(true); fn(); };
  const item = (label, hint, fn, cls) => h('button', {type: 'button', role: 'menuitem', class: 'acct-item' + (cls ? ' ' + cls : ''), onclick: action(fn)}, h('span', {text: label}), hint ? h('small', {text: hint}) : null);
  const launch = (mode, extra) => mount(mode, {closable: true, opener: anchor, ...extra});
  const rows = [
    item('Switch profile', 'Choose another profile or user', () => launch('pick')),
    item('Add a profile for an existing user', null, () => launch('add-profile')),
    item('Add a new user', null, () => launch('add-user')),
    h('hr', {role: 'separator'}),
    item('Run setup again', 'Model connections and phone access', () => launch('rerun', {start: 'welcome'}))];
  if (!lone(account)) rows.push(h('hr', {role: 'separator'}), item('Sign out', null, async () => { try { await instance('session', {}, 'DELETE'); } finally { location.reload(); } }));
  const menu = h('div', {class: 'acct-menu', id: 'account-menu', role: 'menu', 'aria-label': 'Account', hidden: true},
    h('div', {class: 'acct-who', role: 'presentation'}, h('span', {class: 'onb-avatar', 'aria-hidden': 'true', text: initial(names.user)}), h('span', {}, h('strong', {text: names.user}), h('small', {text: names.profile + ' profile'}))), rows);
  const scrim = h('div', {class: 'acct-scrim', hidden: true});
  document.body.append(scrim, menu);
  let anchor = null, open = false;
  const items = () => [...menu.querySelectorAll('[role=menuitem]')];
  function place() {
    if (matchMedia('(max-width:800px)').matches) { menu.dataset.kind = 'sheet'; menu.removeAttribute('style'); return; }
    menu.dataset.kind = 'popover';
    const box = anchor.getBoundingClientRect(), width = 296;
    menu.style.width = width + 'px';
    menu.style.left = Math.max(8, Math.min(box.left, innerWidth - width - 8)) + 'px';
    menu.style.top = Math.min(box.bottom + 6, innerHeight - menu.offsetHeight - 8) + 'px';
  }
  function openMenu(from) {
    anchor = from; open = true; menu.hidden = false; scrim.hidden = false; menu.dataset.state = 'open';
    for (const b of [button, chip]) b?.setAttribute('aria-expanded', 'false');
    from.setAttribute('aria-expanded', 'true');
    place(); items()[0].focus();
  }
  function closeMenu(quick) {
    if (!open) return;
    open = false; for (const b of [button, chip]) b?.setAttribute('aria-expanded', 'false');
    const finish = () => { if (!open) { menu.hidden = true; scrim.hidden = true; } };
    if (quick || matchMedia('(prefers-reduced-motion: reduce)').matches) { finish(); } else { menu.dataset.state = 'closing'; setTimeout(finish, 180); }
    if (!quick) anchor?.focus();
  }
  for (const b of [button, chip]) b?.addEventListener('click', () => open ? closeMenu() : openMenu(b));
  scrim.addEventListener('click', () => closeMenu());
  document.addEventListener('pointerdown', event => { if (open && !menu.contains(event.target) && !button.contains(event.target) && !chip?.contains(event.target)) closeMenu(true); });
  menu.addEventListener('keydown', event => {
    const list = items(), at = list.indexOf(document.activeElement);
    if (event.key === 'Escape') { event.preventDefault(); event.stopPropagation(); closeMenu(); }
    else if (event.key === 'ArrowDown') { event.preventDefault(); list[(at + 1) % list.length].focus(); }
    else if (event.key === 'ArrowUp') { event.preventDefault(); list[(at - 1 + list.length) % list.length].focus(); }
    else if (event.key === 'Home') { event.preventDefault(); list[0].focus(); }
    else if (event.key === 'End') { event.preventDefault(); list[list.length - 1].focus(); }
    else if (event.key === 'Tab') closeMenu(true);
  });
  addEventListener('resize', () => { if (open) place(); });
}

/* ----------------------------------------------------------------- gate */
async function gate() {
  account = describe(await instance('state'));
  bindProfile(account.session);   // from here on this page only ever acts on the profile it opened
  window.FloydOnboarding.account = account;
  let moved = false;
  try { moved = !!sessionStorage.getItem('floydbot-profile-moved'); sessionStorage.removeItem('floydbot-profile-moved'); } catch { /* no storage: no notice */ }
  if (account.session && account.user) {
    setupAccount();
    if (moved) toast('Another tab changed the profile, so this page reloaded. You are now in ' + account.user.name + ' · ' + (account.profile?.name || '') + '.');
    return;
  }
  mount(account.first ? 'first' : 'pick');
  return new Promise(() => {});    // a sign-in ends in a reload, so the app never starts signed out
}
window.FloydOnboarding = {
  gate, account: null,
  open(mode, options = {}) { if (account) mount(mode, {closable: true, ...options}); },
  phone(opener) { if (account) mount('rerun', {closable: true, start: 'phone', opener}); }
};
})();
