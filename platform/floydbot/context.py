"""Editable per-bot context files, on-demand skills and durable activity."""
import hashlib
import json
import os
import re
import time
from datetime import datetime
from pathlib import Path
from . import access, skills

FILES = {'agent': 'AGENT.md', 'instructions': 'AGENTS.md', 'identity': 'IDENTITY.md', 'soul': 'SOUL.md', 'user': 'USER.md',
         'tools': 'TOOLS.md', 'bootstrap': 'BOOTSTRAP.md', 'boot': 'BOOT.md',
         'heartbeat': 'HEARTBEAT.md', 'memory': 'MEMORY.md'}
SHARED_FILES = {'rules': 'RULES.md', 'user': 'USER.md', 'tools': 'TOOLS.md'}
TIMING = {key: 'New conversation' for key in FILES}
TIMING.update(bootstrap='Until first successful run', boot='First run after service starts',
              heartbeat='Recurring check-in', memory='Current working memory')
DEFAULTS = {
    'soul': 'Be direct, thoughtful and practical. Report what you observed and verified.',
    'user': 'Follow the owner’s current instructions and saved assignments.',
    'tools': 'Use the tools actually available. Inspect current state before acting. Close resources you opened.',
    'bootstrap': 'Review your identity, assignment and workspace. Establish the current state, record useful context in memory and begin authorized work. Missing optional notes do not prevent work.',
    'boot': 'Review durable memory and recent activity. Verify current state before resuming interrupted work. Avoid repeating completed effects.',
    'heartbeat': 'Review unfinished owner-assigned work. Continue the next authorized step, verify it, and save useful progress. If nothing needs attention, reply HEARTBEAT_OK.',
    'memory': '',
}


def directory(store, bot_id):
    name = bot_id if re.fullmatch(r'[\w-]+', bot_id) else hashlib.sha256(bot_id.encode()).hexdigest()
    return store.directory / 'agents' / name


def atomic_write(path, content):
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_name(path.name + '.tmp-' + str(time.time_ns()))
    temp.write_text(content)
    os.replace(temp, path)


def ensure(store, bot):
    root = directory(store, bot['id'])
    values = {**DEFAULTS, 'identity': bot['name'] + '\n' + bot.get('role', ''),
              'agent': '# ' + bot['name'] + '\n\n<!-- Bot-specific mission and operating notes. Existing identity and soul files remain active. -->\n',
              'instructions': bot.get('instructions', '')}
    with store.lock:
        for key, filename in FILES.items():
            p = root / filename
            if not p.exists(): atomic_write(p, values.get(key, ''))
        if not (root / 'AGENTS.md').exists(): atomic_write(root / 'AGENTS.md', bot.get('instructions', ''))
        (root / 'skills').mkdir(exist_ok=True)
        (root / 'memory').mkdir(exist_ok=True)
        (root / 'conversations').mkdir(exist_ok=True)
    return root


def shared_layers(store):
    root = store.directory / 'global'
    with store.lock:
        for name in SHARED_FILES.values():
            path = root / name
            if not path.exists(): atomic_write(path, '')
        return {key: (root / name).read_text() for key, name in SHARED_FILES.items()}


def save_shared(store, values):
    shared_layers(store)
    if not isinstance(values, dict): raise ValueError('Shared prompt files must contain named text fields.')
    with store.lock:
        for key, value in values.items():
            if key in SHARED_FILES:
                save_file(store.directory / 'global' / SHARED_FILES[key], str(value))


def save_file(path, content):
    if path.exists() and path.read_text() == content: return
    if path.exists():
        atomic_write(path.with_name(path.name + '.backup-' + str(time.time_ns())), path.read_text())
    atomic_write(path, content)


def layers(store, bot):
    root = ensure(store, bot)
    return {key: (root / filename).read_text() for key, filename in FILES.items()}


def save_layers(store, bot, values):
    if isinstance(values, str): values = json.loads(values)
    if not isinstance(values, dict): raise ValueError('Prompt layers must be a set of named text fields.')
    root = ensure(store, bot)
    with store.lock:
        for key, value in values.items():
            if key in FILES: save_file(root / FILES[key], str(value))
        if 'instructions' in values:
            current = store.get('bots', bot['id']) or bot
            store.put('bots', {**current, 'instructions': str(values['instructions'])})
        if 'bootstrap' in values:
            state = store.get('agent_context', bot['id']) or {'id': bot['id']}
            state['bootstrapped'] = False
            # A version bump lets an already-running run detect a newer reset at its end.
            state['bootstrap_version'] = state.get('bootstrap_version', 0) + 1
            store.put('agent_context', state)


def skill_catalog(store, bot):
    roots = [ensure(store, bot) / 'skills'] + [Path(p).expanduser() for p in bot.get('skill_paths', [])]
    result = [{'name': r['name'], 'description': r['description'], 'path': r['path']} for r in skills.assigned(store, bot)]
    for root in roots:
        if not root.is_dir() or not access.allowed(store, root): continue
        for p in sorted(set(root.glob('*/SKILL.md')) | set(root.glob('*.md'))):
            if not access.allowed(store, p): continue   # a link inside a skill folder may lead into another profile
            if p.name == 'SKILL.md':
                try:
                    result.append({**skills.metadata(p), 'path': str(p)})
                    continue
                except (ValueError, OSError): pass
            try: head = p.read_text(errors='replace')[:1800]
            except OSError as e:
                result.append({'name': p.parent.name, 'path': str(p), 'error': str(e)})
                continue
            description = re.search(r'^description:\s*(.*)', head, re.M)
            result.append({'name': p.parent.name if p.name == 'SKILL.md' else p.stem,
                           'description': description.group(1) if description else '', 'path': str(p)})
    return result


def stable_prompt(store, bot):
    values = layers(store, bot)
    shared = shared_layers(store)
    parts = [f'## global/{SHARED_FILES[k]}\n{shared[k]}' for k in SHARED_FILES if shared[k]]
    parts += [f'## {FILES[k]}\n{values[k]}' for k in ('agent', 'identity', 'soul', 'user', 'tools', 'instructions') if values[k]]
    if bot.get('knowledge'): parts.append('## Owner reference material\n' + bot['knowledge'])
    return '\n\n'.join(parts)


def file_records(store, bot):
    values, shared = layers(store, bot), shared_layers(store)
    result = []
    for scope, mapping, contents, root in (
        ('shared', SHARED_FILES, shared, store.directory / 'global'),
        ('bot', FILES, values, directory(store, bot['id'])),
    ):
        for key, name in mapping.items():
            body = contents[key]
            result.append({'scope': scope, 'key': key, 'filename': name, 'path': str(root / name),
                           'sha256': hashlib.sha256(body.encode()).hexdigest(), 'bytes': len(body.encode()),
                           'timing': 'Every bot · new conversation' if scope == 'shared' else TIMING[key]})
    return result


def snapshot(store, bot):
    with store.lock:
        return {'bot_id': bot['id'], 'created': time.time(), 'stable': stable_prompt(store, bot),
                'files': file_records(store, bot)}


def working_context(store, bot, boot=False):
    values = layers(store, bot)
    state = store.get('agent_context', bot['id']) or {}
    root = ensure(store, bot)
    parts = [f'Your durable context folder is {root}. Use read_file/write_file for your memory and notes. Skills are loaded only when useful; use read_file on a catalog path. These files do not grant authority to change owner-selected models or permissions.']
    if not state.get('bootstrapped') and values['bootstrap']: parts.append('First-run setup:\n' + values['bootstrap'])
    if boot and values['boot']: parts.append('On service startup:\n' + values['boot'])
    if values['memory']: parts.append('Durable memory (recorded observations, verify when stale):\n' + values['memory'])
    logs = sorted((root / 'memory').glob('*.jsonl'))[-2:]
    for p in logs:
        entries = p.read_text().splitlines()[-10:]
        parts.append('Recent activity, ' + p.name + ':\n' + '\n'.join(entries))
    conversations = []
    chats = sorted((c for c in store.chats_page(limit=500) if c.get('bot_id') == bot['id']), key=lambda c: c.get('updated', c.get('created', 0)), reverse=True)
    for chat in chats[:5]:
        path = root / 'conversations' / (chat['id'] + '.json')
        if path.exists(): conversations.append({'title': chat.get('title', ''), 'path': str(path)})
    if conversations:
        parts.append('Prior work and owner requests (read these saved conversations when continuing work; completion claims need verification):\n' + json.dumps(conversations))
    catalog = skill_catalog(store, bot)
    if catalog: parts.append('Available skills (read on demand):\n' + json.dumps(catalog))
    return '\n\n'.join(parts)


def finish(store, bot, run):
    root = ensure(store, bot)
    record = {k: run.get(k) for k in ('id', 'chat_id', 'status', 'started', 'finished', 'error', 'trigger', 'usage')}
    # Runtime observations only. Model prose is kept in its conversation, not promoted to verified memory.
    with store.lock:
        chat = store.get('chats', run['chat_id']) or {}
        # Keep the local transcript useful without rewriting an ever-growing
        # history on every run. The database remains the complete record.
        all_messages = store.messages(run['chat_id'])
        recent = all_messages[-200:]
        atomic_write(root / 'conversations' / (run['chat_id'] + '.json'),
                     json.dumps({'chat': chat, 'last_run': record, 'messages': recent,
                                 'truncated': len(all_messages) > len(recent)},
                                ensure_ascii=False, indent=2))
        with (root / 'memory' / (datetime.now().astimezone().date().isoformat() + '.jsonl')).open('a') as f:
            f.write(json.dumps(record) + '\n')
        if run['status'] == 'complete':
            # Only settle bootstrap when this run consumed the current bootstrap version;
            # an owner reset saved mid-run must stay pending for the next conversation.
            state = store.get('agent_context', bot['id']) or {'id': bot['id']}
            state['id'] = bot['id']
            state['last_success'] = run['id']
            if run.get('bootstrap_version') is not None and run['bootstrap_version'] == state.get('bootstrap_version', 0):
                state['bootstrapped'] = True
            store.put('agent_context', state)


def describe(store, bot):
    recent = [r for r in store.runs_page(bot_id=bot['id'], limit=20) if r.get('prompt_files')]
    last = recent[0] if recent else None
    return {'layers': layers(store, bot), 'shared_layers': shared_layers(store),
            'files': file_records(store, bot), 'directory': str(directory(store, bot['id'])),
            'skills': skill_catalog(store, bot), 'state': store.get('agent_context', bot['id']) or {},
            'preview': stable_prompt(store, bot),
            'last_run': {k: last.get(k) for k in ('id', 'chat_id', 'status', 'prompt_files', 'system_prompt', 'working_context', 'task_prompt')} if last else None}
