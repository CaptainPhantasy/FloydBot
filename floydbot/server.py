import argparse
import base64
import json
import mimetypes
import os
import shutil
import subprocess
import threading
import time
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from .store import Store, uid
from .agent import Engine, execute
from . import providers, coding, safari, logins, bots, context, autonomy, spending, cache, zapier, local_models, mcp_connections, skills, mcp_oauth, plugins

WEB = Path(__file__).resolve().parent.parent / 'web'


def _origin(value, *, referer=False):
    """Normalize a browser's source without accepting opaque or partial origins."""
    try:
        if not value or any(c.isspace() for c in value): return None
        url = urllib.parse.urlsplit(value)
        if url.scheme not in ('http', 'https') or not url.hostname: return None
        if url.username is not None or url.password is not None: return None
        if not referer and (url.path or url.query or url.fragment): return None
        port = url.port if url.port is not None else (443 if url.scheme == 'https' else 80)
        if not 0 < port < 65536: return None
        return url.scheme, url.hostname.lower(), port
    except ValueError:
        return None


def browser_origins(port):
    """Use this instance's local URLs and its actual Tailscale Serve route."""
    origins = {_origin(f'http://{host}:{port}') for host in ('localhost', '127.0.0.1', '[::1]')}
    command = shutil.which('tailscale')
    if not command: return origins
    try:
        config = json.loads(subprocess.check_output(
            [command, 'serve', 'status', '--json'], timeout=3, stderr=subprocess.DEVNULL))
        for authority, site in config.get('Web', {}).items():
            # Only routes to this instance count, not other apps on the same Mac.
            proxy = urllib.parse.urlsplit(site.get('Handlers', {}).get('/', {}).get('Proxy', ''))
            if proxy.scheme != 'http' or proxy.hostname not in ('127.0.0.1', 'localhost', '::1'): continue
            if proxy.port != port or proxy.path not in ('', '/'): continue
            target = _origin('https://' + authority)
            if target and config.get('TCP', {}).get(str(target[2]), {}).get('HTTPS'):
                origins.add(target)
    except (OSError, ValueError, TypeError, AttributeError, subprocess.SubprocessError):
        pass
    return origins


def browser_request_allowed(headers, origins):
    """Check browser commands; headerless JSON API clients remain supported.

    Origins come from server configuration, never Host or forwarded headers.
    A cross-site browser cannot send headerless application/json without a
    successful preflight, which this server does not grant.
    """
    if headers.get('Sec-Fetch-Site', '').lower() in ('cross-site', 'same-site'): return False
    for name in ('Origin', 'Referer'):
        values = headers.get_all(name, [])
        if len(values) > 1: return False
        if values:
            return _origin(values[0], referer=name == 'Referer') in origins
    if headers.get('Sec-Fetch-Site') is not None: return False
    return headers.get('Content-Type', '').split(';', 1)[0].strip().lower() == 'application/json'


def make_server(port, directory):
    store = Store(directory)
    engine = Engine(store)

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args): pass

        def response_headers(self, code, typ='application/json', cookie=False, length=None):
            self.send_response(code)
            self.send_header('Content-Type', typ)
            self.send_header('Cache-Control', 'no-store')
            if length is not None: self.send_header('Content-Length', str(length))
            self.send_header('X-Content-Type-Options', 'nosniff')
            self.send_header('Content-Security-Policy', "default-src 'self'; script-src 'self'; style-src 'self'; style-src-attr 'unsafe-inline'; connect-src 'self'; img-src 'self' data:; frame-ancestors 'none'")
            self.end_headers()

        def send_json(self, data, code=200):
            body = json.dumps(data).encode()
            self.response_headers(code, length=len(body))
            self.wfile.write(body)

        def do_GET(self):
            self.headers_in = self.headers
            # BaseHTTPRequestHandler stores request headers on the instance; use a distinct response helper.
            try: self.get()
            except (BrokenPipeError, ConnectionResetError): pass
            except Exception as e: self.send_json({'error': str(e)}, 400)

        def get(self):
            parsed = urllib.parse.urlsplit(self.path)
            path = parsed.path
            query = urllib.parse.parse_qs(parsed.query)
            if path == '/api/mcp-oauth-status':
                return self.send_json(mcp_oauth.status(query.get('id', [''])[0]))
            if path == '/api/mcp-oauth-callback':
                mcp_oauth.complete(query)
                body = b'<html><head><meta name="viewport" content="width=device-width"></head><body><h1>Sign-in returned to FloydBot.</h1><p>Return to your FloydBot tab to finish connecting. You can close this tab.</p></body></html>'
                self.response_headers(200, 'text/html', length=len(body))
                self.wfile.write(body)
                return
            if path.startswith('/backgrounds/'):
                name = path.removeprefix('/backgrounds/')
                record = next((b for b in store.all('backgrounds') if b['filename'] == name), None)
                if not record: return self.send_json({'error': 'Background not found'}, 404)
                image = store.directory / 'backgrounds' / record['filename']
                self.response_headers(200, record['mime'])
                self.wfile.write(image.read_bytes())
                return
            if not path.startswith('/api/'):
                name = 'index.html' if path == '/' else path.lstrip('/')
                p = (WEB / name).resolve()
                if not p.is_relative_to(WEB) or not p.is_file(): return self.send_json({'error': 'Not found'}, 404)
                body = p.read_bytes()
                self.response_headers(200, mimetypes.guess_type(str(p))[0] or 'text/plain', cookie=True, length=len(body))
                self.wfile.write(body)
                return
            if path == '/api/state':
                return self.send_json({'skills': store.all('skills'), 'mcp_connections': [mcp_connections.public(r) for r in store.all('mcp_connections')], 'settings': store.get('settings', 'main'), 'providers': [{**p, 'models': providers.saved_models(p)} for p in store.all('providers')],
                                      'bots': [bots.public(store, b) for b in store.all('bots')], 'zapier': [zapier.public(r) for r in store.all('zapier')], 'browser_logins': store.all('browser_logins'), 'chats': [{k: v for k, v in c.items() if k != 'prompt_snapshot'} for c in store.all('chats')], 'schedules': store.all('schedules'),
                                      'runs': [{k: v for k, v in r.items() if k not in ('system_prompt', 'working_context', 'task_prompt', 'prompt_files')} for r in store.all('runs')[:100]], 'heartbeats': store.all('heartbeats'), 'reports': store.all('reports'), 'backgrounds': store.all('backgrounds'), 'coding_platforms': coding.inventory(), 'model_imports': store.all('model_imports')})
            if path == '/api/bot-context':
                bot = store.get('bots', query.get('id', [''])[0])
                if not bot: raise ValueError('Bot not found.')
                return self.send_json(context.describe(store, bot))
            if path == '/api/spending':
                return self.send_json(spending.summary(store))
            if path == '/api/health':
                return self.send_json({'app': 'FLOYDBOT', 'version': '1.0.0', 'status': 'running', 'pid': os.getpid(), 'scheduler_last_tick': engine.scheduler_last_tick, 'active_runs': len(engine.active), 'autonomous_bots': sum(bool(j.get('enabled')) for j in store.all('heartbeats'))})
            if path == '/api/browser-status':
                return self.send_json(safari.status())
            if path == '/api/local-models':
                return self.send_json(local_models.find(query.get('path', [''])[0]))
            if path == '/api/skill-catalog':
                return self.send_json(skills.catalog(query.get('repo', ['anthropics/skills'])[0], query.get('folder', ['skills'])[0]))
            if path == '/api/plugin-catalog':
                return self.send_json(mcp_connections.catalog(query.get('search', [''])[0], query.get('cursor', [''])[0]))
            if path == '/api/model-import':
                return self.send_json(store.get('model_imports', query.get('id', [''])[0]))
            if path == '/api/files':
                p = Path(query.get('path', [store.get('settings', 'main')['workspace']])[0]).expanduser().resolve()
                entries = []
                for child in sorted(p.iterdir(), key=lambda x: (not x.is_dir(), x.name.lower())):
                    try:
                        stat = child.stat()
                        entries.append({'name': child.name, 'path': str(child), 'directory': child.is_dir(), 'executable': child.is_file() and os.access(child, os.X_OK), 'bytes': stat.st_size})
                    except OSError:
                        entries.append({'name': child.name, 'path': str(child), 'directory': False, 'bytes': None})
                return self.send_json({'path': str(p), 'parent': str(p.parent), 'home': str(Path.home()), 'entries': entries,
                                       'drives': [{'name': x.name, 'path': str(x)} for x in Path('/Volumes').iterdir() if x.is_dir()]})
            if path == '/api/file':
                p = Path(query['path'][0]).expanduser().resolve()
                return self.send_json({'path': str(p), 'content': p.read_text(), 'bytes': p.stat().st_size})
            if path == '/api/file-download':
                p = Path(query['path'][0]).expanduser().resolve()
                self.send_response(200)
                self.send_header('Content-Type', 'application/octet-stream')
                self.send_header('Content-Disposition', "attachment; filename*=UTF-8''" + urllib.parse.quote(p.name))
                self.send_header('Content-Length', str(p.stat().st_size))
                self.end_headers()
                with p.open('rb') as f:
                    while block := f.read(1024 * 1024): self.wfile.write(block)
                return
            if path.startswith('/api/chats/'):
                identity = path.split('/')[3]
                chat = store.get('chats', identity)
                if not chat: return self.send_json({'error': 'Chat not found'}, 404)
                return self.send_json({'chat': chat, 'messages': store.messages(identity), 'runs': [r for r in store.all('runs') if r['chat_id'] == identity]})
            if path.startswith('/api/events/'):
                run_id = path.split('/')[-1]
                after = int(urllib.parse.parse_qs(parsed.query).get('after', ['0'])[0])
                return self.send_json({'events': store.events(run_id, after), 'run': store.get('runs', run_id)})
            return self.send_json({'error': 'Not found'}, 404)

        def do_POST(self):
            self.headers_in = self.headers
            try:
                if not browser_request_allowed(self.headers, self.server.browser_origins):
                    self.close_connection = True
                    return self.send_json({'error': 'Open FloydBot and try this action from its own page.'}, 403)
                data = json.loads(self.rfile.read(int(self.headers_in.get('Content-Length', 0))) or b'{}')
                self.post(data)
            except (BrokenPipeError, ConnectionResetError): pass
            except Exception as e: self.send_json({'error': str(e)}, 400)

        def post(self, d):
            path = urllib.parse.urlsplit(self.path).path
            if path == '/api/plugin-prepare':
                return self.send_json(plugins.prepare_bundle(store, d['package']))
            if path == '/api/plugin-connect':
                return self.send_json(plugins.connect(store, d))
            if path == '/api/mcp-oauth-start':
                origin = self.headers.get('Origin') or 'http://' + self.headers.get('Host', '127.0.0.1:' + str(port))
                return self.send_json(mcp_oauth.begin(store, d, origin))
            if path == '/api/mcp-oauth-cancel':
                mcp_oauth.cancel(d['id'])
                return self.send_json({'cancelled': True})
            if path == '/api/skill-install':
                return self.send_json(skills.install(store, d))
            if path == '/api/skill-toggle':
                return self.send_json(skills.toggle(store, d['id'], d.get('enabled')))
            if path == '/api/mcp-connection':
                return self.send_json(mcp_connections.save(store, d))
            if path == '/api/mcp-check':
                return self.send_json(mcp_connections.check(store, d['id']))
            if path == '/api/mcp-toggle':
                return self.send_json(mcp_connections.toggle(store, d['id'], d.get('enabled')))
            if path == '/api/zapier':
                return self.send_json(zapier.save(store, d))
            if path == '/api/zapier-check':
                return self.send_json(zapier.check(store, d['id']))
            if path == '/api/zapier-toggle':
                return self.send_json(zapier.toggle(store, d['id'], d.get('enabled')))
            if path == '/api/backgrounds':
                data = base64.b64decode(d['base64'], validate=True)
                if data.startswith(b'\x89PNG\r\n\x1a\n'): ext, mime = 'png', 'image/png'
                elif data.startswith(b'\xff\xd8\xff'): ext, mime = 'jpg', 'image/jpeg'
                elif data[:4] == b'RIFF' and data[8:12] == b'WEBP': ext, mime = 'webp', 'image/webp'
                else: raise ValueError('Choose a PNG, JPEG, or WebP background image.')
                identity = uid()
                folder = store.directory / 'backgrounds'
                folder.mkdir(exist_ok=True, mode=0o700)
                filename = identity + '.' + ext
                (folder / filename).write_bytes(data)
                os.chmod(folder / filename, 0o600)
                return self.send_json(store.put('backgrounds', {'id': identity, 'name': str(d.get('name') or 'My background'), 'filename': filename, 'mime': mime, 'url': '/backgrounds/' + filename}))
            if path == '/api/file-save':
                return self.send_json(json.loads(execute('write_file', {'path': d['path'], 'content': d['content']}, store.get('settings', 'main')['workspace'], threading.Event())))
            if path == '/api/file-upload':
                p = Path(d['path']).expanduser().resolve()
                p.parent.mkdir(parents=True, exist_ok=True)
                backup = None
                if p.exists():
                    backup = str(p) + '.floydbot-backup-' + str(time.time_ns())
                    Path(backup).write_bytes(p.read_bytes())
                p.write_bytes(base64.b64decode(d['base64'], validate=True))
                return self.send_json({'written': str(p), 'bytes': p.stat().st_size, 'backup': backup})
            if path == '/api/folder':
                p = Path(d['path']).expanduser().resolve()
                p.mkdir(parents=True, exist_ok=True)
                return self.send_json({'path': str(p)})
            if path == '/api/settings':
                settings = store.get('settings', 'main')
                if 'provider_id' in d and d['provider_id'] != settings.get('provider_id'):
                    settings['model'] = ''
                if 'budget' in d: d['budget'] = spending.validate_budget(d['budget'])
                for k in ('provider_id', 'workspace', 'theme', 'coding', 'appearance', 'budget'):
                    if k in d: settings[k] = d[k]
                if d.get('coding', {}).get('id') not in (None, '', 'builtin'):
                    coding.argv_for(d['coding'], 'configuration check')
                return self.send_json(store.put('settings', settings))
            if path == '/api/browser-logins':
                return self.send_json(logins.save(store, d))
            if path == '/api/providers':
                identity = d.get('id') or uid()
                old = store.get('providers', identity) or {}
                profile = {**old, **{k: d[k] for k in ('name', 'kind', 'base_url', 'model', 'models', 'key_env', 'max_tokens', 'timeout', 'model_options', 'include_cloud') if k in d}}
                profile.update(id=identity, has_key=old.get('has_key', False))
                if profile.get('kind') not in providers.KINDS: raise ValueError('Choose OpenAI-compatible, Anthropic, or Ollama.')
                profile['models'] = providers.saved_models(profile)
                if 'model_options' in profile: profile['model_options'] = cache.validate_model_options(profile['model_options'])
                if d.get('api_key'):
                    providers.secret_save(identity, d['api_key'])
                    profile['has_key'] = True
                store.put('providers', profile)
                changed = not old or d.get('api_key') or any(profile.get(k) != old.get(k) for k in ('kind', 'base_url', 'key_env', 'include_cloud'))
                return self.send_json(providers.sync(store, identity, force=True) if changed else profile)
            if path == '/api/provider-sync':
                ids = [d['id']] if d.get('id') else [p['id'] for p in store.all('providers')]
                return self.send_json({'providers': [providers.sync(store, i, d.get('force', False)) for i in ids]})
            if path == '/api/model-import':
                return self.send_json(local_models.start(store, d))
            if path == '/api/model-import-stop':
                return self.send_json(local_models.stop(d['id']))
            if path == '/api/default-model':
                p = store.get('providers', d.get('provider_id'))
                model = d.get('model', '').strip()
                if not p or not model: raise ValueError('Choose a provider and model for your default.')
                settings = store.get('settings', 'main')
                settings.update(provider_id=p['id'], model=model)
                return self.send_json(store.put('settings', settings))
            if path == '/api/models':
                p = store.get('providers', d.get('id')) if d.get('id') else d
                if not p: raise ValueError('Save your provider first.')
                return self.send_json({'models': providers.models(p)})
            if path == '/api/bots':
                return self.send_json(bots.save(store, d))
            if path == '/api/bot-context':
                bot = store.get('bots', d['id'])
                if not bot: raise ValueError('Bot not found.')
                context.save_layers(store, bot, d.get('layers', {}))
                if 'shared_layers' in d: context.save_shared(store, d['shared_layers'])
                if 'skill_paths' in d: bots.save(store, {'id': bot['id'], 'skill_paths': d['skill_paths']})
                return self.send_json(context.describe(store, bot))
            if path == '/api/autonomy':
                return self.send_json(autonomy.configure(engine, d))
            if path == '/api/heartbeat-run':
                return self.send_json(autonomy.launch(engine, d['bot_id'], manual=True) or {'waiting': True})
            if path == '/api/chats':
                chat = {'id': uid(), 'title': d.get('title') or 'New chat', 'bot_id': d.get('bot_id', 'floyd'),
                        'workspace': d.get('workspace', ''), 'provider_id': d.get('provider_id', ''), 'model': d.get('model', ''),
                        'archived': False, 'created': time.time(), 'updated': time.time()}
                return self.send_json(store.put('chats', chat))
            if path == '/api/chat-update':
                chat = store.get('chats', d['id'])
                if not chat: raise ValueError('Chat not found.')
                for k in ('title', 'archived', 'provider_id', 'model', 'workspace', 'bot_id'):
                    if k in d: chat[k] = d[k]
                return self.send_json(store.put('chats', chat))
            if path == '/api/run': return self.send_json(engine.start(d['chat_id'], d['prompt'], d.get('mode', 'chat'), d.get('attachments')))
            if path == '/api/stop':
                engine.stop(d['id'])
                return self.send_json({'stopping': d['id']})
            if path == '/api/schedules':
                job = {k: d.get(k, '') for k in ('name', 'prompt', 'bot_id', 'workspace', 'provider_id', 'mode')}
                job.update(id=d.get('id') or uid(), enabled=bool(d.get('enabled', True)), next_run=float(d['next_run']), interval_minutes=float(d.get('interval_minutes', 0)))
                if not job['prompt'].strip(): raise ValueError('Enter the scheduled task.')
                return self.send_json(store.put('schedules', job))
            return self.send_json({'error': 'Not found'}, 404)

    class WorkspaceServer(ThreadingHTTPServer):
        request_queue_size = 128
    server = WorkspaceServer(('127.0.0.1', port), Handler)
    server.daemon_threads = True
    server.store, server.engine = store, engine
    server.browser_origins = browser_origins(server.server_port)
    return server


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--port', type=int, default=8795)
    parser.add_argument('--data-dir', default=os.environ.get('FLOYDBOT_DATA', str(Path.home() / '.floydbot')))
    args = parser.parse_args()
    server = make_server(args.port, args.data_dir)
    threading.Thread(target=server.engine.scheduler, daemon=True).start()
    print(f'FLOYDBOT http://127.0.0.1:{server.server_port}', flush=True)
    try: server.serve_forever()
    except KeyboardInterrupt: pass
    finally:
        local_models.shutdown()
        mcp_connections.shutdown()
        server.engine.shutdown.set()
        for cancel in list(server.engine.active.values()): cancel.set()
        server.server_close()


if __name__ == '__main__': main()
