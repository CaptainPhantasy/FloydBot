"""Zapier MCP over Streamable HTTP; credentials stay in the owner's Keychain."""
import hashlib
import json
import re
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from . import providers, redact as secret_redact
from .store import uid

ENDPOINT = 'https://mcp.zapier.com/api/v1/connect'
VERSION = '2025-03-26'


def secret_id(identity):
    return 'zapier-' + identity


def credentials(record):
    value = json.loads(providers.secret_get({'id': secret_id(record['id']), 'has_key': True}))
    secret_redact.register(value.get('token')); secret_redact.register(value.get('url'))
    return value


def redact(text, auth):
    for value in (auth.get('token'), auth.get('url')):
        if value: text = text.replace(value, '[redacted]')
    return re.sub(r'(?i)(token=|Bearer\s+)[^\s"&<>]+', r'\1[redacted]', text)


def _address(url):
    parsed = urllib.parse.urlsplit(str(url or '').strip())
    default = 443 if parsed.scheme.lower() == 'https' else 80
    return (parsed.scheme.lower(), (parsed.hostname or '').lower(),
            parsed.port if parsed.port is not None else default)


def normalize(url, token):
    parsed = urllib.parse.urlsplit(url.strip() or ENDPOINT)
    if parsed.scheme not in ('http', 'https') or not parsed.hostname or parsed.username or parsed.fragment:
        raise ValueError('Enter a complete server URL without a username or fragment.')
    query = urllib.parse.parse_qsl(parsed.query, keep_blank_values=True)
    embedded = next((v for k, v in query if k == 'token'), '')
    if embedded:
        token = token or embedded
        parsed = parsed._replace(query=urllib.parse.urlencode([(k, v) for k, v in query if k != 'token']))
    return {'url': urllib.parse.urlunsplit(parsed), 'token': token.strip().removeprefix('Bearer ').strip()}


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args):
        raise ValueError('Zapier redirected the connection. Update its server URL in Connected apps.')


class Client:
    """One lazy session per run. Never retry an action with an unknown outcome."""
    def __init__(self, auth, cancel=None, timeout=60):
        self.auth, self.cancel, self.timeout = auth, cancel or threading.Event(), timeout
        self.session, self.version, self.counter = '', VERSION, 0
        self.started = False

    def rpc(self, method, params=None, notification=False):
        if self.cancel.is_set(): raise ValueError('Zapier call cancelled before dispatch.')
        self.counter += 1
        message = {'jsonrpc': '2.0', 'method': method, 'params': params or {}}
        if not notification: message['id'] = self.counter
        headers = {'Content-Type': 'application/json', 'Accept': 'application/json, text/event-stream'}
        if self.auth.get('token'): headers['Authorization'] = 'Bearer ' + self.auth['token']
        if self.started: headers['MCP-Protocol-Version'] = self.version
        if self.session: headers['Mcp-Session-Id'] = self.session
        request = urllib.request.Request(self.auth['url'], json.dumps(message).encode(), headers)
        try:
            with urllib.request.build_opener(NoRedirect).open(request, timeout=self.timeout) as response:
                self.session = response.headers.get('Mcp-Session-Id', self.session)
                if notification:
                    response.read()
                    return {}
                if 'text/event-stream' in response.headers.get('Content-Type', ''):
                    data, result = [], None
                    for raw in response:
                        line = raw.decode().rstrip('\r\n')
                        if line.startswith('data:'): data.append(line[5:].lstrip())
                        elif not line and data:
                            candidate = json.loads('\n'.join(data)); data = []
                            if candidate.get('id') == message['id']:
                                result = candidate
                                break
                    if result is None: raise ValueError('Zapier closed the response without a result.')
                else: result = json.load(response)
            if result.get('id') != message['id']: raise ValueError('Zapier returned an unmatched response.')
            if 'error' in result:
                raise ValueError('Zapier: ' + str(result['error'].get('message', 'Request failed')))
            return result.get('result', {})
        except urllib.error.HTTPError as error:
            with error: detail = redact(error.read(1200).decode(errors='replace'), self.auth)
            hint = ' Update your connection token in Connected apps.' if error.code in (401, 403) else ''
            raise ValueError(f'Zapier returned HTTP {error.code}.{hint} {detail}') from None
        except Exception as error:
            raise ValueError(redact(str(error), self.auth)) from None

    def start(self):
        if self.started: return
        result = self.rpc('initialize', {'protocolVersion': VERSION, 'capabilities': {},
                          'clientInfo': {'name': 'FLOYDBOT', 'version': '1.0.0'}})
        self.version = result.get('protocolVersion', VERSION)
        self.started = True
        self.rpc('notifications/initialized', notification=True)

    def tools(self):
        self.start()
        found, cursor, seen = {}, None, set()
        while True:
            result = self.rpc('tools/list', {'cursor': cursor} if cursor else {})
            for tool in result.get('tools', []):
                if not isinstance(tool.get('name'), str) or not isinstance(tool.get('inputSchema'), dict):
                    raise ValueError('Zapier returned an invalid tool definition.')
                found[tool['name']] = tool
            cursor = result.get('nextCursor')
            if not cursor: return [found[name] for name in sorted(found)]
            if cursor in seen: raise ValueError('Zapier repeated its tools page cursor.')
            seen.add(cursor)

    def call(self, name, args):
        self.start()
        return self.rpc('tools/call', {'name': name, 'arguments': args})

    def close(self):
        if not self.session: return
        headers = {'Mcp-Session-Id': self.session, 'MCP-Protocol-Version': self.version}
        if self.auth.get('token'): headers['Authorization'] = 'Bearer ' + self.auth['token']
        request = urllib.request.Request(self.auth['url'], headers=headers, method='DELETE')
        try:
            with urllib.request.build_opener(NoRedirect).open(request, timeout=5): pass
        except Exception: pass  # Stateless servers may decline session termination.
        self.session = ''


def public(record):
    return {k: v for k, v in record.items() if k != 'tools'} | {
        'tool_count': len(record.get('tools', [])),
        'actions': [{'name': t['name'], 'title': t.get('title') or t['name'].replace('_', ' '),
                     'description': t.get('description', '')} for t in record.get('tools', [])]}


def save(store, data):
    identity = data.get('id') or uid()
    old = store.get('zapier', identity) or {}
    name = str(data.get('name') or old.get('name') or 'Zapier').strip()
    auth = credentials(old) if old.get('has_key') else {'url': ENDPOINT, 'token': ''}
    if data.get('server_url') or data.get('token'):
        embedded = dict(urllib.parse.parse_qsl(urllib.parse.urlsplit(data.get('server_url', '')).query)).get('token')
        proposed = data.get('server_url') or auth['url']
        if (old.get('has_key') and auth.get('token') and not (data.get('token') or embedded)
                and _address(proposed) != _address(auth['url'])):
            raise ValueError('The server address changed. Enter its connection token again so it is saved for the new address.')
        auth = normalize(proposed, data.get('token') or embedded or auth['token'])
    client = Client(auth)
    try: catalog = client.tools()
    finally: client.close()
    # Keep a working connection intact when a proposed replacement fails.
    providers.secret_save(secret_id(identity), json.dumps(auth))
    record = {'id': identity, 'name': name, 'has_key': True, 'enabled': data.get('enabled', old.get('enabled', True)) is True,
              'host': urllib.parse.urlsplit(auth['url']).hostname, 'tools': catalog,
              'checked_at': time.time(), 'error': ''}
    store.put('zapier', record)
    return public(record)


def delete(store, identity, confirm=False):
    """Report, then remove, a Zapier connection, its token and bot assignments."""
    record = store.get('zapier', identity)
    if not record: raise ValueError('Zapier connection not found.')
    bots = [bot for bot in store.all('bots') if identity in (bot.get('zapier_connection_ids') or [])]
    plan = {'confirm': bool(confirm), 'connection': public(record),
            'bots': [{'id': bot['id'], 'name': bot.get('name', '')} for bot in bots]}
    if not confirm: return plan
    providers.secret_delete(secret_id(identity))
    store.delete_document('zapier', identity)
    for bot in bots:
        store.put('bots', {**bot, 'zapier_connection_ids': [x for x in bot['zapier_connection_ids'] if x != identity]})
    store.audit('zapier-delete', identity, detail={'name': record.get('name', '')})
    return {**plan, 'deleted': identity}


def check(store, identity):
    record = store.get('zapier', identity)
    if not record: raise ValueError('Zapier connection not found.')
    try: return save(store, {'id': identity})
    except Exception as error:
        store.put('zapier', {**record, 'error': str(error)})
        raise


def toggle(store, identity, enabled):
    record = store.get('zapier', identity)
    if not record: raise ValueError('Zapier connection not found.')
    return public(store.put('zapier', {**record, 'enabled': enabled is True}))


def selected(bot, record):
    choices = bot.get('zapier_connection_ids')
    return record.get('enabled') and (choices is None or record['id'] in choices)


class Runtime:
    def __init__(self, store, bot, cancel):
        self.store, self.bot, self.cancel = store, bot, cancel
        self.routes, self.clients = {}, {}

    def tools(self):
        tools = []
        for record in sorted(self.store.all('zapier'), key=lambda r: r['id']):
            if not selected(self.bot, record): continue
            for remote in sorted(record.get('tools', []), key=lambda t: t['name']):
                suffix = hashlib.sha256((record['id'] + ':' + remote['name']).encode()).hexdigest()[:12]
                name = 'zapier_' + re.sub('[^a-zA-Z0-9_]', '_', remote['name'])[:40] + '_' + suffix
                self.routes[name] = (record['id'], remote['name'])
                tools.append({'type': 'function', 'function': {'name': name,
                    'description': record['name'] + ': ' + remote.get('description', remote['name']),
                    'parameters': remote['inputSchema']}})
        return tools

    def call(self, name, args):
        if name not in self.routes: raise ValueError('This Zapier tool is not in this bot’s connected apps.')
        identity, remote = self.routes[name]
        record = self.store.get('zapier', identity)
        bot = self.store.get('bots', self.bot['id']) or self.bot
        if not record or not selected(bot, record): raise ValueError('This Zapier connection was disconnected from this bot.')
        if identity not in self.clients: self.clients[identity] = Client(credentials(record), self.cancel)
        client = self.clients[identity]
        result = client.call(remote, args)
        text = redact(json.dumps(result, ensure_ascii=False), client.auth)
        if result.get('isError'): return 'Zapier tool error: ' + text
        return text

    def close(self):
        for client in self.clients.values(): client.close()
