import argparse
import base64
import json
import mimetypes
import os
import threading
import time
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from .store import Store, uid
from .agent import Engine, execute
from . import providers, coding, safari, logins

WEB = Path(__file__).resolve().parent.parent / 'web'


def make_server(port, directory):
    store = Store(directory)
    engine = Engine(store)

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args): pass

        def response_headers(self, code, typ='application/json', cookie=False):
            self.send_response(code)
            self.send_header('Content-Type', typ)
            self.send_header('Cache-Control', 'no-store')
            self.send_header('X-Content-Type-Options', 'nosniff')
            self.send_header('Content-Security-Policy', "default-src 'self'; script-src 'self'; style-src 'self'; style-src-attr 'unsafe-inline'; connect-src 'self'; img-src 'self' data:; frame-ancestors 'none'")
            self.end_headers()

        def send_json(self, data, code=200):
            self.response_headers(code)
            self.wfile.write(json.dumps(data).encode())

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
            if not path.startswith('/api/'):
                name = 'index.html' if path == '/' else path.lstrip('/')
                p = (WEB / name).resolve()
                if not p.is_relative_to(WEB) or not p.is_file(): return self.send_json({'error': 'Not found'}, 404)
                self.response_headers(200, mimetypes.guess_type(str(p))[0] or 'text/plain', cookie=True)
                self.wfile.write(p.read_bytes())
                return
            if path == '/api/state':
                return self.send_json({'settings': store.get('settings', 'main'), 'providers': [{**p, 'models': providers.saved_models(p)} for p in store.all('providers')],
                                      'bots': store.all('bots'), 'browser_logins': store.all('browser_logins'), 'chats': store.all('chats'), 'schedules': store.all('schedules'),
                                      'runs': store.all('runs')[:100], 'coding_platforms': coding.inventory()})
            if path == '/api/health':
                return self.send_json({'app': 'FLOYDBOT', 'version': '1.0.0', 'status': 'running'})
            if path == '/api/browser-status':
                return self.send_json(safari.status())
            if path == '/api/files':
                p = Path(query.get('path', [store.get('settings', 'main')['workspace']])[0]).expanduser().resolve()
                entries = []
                for child in sorted(p.iterdir(), key=lambda x: (not x.is_dir(), x.name.lower())):
                    try:
                        stat = child.stat()
                        entries.append({'name': child.name, 'path': str(child), 'directory': child.is_dir(), 'bytes': stat.st_size})
                    except OSError:
                        entries.append({'name': child.name, 'path': str(child), 'directory': False, 'bytes': None})
                return self.send_json({'path': str(p), 'parent': str(p.parent), 'entries': entries,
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
                data = json.loads(self.rfile.read(int(self.headers_in.get('Content-Length', 0))) or b'{}')
                self.post(data)
            except (BrokenPipeError, ConnectionResetError): pass
            except Exception as e: self.send_json({'error': str(e)}, 400)

        def post(self, d):
            path = urllib.parse.urlsplit(self.path).path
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
                for k in ('provider_id', 'workspace', 'theme', 'coding'):
                    if k in d: settings[k] = d[k]
                if d.get('coding', {}).get('id') not in (None, '', 'builtin'):
                    coding.argv_for(d['coding'], 'configuration check')
                return self.send_json(store.put('settings', settings))
            if path == '/api/browser-logins':
                return self.send_json(logins.save(store, d))
            if path == '/api/providers':
                identity = d.get('id') or uid()
                old = store.get('providers', identity) or {}
                profile = {**old, **{k: d[k] for k in ('name', 'kind', 'base_url', 'model', 'models', 'key_env', 'max_tokens', 'timeout') if k in d}}
                profile.update(id=identity, has_key=old.get('has_key', False))
                if profile.get('kind') not in providers.KINDS: raise ValueError('Choose OpenAI-compatible, Anthropic, or Ollama.')
                profile['models'] = providers.saved_models(profile)
                if d.get('api_key'):
                    providers.secret_save(identity, d['api_key'])
                    profile['has_key'] = True
                return self.send_json(store.put('providers', profile))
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
                old = store.get('bots', d.get('id')) or {}
                bot = {k: d.get(k, old.get(k, '')) for k in ('name', 'instructions', 'knowledge', 'color', 'provider_id', 'model')}
                bot['id'] = d.get('id') or uid()
                if not bot['name'].strip(): raise ValueError('Give your bot a name.')
                if bot['provider_id'] and (not store.get('providers', bot['provider_id']) or not bot['model'].strip()):
                    raise ValueError('Choose the provider and model you want this bot to use.')
                if not bot['provider_id']: bot['model'] = ''
                return self.send_json(store.put('bots', bot))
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

    server = ThreadingHTTPServer(('127.0.0.1', port), Handler)
    server.daemon_threads = True
    server.store, server.engine = store, engine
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
        for cancel in list(server.engine.active.values()): cancel.set()
        server.server_close()


if __name__ == '__main__': main()
