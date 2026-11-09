"""Small streaming adapters. Provider choice is independent of the coding runner."""
import json
import os
import subprocess
import time
import urllib.error
import urllib.parse
import urllib.request
from . import cache

KINDS = ('openai', 'anthropic', 'ollama')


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
        return os.environ.get(profile['key_env'], '')
    if not profile.get('has_key'):
        return ''
    p = subprocess.run(['/usr/bin/security', 'find-generic-password', '-s',
                        'FLOYDBOT', '-a', profile['id'], '-w'], capture_output=True, text=True)
    if p.returncode:
        raise ValueError('The saved API key could not be read from macOS Keychain.')
    return p.stdout.rstrip('\n')


def secret_save(identity, value):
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
    with store.lock:
        current = store.get('providers', identity)
        if not current: raise ValueError('Provider not found.')
        if connection != tuple(current.get(k) for k in ('kind', 'base_url', 'key_env', 'has_key', 'include_cloud')):
            return current  # A newer owner connection edit takes precedence over this request.
        current.update(update)
        current['models'] = list(dict.fromkeys(saved_models(current) + [m['id'] for m in found]))
        return store.put('providers', current)


def _anthropic_messages(messages):
    result = []
    for m in messages:
        role = m['role']
        if role == 'system': continue
        if role == 'tool':
            item = {'role': 'user', 'content': [{'type': 'tool_result', 'tool_use_id': m['tool_call_id'], 'content': m['content']}]}
        elif m.get('tool_calls'):
            blocks = [{'type': 'text', 'text': m['content']}] if m.get('content') else []
            blocks += [{'type': 'tool_use', 'id': t['id'], 'name': t['function']['name'],
                        'input': json.loads(t['function']['arguments'])} for t in m['tool_calls']]
            item = {'role': role, 'content': blocks}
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
    model = profile.get('model', '').strip()
    if not model: raise ValueError('Choose a model in Settings.')
    body = {'model': model, 'messages': messages, 'stream': True}
    path = '/chat/completions'
    if tools: body['tools'] = tools
    if kind == 'openai': body['stream_options'] = {'include_usage': True}
    if kind == 'ollama':
        path = '/api/chat'
        body['think'] = False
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
    content, calls, usage = '', {}, {}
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
                for call in msg.get('tool_calls', []):
                    i = len(calls)
                    calls[i] = {'id': 'call_' + str(i), 'type': 'function', 'function': {'name': call['function']['name'], 'arguments': json.dumps(call['function']['arguments'])}}
                if event.get('done'):
                    usage = {k: event[k] for k in ('prompt_eval_count', 'eval_count') if k in event}
                    final_usage = True
            elif kind == 'anthropic':
                typ = event.get('type')
                block = event.get('content_block', {})
                if typ == 'content_block_start' and block.get('type') == 'tool_use':
                    calls[event['index']] = {'id': block['id'], 'type': 'function', 'function': {'name': block['name'], 'arguments': ''}}
                d = event.get('delta', {})
                if d.get('type') == 'text_delta': delta = d.get('text', '')
                if d.get('type') == 'input_json_delta': calls[event['index']]['function']['arguments'] += d['partial_json']
                usage.update(event.get('message', {}).get('usage', {}))
                usage.update(event.get('usage', {}))
                if typ in ('message_delta', 'message_stop'): final_usage = True
            else:
                d = (event.get('choices') or [{}])[0].get('delta', {})
                delta = d.get('content') or ''
                for c in d.get('tool_calls', []):
                    entry = calls.setdefault(c['index'], {'id': '', 'type': 'function', 'function': {'name': '', 'arguments': ''}})
                    if c.get('id'): entry['id'] = c['id']
                    entry['function']['name'] += c.get('function', {}).get('name', '')
                    entry['function']['arguments'] += c.get('function', {}).get('arguments', '')
                if event.get('usage'):
                    usage = event['usage']
                    final_usage = True
            if delta:
                content += delta
                emit('delta', {'text': delta})
    message = {'role': 'assistant', 'content': content}
    if calls: message['tool_calls'] = [calls[k] for k in sorted(calls)]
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
        if m.get('content'): body['input'].append({'role': m['role'], 'content': m['content']})
        for call in m.get('tool_calls', []):
            body['input'].append({'type': 'function_call', 'call_id': call['id'], 'name': call['function']['name'], 'arguments': call['function']['arguments']})
    if tools:
        body['tools'] = [{'type': 'function', **t['function'], 'strict': False} for t in tools]
    limit = profile.get('_output_limit') or opt.get('max_output_tokens')
    if limit: body['max_output_tokens'] = int(limit)
    return body


def stream_responses(profile, messages, tools, emit, cancelled):
    body = response_body(profile, messages, tools)
    output, content, usage = [], '', {}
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
            if typ == 'response.completed':
                result = event['response']
                output, usage = result.get('output', []), result.get('usage', {})
                final_usage = True
            if typ == 'response.incomplete':
                raise ValueError('Provider response was incomplete: ' + str(event['response'].get('incomplete_details')))
    msg = {'role': 'assistant', 'content': content}
    if output:
        msg['response_items'] = output
        calls = [{'id': item['call_id'], 'type': 'function', 'function': {'name': item['name'], 'arguments': item['arguments']}}
                 for item in output if item['type'] == 'function_call']
        if calls: msg['tool_calls'] = calls
    if not output and not cancelled.is_set(): raise ValueError('Provider stream ended without a completed response.')
    return msg, cache.normalize('openai', usage, final=final_usage)
