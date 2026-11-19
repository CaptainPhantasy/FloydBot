"""Owner-defined bot identities and reporting relationships."""
import base64
from . import context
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


def public(store, bot):
    return {**bot, 'instructions': (context.ensure(store, bot) / 'AGENTS.md').read_text()}


def team(store, bot_id):
    return [b for b in store.all('bots') if b.get('orchestrator_id') == bot_id]


def summary(bot):
    return {k: bot.get(k, '') for k in ('id', 'name', 'instructions', 'provider_id', 'model',
                                       'is_orchestrator', 'orchestrator_id', 'report_only_to_orchestrator')}
