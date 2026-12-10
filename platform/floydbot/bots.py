"""Owner-defined bot identities and reporting relationships."""
import base64
import re
import shutil
from . import access, context
from .store import uid


def avatar(value):
    if not value:
        return '', None
    if str(value).startswith('/media/'):
        return str(value), None
    try:
        header, encoded = value.split(',', 1)
        data = base64.b64decode(encoded, validate=True)
        valid = ((header == 'data:image/png;base64' and data.startswith(b'\x89PNG\r\n\x1a\n')) or
                 (header == 'data:image/jpeg;base64' and data.startswith(b'\xff\xd8\xff')))
        if not valid:
            raise ValueError()
    except (ValueError, TypeError, AttributeError):
        raise ValueError('Choose a PNG or JPEG image for the avatar.') from None
    return value, (header.split(';')[0].removeprefix('data:'), data)


def save(store, data):
    # Serialize updates so two simultaneous edits cannot create a reporting cycle.
    with store.lock:
        identity = data.get('id') or uid()
        old = store.get('bots', identity) or {}
        bot = {**old, **{k: data[k] for k in ('name', 'instructions', 'knowledge', 'color',
               'provider_id', 'model', 'avatar', 'is_orchestrator', 'orchestrator_id',
               'report_only_to_orchestrator', 'role', 'card_mission', 'card_skills',
               'preset_key', 'skill_paths', 'skill_ids', 'zapier_connection_ids', 'mcp_connection_ids') if k in data}, 'id': identity}
        if 'skill_ids' in bot:
            if not isinstance(bot['skill_ids'], list): raise ValueError('Choose skills from the library.')
            bot['skill_ids'] = list(dict.fromkeys(str(x) for x in bot['skill_ids']))
        if 'mcp_connection_ids' in bot:
            if not isinstance(bot['mcp_connection_ids'], list): raise ValueError('Choose connections from Connected apps.')
            bot['mcp_connection_ids'] = list(dict.fromkeys(str(x) for x in bot['mcp_connection_ids']))
        if bot.get('zapier_connection_ids') is not None:
            if not isinstance(bot['zapier_connection_ids'], list):
                raise ValueError('Choose Zapier connections from Connected apps.')
            bot['zapier_connection_ids'] = list(dict.fromkeys(str(x) for x in bot['zapier_connection_ids']))
        bot['name'] = str(bot.get('name', '')).strip()
        if not bot['name']:
            raise ValueError('Give your bot a name.')
        bot.setdefault('provider_id', '')
        bot.setdefault('model', '')
        if bot['provider_id'] and (not store.get('providers', bot['provider_id']) or not bot['model'].strip()):
            raise ValueError('Choose the provider and model you want this bot to use.')
        if not bot['provider_id']:
            bot['model'] = ''
        stored_avatar, media = avatar(bot.get('avatar', ''))
        if media:
            saved = store.media_save(media[1], media[0], owner_kind='bot', owner_id=identity)
            stored_avatar = saved['url']
            bot['avatar_media'] = saved['id']
        elif not stored_avatar:
            bot.pop('avatar_media', None)
        bot['avatar'] = stored_avatar
        for key in ('is_orchestrator', 'report_only_to_orchestrator'):
            bot[key] = bot.get(key, False) is True
        parent = bot['orchestrator_id'] = bot.get('orchestrator_id') or ''
        if parent:
            selected = store.get('bots', parent)
            if not selected or not selected.get('is_orchestrator'):
                raise ValueError('Choose one of your designated orchestrators.')
            seen = {identity}
            while selected:
                if selected['id'] in seen:
                    raise ValueError('A bot cannot report to itself or to one of its own reports.')
                seen.add(selected['id'])
                selected = store.get('bots', selected.get('orchestrator_id', ''))
        else:
            bot['report_only_to_orchestrator'] = False
        if isinstance(bot.get('skill_paths'), str):
            bot['skill_paths'] = [p.strip() for p in bot['skill_paths'].splitlines() if p.strip()]
        if 'skill_paths' in data:
            for folder in bot.get('skill_paths') or []: access.check(store, folder)
        root = context.ensure(store, bot)
        if old and (root / 'IDENTITY.md').read_text() == old['name'] + '\n' + old.get('role', ''):
            context.atomic_write(root / 'IDENTITY.md', bot['name'] + '\n' + bot.get('role', ''))
        # A profile/model save must not overwrite a Markdown edit using its old DB mirror.
        if 'instructions' in data and (not old or data['instructions'] != old.get('instructions', '')):
            context.save_file(root / 'AGENTS.md', bot.get('instructions', ''))
        bot['instructions'] = (root / 'AGENTS.md').read_text()
        if 'prompt_layers' in data: context.save_layers(store, bot, data['prompt_layers'])
        if 'prompt_layers' in data: bot['instructions'] = (root / 'AGENTS.md').read_text()
        store.put('bots', bot)
        if old.get('is_orchestrator') and not bot['is_orchestrator']:
            # The editor explains that removing this role makes its team independent.
            for child in store.all('bots'):
                if child.get('orchestrator_id') == identity:
                    store.put('bots', {**child, 'orchestrator_id': '', 'report_only_to_orchestrator': False})
        return bot


def delete(store, bot_id, confirm=False):
    """Report, then remove, a bot and every record that belongs to it.

    A dry run returns the impact and changes nothing. Confirming detaches the
    bot's specialists, deletes its conversations, runs, schedules, tasks,
    memories, knowledge, reports, artifacts, media and context files, and
    leaves unrelated bots and workspace files untouched.
    """
    bot = store.get('bots', bot_id)
    if not bot:
        raise ValueError('Bot not found.')
    if bot_id == 'floyd':
        raise ValueError('The built-in Floyd bot cannot be deleted.')
    chats = [chat for chat in store.all('chats') if chat.get('bot_id') == bot_id]
    chat_ids = {chat['id'] for chat in chats}
    runs = [run for run in store.all('runs')
            if run.get('bot_id') == bot_id or run.get('chat_id') in chat_ids]
    active = [run for run in runs if run.get('status') in ('queued', 'running', 'waiting')]
    if active:
        raise ValueError('Stop this bot’s active work before deleting it. Finish or stop its current run, then delete the bot.')
    active_ids = {run['id'] for run in store.active_runs()}
    dependent = [run for run in runs if run.get('parent_run_id') in active_ids]
    if dependent:
        raise ValueError('This bot is part of an active delegated task. Let the orchestrator finish before deleting it.')
    children = [other for other in store.all('bots') if other.get('orchestrator_id') == bot_id]
    schedules = [job for job in store.all('schedules') if job.get('bot_id') == bot_id]
    tasks = {item['id']: item for item in store.tasks(assignee_id=bot_id, limit=1000)}
    tasks.update({item['id']: item for item in store.tasks(bot_id=bot_id, limit=1000)})
    memories = store.memories(bot_id=bot_id, limit=1000)
    knowledge = store.knowledge_docs(bot_id=bot_id, limit=500)
    reports = [report for report in store.all('reports')
               if bot_id in (report.get('orchestrator_id'), report.get('worker_bot_id'))]
    artifacts = {item['id']: item for item in store.artifacts(bot_id=bot_id, limit=500)}
    for chat_id in chat_ids:
        for item in store.artifacts(chat_id=chat_id, limit=500):
            artifacts[item['id']] = item
    for run in runs:
        for item in store.artifacts(run_id=run['id'], limit=500):
            artifacts[item['id']] = item
    media = store.media_for_owner('bot', bot_id)
    messages = sum(len(store.messages(chat_id, limit=10000)) for chat_id in chat_ids)
    heartbeat = store.get('heartbeats', bot_id)
    context_dir = context.directory(store, bot_id)
    context_files = [path for path in context_dir.rglob('*') if path.is_file()] if context_dir.exists() else []
    counts = {'chats': len(chats), 'messages': messages, 'runs': len(runs),
              'schedules': len(schedules), 'tasks': len(tasks), 'memories': len(memories),
              'knowledge': len(knowledge), 'reports': len(reports), 'artifacts': len(artifacts),
              'media': len(media), 'context_files': len(context_files),
              'heartbeats': 1 if heartbeat else 0}
    plan = {'confirm': bool(confirm), 'bot': {'id': bot['id'], 'name': bot.get('name', '')},
            'children': [{'id': child['id'], 'name': child.get('name', '')} for child in children],
            'counts': counts}
    if not confirm:
        return plan
    result = store.purge_bot(bot_id)
    for chat_id in result.get('chat_ids', []):
        safe = re.sub(r'[^\w-]', '_', str(chat_id))[:64] or 'unfiled'
        folder = store.directory / 'attachments' / safe
        if folder.exists():
            shutil.rmtree(folder, ignore_errors=True)
    for path in result.get('artifact_paths', []):
        store.discard_artifact_file(path)
    for artifact_id in result.get('artifact_ids', []):
        (store.directory / 'thumbs' / (artifact_id + '.png')).unlink(missing_ok=True)
    media_root = (store.directory / 'media').resolve()
    for name in result['media_files']:
        path = (media_root / name).resolve()
        if path.parent == media_root:
            try:
                path.unlink()
            except FileNotFoundError:
                pass
    if context_dir.exists() and context_dir.parent == store.directory / 'agents':
        shutil.rmtree(context_dir)
    return {**plan, 'confirm': True, 'deleted': bot_id,
            'counts': {**counts, **result['counts']},
            'children': [{'id': child['id'], 'name': child.get('name', '')}
                         for child in result['children']]}


def public(store, bot):
    return {**bot, 'instructions': (context.ensure(store, bot) / 'AGENTS.md').read_text()}


def team(store, bot_id):
    return [b for b in store.all('bots') if b.get('orchestrator_id') == bot_id]


def summary(bot):
    return {k: bot.get(k, '') for k in ('id', 'name', 'instructions', 'provider_id', 'model',
                                       'is_orchestrator', 'orchestrator_id', 'report_only_to_orchestrator')}
