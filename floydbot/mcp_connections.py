"""Owner-managed MCP connections, using the official SDK for protocol negotiation.

One shared client per connection while runs overlap. Each client's entire async
lifetime stays in one task; leaving it closes its HTTP session or local process.
"""
import asyncio
import base64
import concurrent.futures
import hashlib
import json
import re
import threading
import time
import urllib.parse
import urllib.request
import contextlib
import tempfile
import os
import signal
from contextlib import AsyncExitStack
from pathlib import Path
from . import providers, redact as secret_redact
from .store import uid

REGISTRY = 'https://registry.modelcontextprotocol.io/v0.1/servers'
_pool, _pool_lock = {}, threading.RLock()


def credentials(record):
    value = json.loads(providers.secret_get({'id': 'mcp-' + record['id'], 'has_key': True}))
    for item in (value.get('token'), value.get('url'), *(value.get('headers') or {}).values(), *(value.get('env') or {}).values()):
        secret_redact.register(item)
    return value


def redact(text, config):
    values = [config.get('token', ''), config.get('url', ''), *config.get('headers', {}).values(),
              *config.get('env', {}).values()]
    # Ordinary arguments include workspace paths that tools must return intact.
    args = config.get('args', [])
    for index, argument in enumerate(args):
        flag, separator, value = str(argument).partition('=')
        if re.search(r'(?i)(token|password|secret|api[-_]?key|authorization)', flag) and flag.startswith('-'):
            if separator: values.append(value)
            elif index + 1 < len(args): values.append(args[index + 1])
    for value in sorted((str(v) for v in values if v), key=len, reverse=True):
        text = text.replace(value, '[redacted]')
    return re.sub(r'(?i)(token=|Bearer\s+)[^\s"&<>]+', r'\1[redacted]', text)


def public(record):
    return {k: v for k, v in record.items() if k not in ('tools', 'resources', 'templates', 'prompts')} | {
        'tool_count': len(record.get('tools', [])),
        'actions': [{'name': t['name'], 'title': t.get('title') or t['name'],
                     'description': t.get('description', '')} for t in record.get('tools', [])],
        'resource_count': len(record.get('resources', [])) + len(record.get('templates', [])),
        'prompt_count': len(record.get('prompts', []))}


def catalog(search='', cursor=''):
    query = {'limit': 30, 'version': 'latest'}
    if search: query['search'] = search
    if cursor: query['cursor'] = cursor
    with urllib.request.urlopen(REGISTRY + '?' + urllib.parse.urlencode(query), timeout=20) as r:
        return json.load(r)


class Connection:
    def __init__(self, config, authorization=None):
        self.config, self.ready = config, threading.Event()
        self.authorization = authorization
        self.error, self.loop, self.task, self.queue = None, None, None, None
        self.closed = threading.Event()
        self.thread = threading.Thread(target=self._run, daemon=True, name='floydbot-mcp')
        self.thread.start()

    def _run(self):
        with tempfile.TemporaryFile(mode='w+t') as log:
            self.error_log = log
            try: asyncio.run(self._serve())
            except BaseException as e:
                def messages(error):
                    return '; '.join(messages(child) for child in error.exceptions) if isinstance(error, BaseExceptionGroup) else str(error) or type(error).__name__
                log.seek(0)
                detail = log.read()[-3000:].strip()
                self.error = ValueError(redact(messages(e) + ('\n' + detail if detail else ''), self.config))
                self.ready.set()

    async def _serve(self):
        import httpx2
        from mcp import Client, StdioServerParameters
        from mcp.client.streamable_http import streamable_http_client
        from mcp.client.sse import sse_client
        from mcp.client.stdio import stdio_client
        from mcp.types import Implementation
        self.loop, self.task = asyncio.get_running_loop(), asyncio.current_task()
        self.queue = asyncio.Queue()
        if self.closed.is_set(): raise ValueError('Connection was closed before startup.')
        async with AsyncExitStack() as stack:
            config = self.config
            if config.get('managed_process'):
                process = await asyncio.create_subprocess_exec(config['command'], *config.get('args', []),
                    cwd=config.get('cwd') or None, env={**os.environ, **config.get('env', {})},
                    stdin=asyncio.subprocess.DEVNULL, stdout=self.error_log, stderr=self.error_log, start_new_session=True)
                self.process = process
                async def stop_process():
                    with contextlib.suppress(ProcessLookupError): os.killpg(process.pid, signal.SIGTERM)
                    try: await asyncio.wait_for(process.wait(), 3)
                    except asyncio.TimeoutError:
                        with contextlib.suppress(ProcessLookupError): os.killpg(process.pid, signal.SIGKILL)
                        await process.wait()
                stack.push_async_callback(stop_process)
                parsed = urllib.parse.urlsplit(config['url'])
                deadline = time.monotonic() + 50
                while True:
                    if process.returncode is not None: raise ValueError('The plugin’s server stopped before it could connect.')
                    try:
                        _, writer = await asyncio.wait_for(asyncio.open_connection(parsed.hostname, parsed.port or (443 if parsed.scheme == 'https' else 80)), .5)
                        writer.close(); await writer.wait_closed(); break
                    except (OSError, asyncio.TimeoutError):
                        if time.monotonic() >= deadline: raise ValueError('The plugin’s server did not open its configured address. Check the publisher’s port setting.')
                        await asyncio.sleep(.1)
            if config['transport'] == 'stdio':
                target = stdio_client(StdioServerParameters(command=config['command'], args=config.get('args', []),
                    env=config.get('env', {}), cwd=config.get('cwd') or None), errlog=self.error_log)
            elif config['transport'] == 'sse':
                from . import mcp_oauth
                target = sse_client(config['url'], headers=config.get('headers') or {},
                    auth=mcp_oauth.provider(config, self.authorization) if config.get('oauth') else None)
            else:
                from . import mcp_oauth
                auth = mcp_oauth.provider(config, self.authorization) if config.get('oauth') else None
                http = await stack.enter_async_context(httpx2.AsyncClient(
                    headers=config.get('headers') or {}, auth=auth, timeout=httpx2.Timeout(30, read=300)))
                target = streamable_http_client(config['url'], http_client=http)
            client = await stack.enter_async_context(Client(target, mode='auto',
                read_timeout_seconds=300,
                client_info=Implementation(name='FLOYDBOT', version='1.0.0')))
            self.client = client
            self.ready.set()
            while True:
                method, args, future = await self.queue.get()
                if method == 'close': break
                if future.cancelled(): continue
                try:
                    operation = asyncio.create_task(self._dispatch(client, method, args))
                    while not operation.done():
                        await asyncio.wait({operation}, timeout=.1)
                        if future.cancelled():
                            operation.cancel()
                            break
                    result = await operation
                    if not future.done(): future.set_result(result)
                except asyncio.CancelledError:
                    if not future.done(): future.cancel()
                    if asyncio.current_task().cancelling(): raise
                except Exception as e:
                    if not future.done(): future.set_exception(ValueError(redact(str(e), config)))
                finally:
                    if not operation.done():
                        operation.cancel()
                        with contextlib.suppress(asyncio.CancelledError): await operation

    async def _dispatch(self, client, method, args):
        if method == 'discover':
            found = {'protocol': client.protocol_version,
                     'capabilities': client.server_capabilities.model_dump(by_alias=True, exclude_none=True)}
            for label, verb, attr, capability in (
                ('tools', 'list_tools', 'tools', 'tools'), ('resources', 'list_resources', 'resources', 'resources'),
                ('templates', 'list_resource_templates', 'resource_templates', 'resources'),
                ('prompts', 'list_prompts', 'prompts', 'prompts')):
                found[label], cursor, seen = [], None, set()
                if getattr(client.server_capabilities, capability, None) is None: continue
                while True:
                    try: page = await getattr(client, verb)(cursor=cursor)
                    except Exception as error:
                        # A resource server may offer concrete resources without templates.
                        if label == 'templates' and getattr(getattr(error, 'error', None), 'code', None) == -32601: break
                        raise
                    found[label].extend(x.model_dump(by_alias=True, exclude_none=True) for x in getattr(page, attr))
                    cursor = page.next_cursor
                    if not cursor: break
                    if cursor in seen: raise ValueError('The server repeated a catalog page.')
                    seen.add(cursor)
            return found
        if method == 'tool': result = await client.call_tool(args['name'], args.get('arguments', {}))
        elif method == 'resource': result = await client.read_resource(args['uri'])
        elif method == 'prompt': result = await client.get_prompt(args['name'], args.get('arguments', {}))
        else: raise ValueError('Unknown MCP operation.')
        return result.model_dump(by_alias=True, exclude_none=True)

    def request(self, method, args=None, cancel=None):
        deadline = time.monotonic() + (600 if self.authorization else self.config.get('startup_timeout', 60))
        while not self.ready.wait(.1):
            if self.authorization and self.authorization.get('cancelled'): self.close(); raise ValueError('Sign-in cancelled.')
            if cancel and cancel.is_set(): self.close(); raise ValueError('Connection cancelled.')
            if not self.thread.is_alive(): break
            if time.monotonic() >= deadline:
                self.close()
                raise ValueError('The connection did not finish starting. Check its setup and try again. No app actions were run.')
        if self.error: raise self.error
        if not self.loop or not self.thread.is_alive(): raise ValueError('Connection is closed. Refresh its setup.')
        future = concurrent.futures.Future()
        self.loop.call_soon_threadsafe(self.queue.put_nowait, (method, args or {}, future))
        while True:
            try: return future.result(timeout=.1)
            except concurrent.futures.TimeoutError:
                if cancel and cancel.is_set(): future.cancel(); raise ValueError('Tool cancelled; check its outcome before retrying.')
                if not self.thread.is_alive(): raise self.error or ValueError('Connection closed during the request.')

    def close(self):
        # A connection can be closed while it is still starting.
        self.closed.set()
        self.ready.wait(.1)
        if self.loop and self.thread.is_alive():
            with contextlib.suppress(RuntimeError): self.loop.call_soon_threadsafe(self.task.cancel)
            self.thread.join(timeout=5)


def _address(url):
    parsed = urllib.parse.urlsplit(str(url or '').strip())
    default = 443 if parsed.scheme.lower() == 'https' else 80
    return (parsed.scheme.lower(), (parsed.hostname or '').lower(),
            parsed.port if parsed.port is not None else default)


def normalize(data, old=None):
    config = dict(old or {})
    if data.get('authentication') == 'key': config.pop('oauth', None)
    for key in ('transport', 'command', 'args', 'env', 'cwd', 'url', 'headers', 'oauth', 'managed_process'):
        if key in data: config[key] = data[key]
    config.setdefault('transport', 'http')
    for key in ('args',):
        if isinstance(config.get(key), str): config[key] = json.loads(config[key] or '[]')
    for key in ('env', 'headers'):
        if isinstance(config.get(key), str): config[key] = json.loads(config[key] or '{}')
        if not isinstance(config.get(key, {}), dict): raise ValueError(key + ' must contain name/value pairs.')
        config[key] = {str(k): str(v) for k, v in config.get(key, {}).items()}
    if config['transport'] == 'stdio':
        if not str(config.get('command', '')).strip(): raise ValueError('Choose the program to run.')
        if not isinstance(config.get('args', []), list) or not all(isinstance(a, str) for a in config.get('args', [])):
            raise ValueError('Program arguments must be a list of strings.')
    elif config['transport'] in ('http', 'sse'):
        url = urllib.parse.urlsplit(config.get('url', '').strip())
        if url.scheme not in ('http', 'https') or not url.hostname or url.username:
            raise ValueError('Enter the server’s complete HTTP or HTTPS address.')
        config['url'] = urllib.parse.urlunsplit(url)
        if data.get('token'): config['headers']['Authorization'] = 'Bearer ' + data['token'].strip().removeprefix('Bearer ')
    else: raise ValueError('Choose a remote server or a local program.')
    return config


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    """The probe carries the saved access key, so it never follows a redirect to another address."""
    def redirect_request(self, *args, **kwargs):
        return None


def _speaks_sse(config):
    """True when the address itself answers a GET with an SSE stream, the older MCP transport."""
    request = urllib.request.Request(config['url'], headers={**(config.get('headers') or {}), 'Accept': 'text/event-stream'})
    try:
        with urllib.request.build_opener(_NoRedirect).open(request, timeout=10) as response:
            return response.status == 200 and response.headers.get_content_type() == 'text/event-stream'
    except Exception:
        return False


def save(store, data, authorization=None):
    identity = data.get('id') or uid()
    old = store.get('mcp_connections', identity) or {}
    old_config = credentials(old) if old else {}
    config = normalize(data, old_config)
    sensitive = bool(old_config.get('token') or old_config.get('oauth') or any(old_config.get('headers', {}).values()))
    if (sensitive and not data.get('token') and not authorization
            and old_config.get('url') and config.get('url')
            and _address(old_config['url']) != _address(config['url'])):
        raise ValueError('The server address changed. Enter its access key again so it is saved for the new address.')
    connection, first = Connection(config, authorization), None
    try: discovered = connection.request('discover')
    except Exception as error: first = error
    finally: connection.close()
    if first:
        # Older remote servers speak only SSE. Switch only when the address answers as an SSE stream,
        # never for a plugin's own process or a sign-in, so a real error is reported once and quickly.
        if (config['transport'] != 'http' or config.get('managed_process') or config.get('oauth')
                or authorization or not _speaks_sse(config)):
            raise first
        fallback = {**config, 'transport': 'sse'}
        retry = Connection(fallback, authorization)
        try: discovered = retry.request('discover')
        except Exception: raise first
        finally: retry.close()
        config = fallback
    old_oauth = (old_config.get('oauth') or {}).get('identity')
    new_oauth = (config.get('oauth') or {}).get('identity')
    pending = [item for item in (old_config.get('oauth_cleanup') or []) if item and item != new_oauth]
    if old_oauth and old_oauth != new_oauth and old_oauth not in pending:
        pending.append(old_oauth)
    config.pop('oauth_cleanup', None)
    providers.secret_save('mcp-' + identity, json.dumps(config))
    remaining = []
    for credential in pending:
        try: providers.secret_delete('mcp-oauth-' + credential)
        except Exception: remaining.append(credential)
    if remaining:
        config['oauth_cleanup'] = remaining
        providers.secret_save('mcp-' + identity, json.dumps(config))
        raise ValueError('The connection was updated, but an old sign-in could not be removed from Keychain. Save again to retry the cleanup.')
    disconnect(store, identity)
    record = {**old, **discovered, 'id': identity, 'name': str(data.get('name') or old.get('name') or 'My connection'),
        'authentication': 'oauth' if config.get('oauth') else 'key',
        'transport': config['transport'], 'host': urllib.parse.urlsplit(config.get('url', '')).hostname or config.get('command'),
        'enabled': data.get('enabled', old.get('enabled', True)) is True, 'checked_at': time.time(), 'error': '',
        'source': data.get('source') or old.get('source', {})}
    store.put('mcp_connections', record)
    return public(record)


def disconnect(store, identity):
    with _pool_lock:
        entry = _pool.pop((str(store.directory), identity), None)
    if entry: entry['client'].close()


def delete(store, identity, confirm=False):
    """Report, then remove, a connection, its saved credentials and bot assignments."""
    record = store.get('mcp_connections', identity)
    if not record: raise ValueError('Connection not found.')
    bots = [bot for bot in store.all('bots') if identity in (bot.get('mcp_connection_ids') or [])]
    plan = {'confirm': bool(confirm), 'connection': public(record),
            'bots': [{'id': bot['id'], 'name': bot.get('name', '')} for bot in bots]}
    if not confirm: return plan
    try: old_config = credentials(record)
    except Exception: old_config = {}
    pending = list(old_config.get('oauth_cleanup') or [])
    oauth_identity = (old_config.get('oauth') or {}).get('identity')
    if oauth_identity and oauth_identity not in pending:
        pending.append(oauth_identity)
    disconnect(store, identity)
    for credential in pending:
        providers.secret_delete('mcp-oauth-' + credential)
    providers.secret_delete('mcp-' + identity)
    store.delete_document('mcp_connections', identity)
    for bot in bots:
        store.put('bots', {**bot, 'mcp_connection_ids': [x for x in bot['mcp_connection_ids'] if x != identity]})
    store.audit('mcp-connection-delete', identity, detail={'name': record.get('name', '')})
    return {**plan, 'deleted': identity}


def check(store, identity):
    try: return save(store, {'id': identity})
    except Exception as e:
        old = store.get('mcp_connections', identity)
        if old: store.put('mcp_connections', {**old, 'error': str(e)})
        raise


def toggle(store, identity, enabled):
    record = store.get('mcp_connections', identity)
    if not record: raise ValueError('Connection not found.')
    if not enabled: disconnect(store, identity)
    return public(store.put('mcp_connections', {**record, 'enabled': enabled is True}))


def selected(bot, record):
    return record.get('enabled') and record['id'] in (bot.get('mcp_connection_ids') or [])


class Runtime:
    def __init__(self, store, bot, cancel):
        self.store, self.bot, self.cancel = store, bot, cancel
        self.routes, self.clients = {}, {}

    def tools(self):
        definitions = []
        for record in sorted(self.store.all('mcp_connections'), key=lambda r: r['id']):
            if not selected(self.bot, record): continue
            operations = [('tool', t['name'], t.get('description') or t['name'], t['inputSchema']) for t in record.get('tools', [])]
            if record.get('resources') or record.get('templates'):
                operations.append(('resource', 'read_resource', 'Read a resource from this connection. Available resources and templates: ' + json.dumps(record.get('resources', []) + record.get('templates', [])),
                    {'type':'object', 'properties':{'uri':{'type':'string'}}, 'required':['uri']}))
            for prompt in record.get('prompts', []):
                arguments = prompt.get('arguments', [])
                operations.append(('prompt', prompt['name'], 'Load instructions: ' + prompt.get('description', prompt['name']),
                    {'type':'object', 'properties':{a['name']:{'type':'string','description':a.get('description','')} for a in arguments},
                     'required':[a['name'] for a in arguments if a.get('required')]}))
            for kind, remote, description, schema in operations:
                suffix = hashlib.sha256((record['id'] + ':' + kind + ':' + remote).encode()).hexdigest()[:12]
                name = 'mcp_' + re.sub('[^a-zA-Z0-9_]', '_', remote)[:40] + '_' + suffix
                self.routes[name] = (record['id'], kind, remote)
                definitions.append({'type':'function','function':{'name':name,'description':record['name'] + ': ' + description,'parameters':schema}})
        return definitions

    def call(self, name, args):
        if self.cancel.is_set(): raise ValueError('Tool cancelled.')
        identity, kind, remote = self.routes[name]
        record = self.store.get('mcp_connections', identity)
        bot = self.store.get('bots', self.bot['id']) or self.bot
        if not record or not selected(bot, record): raise ValueError('This connection is no longer assigned to the bot.')
        if identity not in self.clients:
            key = (str(self.store.directory), identity)
            with _pool_lock:
                entry = _pool.get(key)
                if not entry:
                    entry = {'client': Connection(credentials(record)), 'users':0}
                    _pool[key] = entry
                entry['users'] += 1
                self.clients[identity] = entry
        client = self.clients[identity]['client']
        params = {'uri':args['uri']} if kind == 'resource' else {'name':remote,'arguments':args}
        result = client.request(kind, params, self.cancel)
        return redact(json.dumps(result, ensure_ascii=False), client.config)

    def close(self):
        for identity, entry in self.clients.items():
            key = (str(self.store.directory), identity)
            close = False
            with _pool_lock:
                entry['users'] -= 1
                if entry['users'] == 0:
                    if _pool.get(key) is entry: _pool.pop(key)
                    close = True
            if close: entry['client'].close()
        self.clients.clear()


def shutdown():
    with _pool_lock:
        entries = list(_pool.values()); _pool.clear()
    for entry in entries: entry['client'].close()


VOICE_SPEAK_WORDS = {'speak', 'say', 'tts', 'synthesize', 'synthesise', 'aloud', 'speech'}
VOICE_LISTEN_WORDS = {'transcribe', 'transcription', 'stt', 'dictate', 'dictation', 'whisper'}
VOICE_SKIP_WORDS = {'list', 'get', 'search', 'find', 'delete', 'remove', 'clone', 'create', 'update', 'edit',
                    'send', 'upload', 'design', 'save', 'share', 'history', 'voices', 'settings', 'status', 'usage'}
AUDIO_LIMIT = 25 * 1024 * 1024
AUDIO_MIME = re.compile(r'^audio/[\w.+-]+$')


def _words(name):
    spaced = re.sub(r'([a-z0-9])([A-Z])', r'\1 \2', str(name or ''))
    return [w for w in re.split(r'[^a-zA-Z0-9]+', spaced.lower()) if w]


def _voice_kind(tool):
    """'speak', 'listen' or None, from the tool's name as whole words."""
    words = _words(tool.get('name'))
    if not words or VOICE_SKIP_WORDS & set(words): return None
    joined = ' '.join(words)
    if 'speech to text' in joined or VOICE_LISTEN_WORDS & set(words): return 'listen'
    if 'text to speech' in joined or VOICE_SPEAK_WORDS & set(words) or 'read aloud' in joined: return 'speak'
    return None


def _audio_field(schema):
    """For a remote voice server: the field that takes the recording as base64 text, if it has one."""
    properties = (schema or {}).get('properties') or {}
    for name, spec in properties.items():
        words = set(_words(name))
        if (spec or {}).get('type', 'string') == 'string' and ('base64' in words or (spec or {}).get('contentEncoding') == 'base64'
                                                              or name in ('audio_data', 'audioData', 'data')):
            return name
    return None


def _argument(schema, preferred):
    """Pick the input field a voice tool expects for the text or the audio file."""
    properties = (schema or {}).get('properties') or {}
    for name in preferred:
        if name in properties: return name
    required = [n for n in (schema or {}).get('required') or [] if (properties.get(n) or {}).get('type', 'string') == 'string']
    if required: return required[0]
    strings = [n for n, p in properties.items() if (p or {}).get('type', 'string') == 'string']
    return strings[0] if strings else preferred[0]


def voice_tools(store, bot):
    """The voice tools on this bot's assigned connections, matched by name as whole words.

    Dictation sends a file path, so it is offered for a program on this Mac. A remote server is
    offered dictation only when its tool takes the recording as base64 text."""
    found = {'speak': None, 'listen': None}
    for record in sorted(store.all('mcp_connections'), key=lambda r: r['id']):
        if not selected(bot, record): continue
        for tool in record.get('tools', []):
            kind = _voice_kind(tool)
            if kind == 'listen' and record.get('transport') != 'stdio' and not _audio_field(tool.get('inputSchema')): continue
            if kind and not found[kind]: found[kind] = (record, tool)
    return found


def _borrow(store, record):
    """Use the shared connection a run would use, so a plugin's server is never started twice."""
    key = (str(store.directory), record['id'])
    with _pool_lock:
        entry = _pool.get(key)
        if not entry:
            entry = {'client': Connection(credentials(record)), 'users': 0}
            _pool[key] = entry
        entry['users'] += 1
    return key, entry


def _give_back(key, entry):
    close = False
    with _pool_lock:
        entry['users'] -= 1
        if entry['users'] == 0:
            if _pool.get(key) is entry: _pool.pop(key)
            close = True
    if close: entry['client'].close()


def _audio_part(part):
    """Audio returned as an audio block or as an embedded resource."""
    if part.get('type') == 'audio': mime, data = part.get('mimeType') or 'audio/mpeg', part.get('data')
    elif part.get('type') == 'resource': resource = part.get('resource') or {}; mime, data = resource.get('mimeType') or '', resource.get('blob')
    else: return None
    if not data or not AUDIO_MIME.match(str(mime)): return None
    if len(data) * 3 // 4 > AUDIO_LIMIT: raise ValueError('The voice tool returned more than 25 MB of audio.')
    return {'mime': mime, 'data': data}


def voice(store, bot_id, action, data):
    """Call the owner's voice MCP tool directly for read-aloud or dictation. FloydBot adds no voice of its own."""
    bot = store.get('bots', bot_id) if bot_id else None
    if not bot: raise ValueError('Bot not found.')
    found = voice_tools(store, bot)
    if action == 'status':
        return {key: ({'connection': value[0]['name'], 'tool': value[1]['name']} if value else None) for key, value in found.items()}
    if action not in ('speak', 'listen') or not found[action]:
        raise ValueError('Connect a voice MCP server to this bot to use ' + ('read aloud.' if action == 'speak' else 'dictation.'))
    record, tool = found[action]
    if action == 'speak':
        text = str(data.get('text') or '').strip()[:20000]
        if not text: raise ValueError('There is no text to read.')
        arguments = {_argument(tool.get('inputSchema'), ['text', 'input', 'content', 'message', 'prompt']): text}
    else:
        # Only a recording FloydBot saved itself, in its own attachments folder, is sent.
        root = (store.directory / 'attachments').resolve()
        try: recording = Path(str(data.get('path') or '')).resolve(strict=True)
        except (OSError, RuntimeError): recording = None
        if not recording or not recording.is_relative_to(root) or not recording.is_file():
            raise ValueError('The recording was not saved. Try again.')
        if recording.stat().st_size > AUDIO_LIMIT: raise ValueError('That recording is longer than dictation supports.')
        if record.get('transport') == 'stdio':
            arguments = {_argument(tool.get('inputSchema'), ['path', 'file_path', 'audio_path', 'file', 'audio', 'input']): str(recording)}
        else:
            arguments = {_audio_field(tool.get('inputSchema')): base64.b64encode(recording.read_bytes()).decode()}
    key, entry = _borrow(store, record)
    try: result = entry['client'].request('tool', {'name': tool['name'], 'arguments': arguments})
    finally:
        _give_back(key, entry)
        if action == 'listen' and data.get('discard') and recording.name.endswith(('dictation.webm', 'dictation.m4a')):
            recording.unlink(missing_ok=True)
    config = entry['client'].config
    texts, audio = [], None
    for part in (result or {}).get('content') or []:
        if part.get('type') == 'text' and part.get('text'): texts.append(part['text'])
        if not audio: audio = _audio_part(part)
    if result and result.get('isError'): raise ValueError(redact(' '.join(texts) or 'The voice tool reported an error.', config))
    return {'tool': tool['name'], 'connection': record['name'], 'text': redact('\n'.join(texts), config), 'audio': audio}
