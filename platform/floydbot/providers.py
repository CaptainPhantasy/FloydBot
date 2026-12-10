"""Small streaming adapters. Provider choice is independent of the coding runner."""
import base64
import json
import mimetypes
import os
import subprocess
import time
import urllib.error
import urllib.parse
import urllib.request
from . import cache, redact

KINDS = ('openai', 'anthropic', 'ollama')


def model_options(profile):
    """Raw per-model owner options, without cache-mode inference."""
    return dict((profile.get('model_options') or {}).get(profile.get('model', ''), {}))


def capabilities(profile):
    """Capabilities the owner can rely on, with conservative defaults.

    Providers do not publish a portable capability document, so the fallback is
    the smallest useful set: tools and text. The owner can override any field in
    that model's options.
    """
    opt = model_options(profile)
    kind, model = profile.get('kind', ''), str(profile.get('model', ''))
    lowered = model.lower()
    default_window = 32768 if kind == 'ollama' else 128000
    if kind == 'anthropic': default_window = 200000
    vision_default = (
        kind == 'anthropic' or
        (kind == 'openai' and any(x in lowered for x in ('gpt-4o', 'gpt-4.1', 'gpt-5', 'o3', 'o4'))) or
        (kind == 'ollama' and any(x in lowered for x in ('llava', 'vision', 'qwen2-vl', 'qwen2.5-vl', 'gemma3', 'minicpm-v')))
    )
    return {
        'tools': bool(opt.get('tools', True)),
        'vision': bool(opt.get('vision', vision_default)),
        'audio': bool(opt.get('audio', False)),
        'pdf_native': bool(opt.get('pdf_native', False)),
        'reasoning': bool(opt.get('reasoning', any(x in lowered for x in ('o1', 'o3', 'o4', 'reason', 'thinking')))),
        'context_window': int(opt.get('context_window') or profile.get('context_window') or default_window),
        'max_output': int(opt.get('max_output_tokens') or profile.get('max_tokens') or 8192),
    }


def estimate_tokens(value):
    """Conservative local estimate; provider-reported usage remains authoritative."""
    try: text = json.dumps(value, ensure_ascii=False)
    except (TypeError, ValueError): text = str(value)
    images = 0
    def count(item):
        nonlocal images
        if isinstance(item, dict):
            if item.get('type') == 'image': images += 1
            for child in item.values(): count(child)
        elif isinstance(item, list):
            for child in item: count(child)
    count(value)
    return max(1, int(len(text.encode()) / 3.5) + 8 + images * 1000)


def saved_models(profile):
    """Keep owner-entered model names, including legacy single-model profiles."""
    names = profile.get('models', [])
    if isinstance(names, str): names = names.splitlines()
    if not isinstance(names, list): raise ValueError('Enter one model name per line.')
    return list(dict.fromkeys(str(x).strip() for x in [profile.get('model', ''), *names] if str(x).strip()))


def selection(store, chat):
    """Resolve saved owner choices only. Never rank, discover, retry or switch models."""
    settings = store.get('settings', 'main')
    bot = store.get('bots', chat.get('bot_id', 'floyd')) or {}
    if chat.get('provider_id'):
        identity, model, source = chat['provider_id'], chat.get('model', ''), 'conversation'
    elif bot.get('provider_id'):
        identity, model, source = bot['provider_id'], bot.get('model', ''), 'bot'
    else:
        identity, model, source = settings.get('provider_id', ''), settings.get('model', ''), 'owner_default'
    profile = store.get('providers', identity) if identity else None
    if not profile: raise ValueError('Choose a provider and model in Models & providers or in this bot’s settings.')
    # Older saved owner selections contain their model on the provider profile.
    selected = model or (profile.get('model', '') if source != 'bot' else '')
    if not selected: raise ValueError('Choose a model for this bot or set your default in Models & providers.')
    return {**profile, 'model': selected}, source


def secret_get(profile):
    if profile.get('key_env'):
        value = os.environ.get(profile['key_env'], '')
        redact.register(value)
        return value
    if not profile.get('has_key'):
        return ''
    p = subprocess.run(['/usr/bin/security', 'find-generic-password', '-s',
                        'FLOYDBOT', '-a', profile['id'], '-w'], capture_output=True, text=True)
    if p.returncode:
        raise ValueError('The saved API key could not be read from macOS Keychain.')
    value = p.stdout.rstrip('\n')
    redact.register(value)
    return value


def secret_save(identity, value):
    redact.register(value)
    # Pipe an interactive Keychain command so the key is absent from process arguments.
    def quote(s):
        return '"' + s.replace('\\', '\\\\').replace('"', '\\"').replace('\n', '') + '"'
    command = 'add-generic-password -U -s FLOYDBOT -a ' + quote(identity) + ' -w ' + quote(value) + '\n'
    p = subprocess.run(['/usr/bin/security', '-i'], input=command, capture_output=True, text=True)
    # security -i can return 0 even when an inner command fails: confirm via a read.
    check = subprocess.run(['/usr/bin/security', 'find-generic-password', '-s', 'FLOYDBOT',
                            '-a', identity, '-w'], capture_output=True, text=True)
    if check.returncode or check.stdout.rstrip('\n') != value:
        raise ValueError('API key was not saved to macOS Keychain. You can use an environment variable instead.')


def secret_delete(identity):
    # 44 is the documented "item not found" status.
    p = subprocess.run(['/usr/bin/security', 'delete-generic-password', '-s', 'FLOYDBOT', '-a', identity],
                       capture_output=True, text=True)
    if p.returncode not in (0, 44):
        raise ValueError('The saved API key could not be removed from macOS Keychain.')


def _usage(store, identity):
    """What in one profile still points at this provider."""
    settings = store.get('settings', 'main') or {}
    return {'bots': [bot.get('name', '') for bot in store.all('bots') if bot.get('provider_id') == identity],
            'default': settings.get('provider_id') == identity,
            'chats': [chat.get('title', '') for chat in store.all('chats') if chat.get('provider_id') == identity],
            'schedules': [job.get('name', '') for job in store.all('schedules') if job.get('provider_id') == identity],
            'active_runs': len([run for run in store.active_runs() if run.get('provider_id') == identity])}


def delete(store, identity, confirm=False):
    """Report, then remove, a provider and its saved key."""
    profile = store.get('providers', identity)
    if not profile:
        raise ValueError('Provider not found.')
    store.provider_assert_editable(identity)  # before any Keychain change: only the owner may remove a key
    blockers = _usage(store, identity)
    others = 0
    for peer in store.peer_stores():
        if peer is store: continue
        use = _usage(peer, identity)
        if peer.user_id == store.user_id:  # the owner's other profiles can be fixed by the owner: they block
            for field in ('bots', 'chats', 'schedules'): blockers[field] += use[field]
            blockers['default'] = blockers['default'] or use['default']
            blockers['active_runs'] += use['active_runs']
        else:  # other users' work is reported by count only, never by name
            others += len(use['bots']) + len(use['chats']) + len(use['schedules']) + use['active_runs'] + use['default']
    blocked = any((blockers['bots'], blockers['default'], blockers['chats'],
                   blockers['schedules'], blockers['active_runs']))
    plan = {'provider': {'id': identity, 'name': profile.get('name', '')},
            'models': list(profile.get('models') or []),
            'key_stored': bool(profile.get('has_key')),
            'blockers': blockers}
    if store.instance is not None: plan['used_by_others'] = others
    if not confirm:
        return plan
    if blocked:
        parts = []
        if blockers['bots']:
            parts.append(f"{len(blockers['bots'])} bot(s): " + ', '.join(blockers['bots']))
        if blockers['default']:
            parts.append('your default model')
        if blockers['chats']:
            parts.append(f"{len(blockers['chats'])} conversation(s): " + ', '.join(blockers['chats'][:5]))
        if blockers['schedules']:
            parts.append(f"{len(blockers['schedules'])} schedule(s): " + ', '.join(blockers['schedules'][:5]))
        if blockers['active_runs']:
            parts.append(f"{blockers['active_runs']} active run(s)")
        raise ValueError('This provider is still in use. Reassign or remove: ' + '; '.join(parts))
    if profile.get('has_key'):
        secret_delete(identity)
    store.delete_document('providers', identity)
    store.audit('provider-delete', identity, detail={'name': profile.get('name', '')})
    return {**plan, 'deleted': identity}


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        raise ValueError('Provider redirected the request. Set its final API address in settings.')


def request(profile, path, body=None, timeout=180):
    base = profile['base_url'].rstrip('/')
    parsed = urllib.parse.urlsplit(base)
    if parsed.scheme not in ('http', 'https') or not parsed.hostname or parsed.username:
        raise ValueError('Enter a complete http:// or https:// API address without embedded credentials.')
    headers = {'Content-Type': 'application/json'}
    key = secret_get(profile)
    if profile['kind'] == 'anthropic':
        headers['anthropic-version'] = '2023-06-01'
        if key: headers['x-api-key'] = key
    elif key:
        headers['Authorization'] = 'Bearer ' + key
    req = urllib.request.Request(base + path, data=None if body is None else json.dumps(body).encode(), headers=headers)
    try:
        return urllib.request.build_opener(NoRedirect).open(req, timeout=timeout)
    except urllib.error.HTTPError as e:
        detail = e.read(1600).decode(errors='replace')
        if key: detail = detail.replace(key, '[redacted]')
        raise ValueError(f'Provider returned HTTP {e.code}: {detail}') from None


def models(profile, timeout=20):
    path = '/api/tags' if profile['kind'] == 'ollama' else '/models'
    result, cursors = [], set()
    while True:
        with request(profile, path, timeout=timeout) as r:
            data = json.load(r)
        if profile['kind'] == 'ollama':
            return [{'id': x['name'], 'remote': bool(x.get('remote_host'))} for x in data.get('models', [])]
        result.extend({'id': x['id']} for x in data.get('data', []))
        if not data.get('has_more'): return list({m['id']: m for m in result}.values())
        cursor = data.get('last_id')
        if not cursor or cursor in cursors:
            raise ValueError('Provider returned an incomplete model list. Add model names manually or retry discovery.')
        cursors.add(cursor)
        path = '/models?after_id=' + urllib.parse.quote(cursor, safe='')


def cloud_enabled(profile):
    url = urllib.parse.urlsplit(profile.get('base_url', ''))
    return profile.get('include_cloud', url.hostname in ('localhost', '127.0.0.1', '::1') and url.port == 11434 and url.path in ('', '/'))


def catalog(profile):
    """Import available names, never select a model or send prompts to it."""
    found = models(profile)
    warning = ''
    if profile['kind'] == 'ollama' and cloud_enabled(profile):
        try:
            # The public catalog needs no credentials from the configured local service.
            remote = models({'kind': 'ollama', 'base_url': 'https://ollama.com'})
            for item in remote:
                name = item['id']
                alias = name + ('-cloud' if ':' in name else ':cloud')
                found.append({'id': alias, 'remote': True, 'source': 'Ollama cloud'})
        except Exception as e:
            warning = 'Local models loaded. Ollama cloud catalog could not refresh: ' + str(e)
    return list({m['id']: m for m in found}.values()), warning


def sync(store, identity, force=False):
    profile = store.get('providers', identity)
    if not profile: raise ValueError('Provider not found.')
    if not force and time.time() - profile.get('catalog_checked', 0) < 3600:
        return profile
    connection = tuple(profile.get(k) for k in ('kind', 'base_url', 'key_env', 'has_key', 'include_cloud'))
    try:
        found, warning = catalog(profile)
        update = {'catalog': found, 'catalog_error': '', 'catalog_warning': warning,
                  'catalog_checked': time.time(), 'catalog_updated': time.time()}
    except Exception as e:
        update = {'catalog_error': str(e), 'catalog_checked': time.time()}
        found = []
    with store.lock_for('providers'):  # the instance lock when connections are shared across profiles
        current = store.get('providers', identity)
        if not current: raise ValueError('Provider not found.')
        if connection != tuple(current.get(k) for k in ('kind', 'base_url', 'key_env', 'has_key', 'include_cloud')):
            return current  # A newer owner connection edit takes precedence over this request.
        current.update(update)
        current['models'] = list(dict.fromkeys(saved_models(current) + [m['id'] for m in found]))
        return store.put('providers', current)


def _data_url(part):
    value = part.get('data_url') or part.get('url') or ''
    if not value.startswith('data:'):
        path = part.get('path')
        if path and os.path.isfile(path):
            mime = part.get('mime') or mimetypes.guess_type(path)[0] or 'image/png'
            with open(path, 'rb') as handle: value = 'data:' + mime + ';base64,' + base64.b64encode(handle.read()).decode()
    if not value.startswith('data:'): return None
    header, encoded = value.split(',', 1)
    mime = header[5:].split(';', 1)[0] or 'image/png'
    return mime, encoded


def _openai_content(message):
    parts = message.get('content_parts') or []
    if not parts: return message.get('content') or ''
    # Preserve the plain-string form when there is no non-text block. This is
    # the broadest compatible shape and keeps prompt-cache prefixes stable.
    if all(part.get('type') == 'text' for part in parts):
        return '\n'.join(part.get('text', '') for part in parts) or (message.get('content') or '')
    blocks = []
    for part in parts:
        kind = part.get('type')
        if kind == 'text': blocks.append({'type': 'text', 'text': part.get('text', '')})
        elif kind == 'image':
            data = _data_url(part)
            if data: blocks.append({'type': 'image_url', 'image_url': {'url': 'data:' + data[0] + ';base64,' + data[1]}})
            elif part.get('text'): blocks.append({'type': 'text', 'text': part['text']})
        elif kind in ('file', 'audio', 'citation', 'artifact'):
            if part.get('text'): blocks.append({'type': 'text', 'text': part['text']})
    return blocks or (message.get('content') or '')


def _anthropic_content(message):
    parts = message.get('content_parts') or []
    blocks = []
    for part in parts:
        kind = part.get('type')
        if kind == 'text': blocks.append({'type': 'text', 'text': part.get('text', '')})
        elif kind == 'image':
            data = _data_url(part)
            if data: blocks.append({'type': 'image', 'source': {'type': 'base64', 'media_type': data[0], 'data': data[1]}})
            elif part.get('text'): blocks.append({'type': 'text', 'text': part['text']})
        elif kind in ('file', 'audio', 'citation', 'artifact') and part.get('text'):
            blocks.append({'type': 'text', 'text': part['text']})
    if not blocks and message.get('content'): blocks = [{'type': 'text', 'text': message['content']}]
    return blocks or [{'type': 'text', 'text': ' '}]


def _anthropic_messages(messages):
    result = []
    for m in messages:
        role = m['role']
        if role == 'system': continue
        if role == 'tool':
            item = {'role': 'user', 'content': [{'type': 'tool_result', 'tool_use_id': m['tool_call_id'], 'content': m['content']}]}
        elif role == 'assistant' and m.get('tool_calls'):
            blocks = [{'type': 'text', 'text': m['content']}] if m.get('content') else []
            blocks += [{'type': 'tool_use', 'id': t['id'], 'name': t['function']['name'],
                        'input': json.loads(t['function']['arguments'])} for t in m['tool_calls']]
            item = {'role': role, 'content': blocks}
        elif m.get('content_parts'):
            item = {'role': role, 'content': _anthropic_content(m)}
        else:
            item = {'role': role, 'content': m.get('content') or ' '}
        if result and item['role'] == result[-1]['role'] and isinstance(item['content'], list) and isinstance(result[-1]['content'], list):
            result[-1]['content'] += item['content']
        else: result.append(item)
    return result


def stream(profile, messages, tools, emit, cancelled):
    """Return an OpenAI-shaped assistant message plus usage, emitting text as it arrives."""
    kind = profile['kind']
    if cache.options(profile)['cache_mode'] == 'openai-responses':
        return stream_responses(profile, messages, tools, emit, cancelled)
    # Responses continuation items are local metadata for that protocol only.
    # Preserve ordinary text/tool history when the owner changes a conversation's model.
    messages = [{k: v for k, v in m.items() if k != 'response_items'} for m in messages]
    for m in messages:
        if not m.get('content_parts'): continue
        if kind == 'ollama':
            text = '\n'.join(p.get('text', '') for p in m['content_parts'] if p.get('type') in ('text', 'citation', 'artifact', 'file') and p.get('text'))
            images = []
            for part in m['content_parts']:
                if part.get('type') == 'image':
                    data = _data_url(part)
                    if data: images.append(data[1])
            if text: m['content'] = text
            if images: m['images'] = images
            m.pop('content_parts', None)
        elif kind == 'openai':
            m['content'] = _openai_content(m)
            m.pop('content_parts', None)
    model = profile.get('model', '').strip()
    if not model: raise ValueError('Choose a model in Settings.')
    body = {'model': model, 'messages': messages, 'stream': True}
    path = '/chat/completions'
    if tools: body['tools'] = tools
    if kind == 'openai': body['stream_options'] = {'include_usage': True}
    if kind == 'ollama':
        path = '/api/chat'
        # Thinking stays off unless the owner marks this model as a reasoning model.
        body['think'] = bool(model_options(profile).get('reasoning', False))
        body['messages'] = []
        for m in messages:
            m = dict(m)
            if m.get('tool_calls'):
                m['tool_calls'] = [{'function': {'name': t['function']['name'], 'arguments': json.loads(t['function']['arguments'])}} for t in m['tool_calls']]
            body['messages'].append(m)
    elif kind == 'anthropic':
        path = '/messages'
        body['system'] = '\n'.join(m['content'] for m in messages if m['role'] == 'system')
        body['messages'] = _anthropic_messages(messages)
        body['max_tokens'] = int(profile.get('max_tokens', 8192))
        if tools:
            body['tools'] = [{'name': t['function']['name'], 'description': t['function']['description'], 'input_schema': t['function']['parameters']} for t in tools]
    cache.apply(profile, body, messages, tools)
    limit = profile.get('_output_limit') or cache.options(profile).get('max_output_tokens')
    if limit:
        if kind == 'ollama': body['options'] = {'num_predict': int(limit)}
        elif kind == 'anthropic': body['max_tokens'] = int(limit)
        else: body['max_completion_tokens'] = int(limit)
    content, reasoning, calls, usage = '', '', {}, {}
    final_usage = False
    with request(profile, path, body, timeout=int(profile.get('timeout', 180))) as response:
        for raw in response:
            if cancelled.is_set(): break
            line = raw.decode('utf-8').strip()
            if kind != 'ollama':
                if not line.startswith('data:'): continue
                line = line[5:].strip()
                if line == '[DONE]': break
            if not line: continue
            event = json.loads(line)
            if event.get('error'): raise ValueError(str(event['error']))
            delta = ''
            if kind == 'ollama':
                msg = event.get('message', {})
                delta = msg.get('content', '')
                thought = msg.get('thinking') or ''
                if thought:
                    reasoning += thought
                    emit('reasoning_delta', {'text': thought})
                for call in msg.get('tool_calls', []):
                    i = len(calls)
                    calls[i] = {'id': 'call_' + str(i), 'type': 'function', 'function': {'name': call['function']['name'], 'arguments': json.dumps(call['function']['arguments'])}}
                    emit('tool_args_delta', {'index': i, 'name': call['function']['name'],
                                             'text': json.dumps(call['function']['arguments'])})
                if event.get('done'):
                    usage = {k: event[k] for k in ('prompt_eval_count', 'eval_count') if k in event}
                    final_usage = True
            elif kind == 'anthropic':
                typ = event.get('type')
                block = event.get('content_block', {})
                if typ == 'content_block_start' and block.get('type') == 'tool_use':
                    calls[event['index']] = {'id': block['id'], 'type': 'function', 'function': {'name': block['name'], 'arguments': ''}}
                    emit('tool_args_delta', {'index': event['index'], 'name': block['name'], 'text': ''})
                d = event.get('delta', {})
                if d.get('type') == 'text_delta': delta = d.get('text', '')
                if d.get('type') == 'thinking_delta':
                    thought = d.get('thinking', '')
                    reasoning += thought
                    emit('reasoning_delta', {'text': thought})
                if d.get('type') == 'input_json_delta':
                    calls[event['index']]['function']['arguments'] += d['partial_json']
                    emit('tool_args_delta', {'index': event['index'],
                                             'name': calls[event['index']]['function']['name'],
                                             'text': d['partial_json']})
                usage.update(event.get('message', {}).get('usage', {}))
                usage.update(event.get('usage', {}))
                if typ in ('message_delta', 'message_stop'): final_usage = True
            else:
                d = (event.get('choices') or [{}])[0].get('delta', {})
                delta = d.get('content') or ''
                thought = d.get('reasoning_content') or d.get('reasoning') or ''
                if thought:
                    reasoning += thought
                    emit('reasoning_delta', {'text': thought})
                for c in d.get('tool_calls', []):
                    entry = calls.setdefault(c['index'], {'id': '', 'type': 'function', 'function': {'name': '', 'arguments': ''}})
                    if c.get('id'): entry['id'] = c['id']
                    entry['function']['name'] += c.get('function', {}).get('name', '')
                    partial = c.get('function', {}).get('arguments', '')
                    entry['function']['arguments'] += partial
                    if partial: emit('tool_args_delta', {'index': c['index'], 'name': entry['function']['name'], 'text': partial})
                if event.get('usage'):
                    usage = event['usage']
                    final_usage = True
            if delta:
                content += delta
                emit('delta', {'text': delta})
    message = {'role': 'assistant', 'content': content}
    parts = []
    if reasoning: parts.append({'type': 'reasoning', 'text': reasoning})
    if content: parts.append({'type': 'text', 'text': content})
    if calls:
        message['tool_calls'] = [calls[k] for k in sorted(calls)]
        parts.extend({'type': 'tool_call', 'text': c['function']['name'], 'data': c} for c in message['tool_calls'])
    if reasoning: message['reasoning'] = reasoning
    if parts: message['content_parts'] = parts
    return message, cache.normalize(kind, usage, final=final_usage)


def response_body(profile, messages, tools):
    opt = cache.options(profile)
    ttl = opt.get('cache_ttl')
    body = {'model': profile['model'], 'stream': True, 'store': False,
            'include': ['reasoning.encrypted_content'], 'input': [],
            'prompt_cache_key': cache.key(profile, messages, tools),
            'prompt_cache_options': {'mode': 'implicit', 'ttl': ttl if ttl in ('30m', '12h') else '30m'}}
    for m in messages:
        if m.get('response_items'):
            body['input'].extend(m['response_items'])
            continue
        if m['role'] == 'tool':
            body['input'].append({'type': 'function_call_output', 'call_id': m['tool_call_id'], 'output': m['content']})
            continue
        if m['role'] == 'system':
            body['input'].append({'role': 'developer', 'content': [{'type': 'input_text', 'text': m['content'],
                'prompt_cache_breakpoint': {'mode': 'explicit'}}]})
            continue
        if m.get('content_parts'):
            blocks = []
            for part in m['content_parts']:
                if part.get('type') == 'text': blocks.append({'type': 'input_text', 'text': part.get('text', '')})
                elif part.get('type') == 'image':
                    data = _data_url(part)
                    if data: blocks.append({'type': 'input_image', 'image_url': 'data:' + data[0] + ';base64,' + data[1]})
                    elif part.get('text'): blocks.append({'type': 'input_text', 'text': part['text']})
                elif part.get('text'): blocks.append({'type': 'input_text', 'text': part['text']})
            if blocks: body['input'].append({'role': m['role'], 'content': blocks})
        elif m.get('content'): body['input'].append({'role': m['role'], 'content': m['content']})
        for call in m.get('tool_calls', []):
            body['input'].append({'type': 'function_call', 'call_id': call['id'], 'name': call['function']['name'], 'arguments': call['function']['arguments']})
    if tools:
        body['tools'] = [{'type': 'function', **t['function'], 'strict': False} for t in tools]
    limit = profile.get('_output_limit') or opt.get('max_output_tokens')
    if limit: body['max_output_tokens'] = int(limit)
    return body


def stream_responses(profile, messages, tools, emit, cancelled):
    body = response_body(profile, messages, tools)
    output, content, reasoning, usage = [], '', '', {}
    final_usage = False
    with request(profile, '/responses', body, timeout=int(profile.get('timeout', 180))) as response:
        for raw in response:
            if cancelled.is_set(): break
            line = raw.decode().strip()
            if not line.startswith('data:'): continue
            payload = line[5:].strip()
            if payload == '[DONE]': break
            event = json.loads(payload)
            typ = event.get('type')
            if typ in ('error', 'response.failed'):
                raise ValueError(str(event.get('error') or event.get('response', {}).get('error') or event))
            if typ == 'response.output_text.delta':
                content += event['delta']; emit('delta', {'text': event['delta']})
            if typ in ('response.reasoning_summary_text.delta', 'response.reasoning_text.delta'):
                thought = event.get('delta', '')
                if thought:
                    reasoning += thought; emit('reasoning_delta', {'text': thought})
            if typ == 'response.completed':
                result = event['response']
                output, usage = result.get('output', []), result.get('usage', {})
                final_usage = True
            if typ == 'response.incomplete':
                raise ValueError('Provider response was incomplete: ' + str(event['response'].get('incomplete_details')))
    msg = {'role': 'assistant', 'content': content}
    parts = []
    if reasoning: parts.append({'type': 'reasoning', 'text': reasoning}); msg['reasoning'] = reasoning
    if content: parts.append({'type': 'text', 'text': content})
    if output:
        msg['response_items'] = output
        calls = [{'id': item['call_id'], 'type': 'function', 'function': {'name': item['name'], 'arguments': item['arguments']}}
                 for item in output if item['type'] == 'function_call']
        if calls:
            msg['tool_calls'] = calls
            parts.extend({'type': 'tool_call', 'text': c['function']['name'], 'data': c} for c in calls)
    if parts: msg['content_parts'] = parts
    if not output and not cancelled.is_set(): raise ValueError('Provider stream ended without a completed response.')
    return msg, cache.normalize('openai', usage, final=final_usage)
