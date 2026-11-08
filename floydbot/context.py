"""Editable per-bot context files, on-demand skills and durable activity."""
import hashlib
import json
import os
import re
import time
from datetime import datetime
from pathlib import Path

FILES = {'identity': 'IDENTITY.md', 'soul': 'SOUL.md', 'user': 'USER.md',
         'tools': 'TOOLS.md', 'bootstrap': 'BOOTSTRAP.md', 'boot': 'BOOT.md',
         'heartbeat': 'HEARTBEAT.md', 'memory': 'MEMORY.md'}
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
    values = {**DEFAULTS, 'identity': bot['name'] + '\n' + bot.get('role', '')}
    with store.lock:
        for key, filename in FILES.items():
            p = root / filename
            if not p.exists(): atomic_write(p, values.get(key, ''))
        if not (root / 'AGENTS.md').exists(): atomic_write(root / 'AGENTS.md', bot.get('instructions', ''))
        (root / 'skills').mkdir(exist_ok=True)
        (root / 'memory').mkdir(exist_ok=True)
        (root / 'conversations').mkdir(exist_ok=True)
    return root


def layers(store, bot):
    root = ensure(store, bot)
    return {key: (root / filename).read_text() for key, filename in FILES.items()}


def save_layers(store, bot, values):
    if isinstance(values, str): values = json.loads(values)
    if not isinstance(values, dict): raise ValueError('Prompt layers must be a set of named text fields.')
    root = ensure(store, bot)
    with store.lock:
        for key, value in values.items():
            if key in FILES: atomic_write(root / FILES[key], str(value))
        if 'bootstrap' in values:
            state = store.get('agent_context', bot['id']) or {'id': bot['id']}
            state['bootstrapped'] = False
            store.put('agent_context', state)


def skill_catalog(store, bot):
    roots = [ensure(store, bot) / 'skills'] + [Path(p).expanduser() for p in bot.get('skill_paths', [])]
    result = []
    for root in roots:
        if not root.is_dir(): continue
        for p in sorted(root.glob('*/SKILL.md')):
            try: head = p.read_text(errors='replace')[:1800]
            except OSError as e:
                result.append({'name': p.parent.name, 'path': str(p), 'error': str(e)})
                continue
            description = re.search(r'^description:\s*(.*)', head, re.M)
            result.append({'name': p.parent.name, 'description': description.group(1) if description else '', 'path': str(p)})
    return result


def stable_prompt(store, bot):
    values = layers(store, bot)
    parts = [f'## {FILES[k]}\n{values[k]}' for k in ('identity', 'soul', 'user', 'tools') if values[k]]
    parts.append('## AGENTS.md\n' + (ensure(store, bot) / 'AGENTS.md').read_text())
    if bot.get('knowledge'): parts.append('## Owner reference material\n' + bot['knowledge'])
    return '\n\n'.join(parts)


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
    chats = sorted((c for c in store.all('chats') if c.get('bot_id') == bot['id']), key=lambda c: c.get('updated', c.get('created', 0)), reverse=True)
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
        atomic_write(root / 'conversations' / (run['chat_id'] + '.json'), json.dumps({'chat': chat, 'last_run': record, 'messages': store.messages(run['chat_id'])}, ensure_ascii=False, indent=2))
        with (root / 'memory' / (datetime.now().astimezone().date().isoformat() + '.jsonl')).open('a') as f:
            f.write(json.dumps(record) + '\n')
        if run['status'] == 'complete':
            store.put('agent_context', {'id': bot['id'], 'bootstrapped': True, 'last_success': run['id']})


def describe(store, bot):
    return {'layers': layers(store, bot), 'directory': str(directory(store, bot['id'])),
            'skills': skill_catalog(store, bot), 'state': store.get('agent_context', bot['id']) or {}}
