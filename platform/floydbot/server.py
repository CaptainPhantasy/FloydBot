import argparse
import base64
import http.cookies
import json
import mimetypes
import signal
import os
import re
import shutil
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from .store import Store, uid
from .agent import Engine, execute
from .instance import Instance, AccessDenied, NotFound, SignInRequired, Throttled, LegacyDataRoot, SESSION_SECONDS
from . import (access, providers, coding, safari, logins, bots, context, autonomy, spending, cache, zapier,
               local_models, mcp_connections, skills, mcp_oauth, plugins, tools, media, backup, notifier, branches,
               tailscale)

mimetypes.add_type('font/woff2', '.woff2')

WEB = Path(__file__).resolve().parent.parent / 'web'
REPO = Path(__file__).resolve().parents[2]
SESSION_COOKIE = 'floydbot_session'
VERSION = '1.1.0'
JSON_LIMIT = 32 * 1024 * 1024
UPLOAD_LIMIT = 100 * 1024 * 1024
CONTENT_SECURITY_POLICY = ("default-src 'self'; script-src 'self'; style-src 'self'; "
                           "style-src-attr 'unsafe-inline'; connect-src 'self'; "
                           "img-src 'self' data: blob:; media-src 'self' data: blob:; frame-ancestors 'none'")
INTERNAL_RUN_FIELDS = ('system_prompt', 'working_context', 'live_context', 'task_prompt', 'prompt_files')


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
    origins = {_origin('http://%s:%s' % (host, port)) for host in ('localhost', '127.0.0.1', '[::1]')}
    return origins | tailscale.serve_origins(port)


def browser_request_allowed(headers, origins):
    if headers.get('Sec-Fetch-Site', '').lower() in ('cross-site', 'same-site'): return False
    for name in ('Origin', 'Referer'):
        values = headers.get_all(name, [])
        if len(values) > 1: return False
        if values:
            return _origin(values[0], referer=name == 'Referer') in origins
    if headers.get('Sec-Fetch-Site') is not None: return False
    return headers.get('Content-Type', '').split(';', 1)[0].strip().lower() == 'application/json'


def browser_host_allowed(headers, origins):
    """Reject a request whose Host is not one of this instance's own addresses."""
    host = (headers.get('Host') or '').strip().lower().rstrip('.')
    if not host:
        return False
    try:
        request = urllib.parse.urlsplit('//' + host)
        if request.username is not None or request.password is not None or not request.hostname:
            return False
        request_port = request.port
    except ValueError:
        return False
    for origin in origins:
        try:
            if isinstance(origin, str):
                parsed = urllib.parse.urlsplit(origin)
                scheme = parsed.scheme
                name = parsed.hostname
                port = parsed.port if parsed.port is not None else (443 if scheme == 'https' else 80)
            else:
                scheme, name, port = origin
            if not name or name.lower().rstrip('.') != request.hostname:
                continue
            default_port = 443 if scheme == 'https' else 80
            if request_port == port or (request_port is None and port == default_port):
                return True
        except (TypeError, ValueError):
            continue
    return False


def _safe_name(value, fallback='file'):
    value = Path(str(value or fallback)).name
    value = re.sub(r'[^\w .()\[\]-]+', '_', value).strip(' .')
    return value[:180] or fallback


def _clean_run(run):
    return {k: v for k, v in run.items() if k not in INTERNAL_RUN_FIELDS}


def delete_background(store, identity, confirm=False):
    record = store.get('backgrounds', identity)
    if not record:
        raise ValueError('Background not found.')
    plan = {'confirm': bool(confirm), 'background': {'id': identity, 'name': record.get('name', ''), 'url': record.get('url', '')}}
    if not confirm:
        return plan
    folder = (store.directory / 'backgrounds').resolve()
    path = (folder / str(record.get('filename') or '')).resolve()
    if path.parent == folder and (path.exists() or path.is_symlink()):
        path.unlink(missing_ok=True)
    store.delete_document('backgrounds', identity)
    def clear_selection(settings):
        appearance = dict(settings.get('appearance') or {})
        if appearance.get('background') == record.get('url'):
            appearance['background'] = ''
            settings['appearance'] = appearance
        return settings
    store.update_document('settings', 'main', clear_selection)
    store.audit('background-delete', identity, detail={'name': record.get('name', '')})
    return {**plan, 'deleted': identity}


def trash_folder():
    return Path.home() / '.Trash'


def trash_path(store, value, confirm=False):
    """Report, then move an owner-selected file or folder to the macOS Trash."""
    raw = Path(str(value or '')).expanduser()
    access.check(store, raw)
    target = raw.absolute()
    if not target.exists() and not target.is_symlink():
        raise ValueError('File or folder not found.')
    resolved = target.resolve()
    data = store.directory.resolve()
    # With several users the whole data root is FloydBot's own: other profiles and the instance database too.
    own = (data, store.instance.root) if store.instance is not None else (data,)
    for protected in (Path('/'), Path.home().resolve(), *own):
        if resolved == protected or protected.is_relative_to(resolved):
            raise ValueError('This location cannot be moved to the Trash from FLOYDBOT.')
    if any(resolved.is_relative_to(folder) for folder in own):
        raise ValueError('FloydBot’s own data folder is managed from its own controls.')
    plan = {'confirm': bool(confirm), 'path': str(target), 'name': target.name,
            'directory': target.is_dir(), 'symlink': target.is_symlink()}
    if not confirm:
        return plan
    trash = trash_folder()
    trash.mkdir(mode=0o700, parents=True, exist_ok=True)
    name = target.name or 'item'
    destination = trash / name
    index = 2
    while destination.exists() or destination.is_symlink():
        destination = trash / (name + ' ' + str(index))
        index += 1
    try:
        shutil.move(str(target), str(destination))
    except OSError as error:
        raise ValueError('Could not move this item to the Trash: ' + (error.strerror or str(error))) from error
    store.audit('file.trash', str(target), detail={'trashed_to': str(destination)})
    return {**plan, 'trashed_to': str(destination)}


def _chat_attachment_path(store, chat_id):
    safe = re.sub(r'[^\w-]', '_', str(chat_id or ''))[:64] or 'unfiled'
    return store.directory / 'attachments' / safe


def _chat_attachments(store, chat_id):
    folder = _chat_attachment_path(store, chat_id)
    folder.mkdir(parents=True, exist_ok=True, mode=0o700)
    return folder


def import_knowledge(store, bot_id, path, scope='bot'):
    """Import readable text from a file or folder, reporting what was skipped."""
    target = access.check(store, str(path or ''))
    if not target.exists(): raise ValueError('Choose a file or folder that exists.')
    # A folder can hold links into places this profile may not read: each file is judged where it really is.
    files = [target] if target.is_file() else [item for item in target.rglob('*')
                                                if item.is_file() and access.allowed(store, item)][:200]
    documents, skipped = [], []
    for file in files:
        extracted = media.extract(file)
        if not extracted.get('text'):
            skipped.append({'name': file.name, 'reason': extracted.get('note') or 'No readable text was found.'})
            continue
        documents.append(store.knowledge_doc(bot_id, file.name, str(file), extracted['text'],
                                             scope=scope, mime=extracted.get('mime', '')))
    if not documents:
        if target.is_file():
            reason = skipped[0]['reason'] if skipped else 'No readable text was found.'
            raise ValueError(target.name + ': ' + reason)
        raise ValueError('No readable text was found in the selected folder.')
    return {'documents': documents, 'skipped': skipped}


def adopt_attachments(store, chat, attachments):
    """Move uploads made before the conversation existed into its own folder."""
    adopted, moved = adopt_attachments_with_rollback(store, chat, attachments)
    return adopted


def adopt_attachments_with_rollback(store, chat, attachments):
    if not attachments:
        return attachments, []
    source_root = (store.directory / 'attachments' / 'unfiled').resolve()
    target_root = _chat_attachment_path(store, chat['id']).resolve()
    adopted, moves = [], []
    for item in attachments:
        if not isinstance(item, dict) or not item.get('path'):
            adopted.append(item)
            continue
        try: source = Path(str(item['path'])).resolve()
        except OSError:
            adopted.append(item); continue
        if not source.is_relative_to(source_root) or not source.is_file():
            adopted.append(item)
            continue
        target_root.mkdir(parents=True, exist_ok=True, mode=0o700)
        destination = target_root / (uid() + '-' + _safe_name(source.name))
        try:
            shutil.move(str(source), str(destination))
            os.chmod(destination, 0o600)
        except OSError:
            adopted.append(item); continue
        artifact = store.artifact_for_path(str(item['path']))
        if artifact:
            store.artifact_rehome(artifact['id'], str(destination), chat['id'], chat.get('bot_id', ''))
        adopted.append({**item, 'path': str(destination)})
        moves.append((str(source), str(destination), artifact.get('id') if artifact else ''))
    try: source_root.rmdir()
    except OSError: pass
    return adopted, moves


def undo_attachment_adoption(store, chat, moves):
    for old_path, new_path, artifact_id in moves:
        source = Path(new_path)
        if not source.is_file():
            continue
        Path(old_path).parent.mkdir(parents=True, exist_ok=True)
        try: shutil.move(str(source), old_path)
        except OSError: continue
        if artifact_id:
            store.artifact_rehome(artifact_id, old_path, '', '')


def fork_chat(store, chat_id, message_id):
    """Fork a conversation and carry its uploaded files into the new chat."""
    chat = store.get('chats', chat_id)
    message = store.message_get(message_id)
    if not chat or not message or message.get('chat_id') != chat_id:
        raise ValueError('Chat or message not found.')
    fork = {'id': uid(), 'title': (chat.get('title') or 'Conversation') + ' · fork',
            'bot_id': chat.get('bot_id', 'floyd'), 'workspace': chat.get('workspace', ''),
            'provider_id': chat.get('provider_id', ''), 'model': chat.get('model', ''),
            'archived': False, 'created': time.time(), 'updated': time.time(),
            'forked_from': chat['id'], 'fork_message_id': message['id']}
    store.put('chats', fork)
    folder = _chat_attachments(store, fork['id'])
    attachment_root = (store.directory / 'attachments').resolve()
    copied = {}

    def carried(path):
        if not path:
            return path
        try:
            source = Path(str(path)).resolve()
            if not source.is_relative_to(attachment_root) or not source.is_file():
                return path
        except OSError:
            return path
        key = str(source)
        if key not in copied:
            destination = folder / (uid() + '-' + _safe_name(source.name))
            try:
                shutil.copy2(source, destination)
                os.chmod(destination, 0o600)
            except OSError:
                return path
            copied[key] = str(destination)
        return copied[key]

    for item in store.messages(chat['id']):
        if item['created'] > message['created']:
            break
        body = {k: v for k, v in item.items() if k not in ('id', 'created', 'run_id')}
        for field in ('attachments', 'content_parts'):
            if body.get(field):
                body[field] = [{**part, 'path': carried(part['path'])}
                               if isinstance(part, dict) and part.get('path') else part for part in body[field]]
        store.message(fork['id'], body)
    return fork


def _artifact_dict(store, record):
    item = dict(record)
    item['url'] = '/api/file-download?path=' + urllib.parse.quote(record.get('path', ''))
    if record.get('thumbnail'):
        item['thumb_url'] = '/api/artifact-thumb?id=' + record['id']
    return item


def _ingest_url(url):
    parsed = urllib.parse.urlsplit(str(url))
    if parsed.scheme not in ('http', 'https') or not parsed.hostname:
        raise ValueError('Enter a complete http:// or https:// address.')
    request = urllib.request.Request(str(url), headers={'User-Agent': 'FLOYDBOT/1.1'})
    with urllib.request.urlopen(request, timeout=60) as response:
        data = response.read(4 * 1024 * 1024)
        mime = response.headers.get('Content-Type', 'text/html').split(';')[0]
    if 'html' in mime:
        text = data.decode('utf-8', errors='replace')
        text = re.sub(r'(?is)<(script|style).*?</\1>', ' ', text)
        text = re.sub(r'(?s)<[^>]+>', ' ', text)
        text = re.sub(r'\s+', ' ', text).strip()
    else:
        text = data.decode('utf-8', errors='replace')
    return text[:2 * 1024 * 1024], mime


def rotate_logs(directory):
    for name in ('server.log', 'server-error.log'):
        path = Path(directory) / name
        try:
            if path.is_file() and path.stat().st_size > 10 * 1024 * 1024:
                target = path.with_name(name + '.1')
                if target.exists(): target.unlink()
                path.rename(target)
        except OSError:
            pass


class Responder(BaseHTTPRequestHandler):
    """Response helpers shared by a profile's handler and the platform's front handler."""
    protocol_version = 'HTTP/1.1'
    set_cookies = ()

    def log_message(self, *args): pass

    def end_headers(self):
        for cookie in self.set_cookies: self.send_header('Set-Cookie', cookie)
        super().end_headers()

    def response_headers(self, code, typ='application/json', length=None, cache=False):
        self.send_response(code)
        self.send_header('Content-Type', typ)
        self.send_header('Cache-Control', 'public, max-age=31536000, immutable' if cache else 'no-store')
        if length is not None: self.send_header('Content-Length', str(length))
        self.send_header('X-Content-Type-Options', 'nosniff')
        self.send_header('X-Frame-Options', 'DENY')
        self.send_header('Content-Security-Policy', CONTENT_SECURITY_POLICY)
        self.end_headers()

    def send_json(self, data, code=200):
        body = json.dumps(data, ensure_ascii=False).encode()
        self.response_headers(code, length=len(body))
        self.wfile.write(body)

    def send_bytes(self, data, typ, download=None, cache=False):
        self.send_response(200)
        self.send_header('Content-Type', typ)
        self.send_header('Content-Length', str(len(data)))
        self.send_header('Cache-Control', 'public, max-age=86400' if cache else 'no-store')
        self.send_header('X-Content-Type-Options', 'nosniff')
        self.send_header('X-Frame-Options', 'DENY')
        self.send_header('Content-Security-Policy', CONTENT_SECURITY_POLICY)
        if download:
            self.send_header('Content-Disposition', "attachment; filename*=UTF-8''" + urllib.parse.quote(download))
        self.end_headers()
        self.wfile.write(data)

    def send_web_file(self, path):
        name = 'index.html' if path == '/' else path.lstrip('/')
        p = (WEB / name).resolve()
        if not p.is_relative_to(WEB) or not p.is_file(): return self.send_json({'error': 'Not found'}, 404)
        mime = 'application/manifest+json' if name.endswith('.webmanifest') else (mimetypes.guess_type(str(p))[0] or 'text/plain')
        cache = name.startswith(('assets/', 'vendor/')) or name.endswith('.css')
        return self.send_bytes(p.read_bytes(), mime, cache=cache)

    def send_oauth_return(self, query):
        mcp_oauth.complete(query)
        body = b'<html><head><meta name="viewport" content="width=device-width"></head><body><h1>Sign-in returned to FloydBot.</h1><p>Return to your FloydBot tab to finish connecting. You can close this tab.</p></body></html>'
        self.response_headers(200, 'text/html', length=len(body))
        self.wfile.write(body)


def boot_engine(store):
    """The Engine for one profile's Store, after settling work a previous process left running."""
    local_models.recover(store)
    engine = Engine(store)
    for run in getattr(store, 'interrupted_at_startup', []):
        try:
            chat = store.get('chats', run.get('chat_id', '')) or {}
            bot = store.get('bots', run.get('bot_id') or chat.get('bot_id') or 'floyd') or {}
            if chat and bot: notifier.run_finished(store, run, chat, bot)
        except Exception:
            pass
    return engine


class WorkspaceServer(ThreadingHTTPServer):
    request_queue_size = 128

    def handle_error(self, request, client_address):
        if isinstance(sys.exc_info()[1], (ConnectionResetError, BrokenPipeError)):
            return
        super().handle_error(request, client_address)


def make_profile_handler(store, engine):
    """The request handler class for one profile: every route works on this Store and Engine."""

    class Handler(Responder):
        def do_GET(self):
            if not browser_host_allowed(self.headers, self.server.browser_origins):
                self.close_connection = True
                return self.send_json({'error': 'Open FloydBot from its own address.'}, 403)
            try: self.get()
            except (BrokenPipeError, ConnectionResetError): pass
            except AccessDenied as e: self.send_json({'error': str(e)}, 403)
            except Exception as e: self.send_json({'error': str(e)}, 400)

        def get(self):
            parsed = urllib.parse.urlsplit(self.path)
            path = parsed.path
            query = urllib.parse.parse_qs(parsed.query)
            if path == '/api/mcp-oauth-status':
                return self.send_json(mcp_oauth.status(query.get('id', [''])[0]))
            if path == '/api/mcp-oauth-callback':
                return self.send_oauth_return(query)
            if path.startswith('/backgrounds/'):
                name = path.removeprefix('/backgrounds/')
                record = next((b for b in store.all('backgrounds') if b['filename'] == name), None)
                if not record: return self.send_json({'error': 'Background not found'}, 404)
                return self.send_bytes(access.check(store, store.directory / 'backgrounds' / record['filename']).read_bytes(), record['mime'], cache=True)
            if path.startswith('/media/'):
                record = store.media(path.removeprefix('/media/'))
                if not record or not record['path'].is_file(): return self.send_json({'error': 'Media not found'}, 404)
                return self.send_bytes(access.check(store, record['path']).read_bytes(), record['mime'], cache=True)
            if path.startswith('/api/runs/') and path.endswith('/stream'):
                return self.stream(path.split('/')[3], query)
            if not path.startswith('/api/'):
                return self.send_web_file(path)
            if path == '/api/state':
                chats = store.all('chats')
                runs = store.runs_page(limit=60)
                return self.send_json({
                    'version': VERSION, 'skills': store.all('skills'),
                    'mcp_connections': [mcp_connections.public(r) for r in store.all('mcp_connections')],
                    'settings': store.get('settings', 'main'),
                    'providers': [{**store.provider_view(p), 'models': providers.saved_models(p)} for p in store.all('providers')],
                    'bots': [bots.public(store, b) for b in store.all('bots')],
                    'zapier': [zapier.public(r) for r in store.all('zapier')],
                    'browser_logins': store.all('browser_logins'),
                    'chats': [{k: v for k, v in c.items() if k != 'prompt_snapshot'} for c in chats[:500]],
                    'chats_recent_total': store.chats_count(False),
                    'chats_archived_total': store.chats_count(True),
                    'chats_total': len(chats),
                    'schedules': store.all('schedules'),
                    'runs': [_clean_run(r) for r in runs],
                    'runs_total': store.count('runs'),
                    'heartbeats': store.all('heartbeats'), 'reports': store.all('reports')[:100],
                    'backgrounds': store.all('backgrounds'), 'coding_platforms': coding.inventory(),
                    'model_imports': store.all('model_imports')[:30],
                    'notifications_unread': store.unread_notifications(),
                    'computer_state': store.get('computer_state', 'main') or {},
                    'tasks': store.tasks(limit=100),
                    'stats': store.stats()})
            if path == '/api/health':
                return self.send_json({'app': 'FLOYDBOT', 'version': VERSION, 'status': 'running',
                                       'pid': os.getpid(), 'scheduler_last_tick': engine.scheduler_last_tick,
                                       'active_runs': len(engine.active),
                                       'autonomous_bots': sum(bool(j.get('enabled')) for j in store.all('heartbeats'))})
            if path == '/api/diagnostics':
                return self.send_json(self.diagnostics())
            if path == '/api/bot-context':
                bot = store.get('bots', query.get('id', [''])[0])
                if not bot: raise ValueError('Bot not found.')
                data = context.describe(store, bot)
                data.update(memories=store.memories(bot['id'], limit=100),
                            knowledge=store.knowledge_docs(bot_id=bot['id'], limit=100),
                            tasks=store.tasks(assignee_id=bot['id'], limit=100))
                return self.send_json(data)
            if path == '/api/spending':
                return self.send_json(spending.summary(store))
            if path == '/api/browser-status':
                return self.send_json(safari.status())
            if path == '/api/native-status':
                from . import native
                return self.send_json(native.status())
            if path == '/api/computer-status':
                from . import native
                return self.send_json({'state': store.get('computer_state', 'main') or {},
                                       'stop': (store.directory / 'COMPUTER_STOP').exists(),
                                       'permissions': native.status().get('permissions', {})})
            if path == '/api/local-models':
                return self.send_json(local_models.find(query.get('path', [''])[0], store=store))
            if path == '/api/skill-catalog':
                return self.send_json(skills.catalog(query.get('repo', ['anthropics/skills'])[0], query.get('folder', ['skills'])[0]))
            if path == '/api/plugin-catalog':
                return self.send_json(mcp_connections.catalog(query.get('search', [''])[0], query.get('cursor', [''])[0]))
            if path == '/api/worktrees':
                return self.send_json({'worktrees': coding.worktrees(store)})
            if path == '/api/retained-artifacts':
                items = store.kept_artifacts()
                return self.send_json({'count': len(items), 'bytes': sum(item['bytes'] for item in items),
                                       'files': [item['path'] for item in items]})
            if path == '/api/plugin-storage':
                return self.send_json(plugins.storage(store))
            if path == '/api/automatic-chats':
                days = int(query.get('days', ['30'])[0] or 30)
                chats = store.automatic_chats(days)
                return self.send_json({'count': len(chats), 'days': days,
                                       'chats': [{'id': chat['id'], 'title': chat.get('title', ''),
                                                  'updated': chat.get('updated', 0)} for chat in chats]})
            if path == '/api/model-import':
                return self.send_json(store.get('model_imports', query.get('id', [''])[0]))
            if path == '/api/model-capabilities':
                selected = query.get('provider_id', [''])[0]
                result = {}
                for profile in store.all('providers'):
                    if selected and profile['id'] != selected: continue
                    result[profile['id']] = {model: providers.capabilities({**profile, 'model': model})
                                             for model in providers.saved_models(profile)}
                return self.send_json(result)
            if path == '/api/files':
                p = access.check(store, query.get('path', [store.get('settings', 'main')['workspace']])[0])
                entries = []
                for child in sorted(p.iterdir(), key=lambda x: (not x.is_dir(), x.name.lower())):
                    if child.name.startswith('.floydbot-backup-') or '.backup-' in child.name: continue
                    if not access.allowed(store, child): continue   # a place this profile may not see is not offered
                    if len(entries) >= 3000: break
                    try:
                        stat = child.stat()
                        entries.append({'name': child.name, 'path': str(child), 'directory': child.is_dir(),
                                        'executable': child.is_file() and os.access(child, os.X_OK),
                                        'bytes': stat.st_size, 'mime': mimetypes.guess_type(child.name)[0] or ''})
                    except OSError:
                        entries.append({'name': child.name, 'path': str(child), 'directory': False, 'bytes': None})
                return self.send_json({'path': str(p), 'parent': str(p.parent), 'home': str(Path.home()),
                                       'entries': entries,
                                       'drives': [{'name': x.name, 'path': str(x)} for x in Path('/Volumes').iterdir() if x.is_dir()]
                                                 if Path('/Volumes').is_dir() else []})
            if path == '/api/file':
                p = access.check(store, query['path'][0])
                data = p.read_bytes()
                mime = mimetypes.guess_type(str(p))[0] or 'application/octet-stream'
                binary = media.kind_for(p, mime) != 'text' and not mime.startswith('text/')
                if binary or b'\x00' in data[:8192]:
                    return self.send_json({'path': str(p), 'bytes': len(data), 'mime': mime, 'binary': True,
                                           'download': '/api/file-download?path=' + urllib.parse.quote(str(p))})
                try: content = data.decode('utf-8')
                except UnicodeDecodeError: content = data.decode('utf-8', errors='replace')
                if len(data) > 2 * 1024 * 1024:
                    return self.send_json({'path': str(p), 'bytes': len(data), 'mime': mime, 'binary': True,
                                           'too_large': True, 'download': '/api/file-download?path=' + urllib.parse.quote(str(p))})
                return self.send_json({'path': str(p), 'content': content, 'bytes': len(data), 'mime': mime, 'binary': False})
            if path == '/api/file-download':
                p = access.check(store, query['path'][0])
                mime = mimetypes.guess_type(str(p))[0] or 'application/octet-stream'
                self.send_response(200)
                self.send_header('Content-Type', mime)
                self.send_header('Content-Disposition', "attachment; filename*=UTF-8''" + urllib.parse.quote(p.name))
                self.send_header('Content-Length', str(p.stat().st_size))
                self.end_headers()
                with p.open('rb') as f:
                    while block := f.read(1024 * 1024): self.wfile.write(block)
                return
            if path == '/api/version-storage':
                return self.send_json(store.version_summary())
            if path == '/api/versions':
                return self.send_json({'versions': store.versions(query.get('path', [''])[0])})
            if path == '/api/artifact-thumb':
                record = store.artifact_get(query.get('id', [''])[0])
                if not record: return self.send_json({'error': 'Artifact not found'}, 404)
                source = record.get('thumbnail') or record.get('path')
                if source: access.check(store, source)
                target = store.directory / 'thumbs' / (record['id'] + '.png')
                if not target.is_file():
                    made = media.thumbnail(source, target)
                    if not made: return self.send_json({'error': 'No preview is available for this artifact.'}, 404)
                return self.send_bytes(target.read_bytes(), 'image/png', cache=True)
            if path == '/api/artifacts':
                tag = query.get('kind', [''])[0]
                found = store.artifacts(chat_id=query.get('chat_id', [''])[0] or None,
                                        bot_id=query.get('bot_id', [''])[0] or None,
                                        kind=tag or None, limit=int(query.get('limit', ['100'])[0]))
                return self.send_json({'artifacts': [_artifact_dict(store, a) for a in found]})
            if path == '/api/library':
                bot_id = query.get('bot_id', [''])[0]
                found = store.artifacts(bot_id=bot_id or None, limit=300)
                groups = {'pages': [], 'media': [], 'all': [_artifact_dict(store, a) for a in found]}
                for item in found:
                    kind = item.get('kind', '')
                    if kind in ('image', 'audio', 'video') or (item.get('mime') or '').startswith(('image/', 'audio/', 'video/')):
                        groups['media'].append(_artifact_dict(store, item))
                    elif (item.get('mime') or '').startswith(('text/', 'application/pdf')) or kind in ('text', 'pdf', 'document'):
                        groups['pages'].append(_artifact_dict(store, item))
                return self.send_json(groups)
            if path == '/api/memories':
                bot_id = query.get('bot_id', [''])[0]; q = query.get('q', [''])[0]
                found = store.search_memories(q, bot_id or None) if q else store.memories(
                    bot_id=bot_id or None, scope=query.get('scope', [''])[0] or None,
                    status=query.get('status', [''])[0] or None)
                return self.send_json({'memories': found})
            if path == '/api/knowledge':
                bot_id = query.get('bot_id', [''])[0]; q = query.get('q', [''])[0]
                if q: return self.send_json({'chunks': store.search_knowledge(q, bot_id or None)})
                return self.send_json({'documents': store.knowledge_docs(bot_id=bot_id or None)})
            if path == '/api/tasks':
                return self.send_json({'tasks': store.tasks(status=query.get('status', [''])[0] or None,
                    assignee_id=query.get('assignee_id', [''])[0] or None, bot_id=query.get('bot_id', [''])[0] or None,
                    limit=int(query.get('limit', ['200'])[0]))})
            if path == '/api/notifications':
                return self.send_json({'notifications': store.notifications(limit=int(query.get('limit', ['100'])[0]),
                    unread_only=query.get('unread', [''])[0] in ('1', 'true')),
                    'unread': store.unread_notifications()})
            if path == '/api/audit':
                return self.send_json({'audit': store.audit_log(limit=int(query.get('limit', ['200'])[0]))})
            if path == '/api/search':
                q = query.get('q', [''])[0]
                artifacts = store.search_artifacts(q, limit=30)
                if not artifacts:
                    needle = str(q).lower()
                    artifacts = [a for a in store.artifacts(limit=500)
                                 if needle and (needle in (a.get('title') or '').lower() or needle in (a.get('path') or '').lower())]
                return self.send_json({'messages': store.search_messages(q, query.get('chat_id', [''])[0] or None,
                                                                         bot_id=query.get('bot_id', [''])[0] or None),
                                       'artifacts': [_artifact_dict(store, a) for a in artifacts]})
            if path == '/api/drafts':
                chat_id = query.get('chat_id', [''])[0]
                return self.send_json({'draft': store.draft_get(chat_id) if chat_id else None})
            if path == '/api/questions':
                return self.send_json({'questions': [q for q in store.all('questions') if q.get('status') == 'waiting']})
            if path == '/api/backups':
                return self.send_json({'backups': backup.listing(store)})
            if path == '/api/backup-download':
                name = _safe_name(query.get('name', [''])[0])
                p = (store.directory / 'backups' / name).resolve()
                if not p.is_relative_to((store.directory / 'backups').resolve()) or not p.is_file():
                    return self.send_json({'error': 'Backup not found'}, 404)
                return self.send_bytes(p.read_bytes(), 'application/zip', download=name)
            if path == '/api/chats':
                archived = query.get('archived', [None])[0]
                archived = None if archived is None else archived in ('1', 'true')
                before = query.get('before', [None])[0]
                return self.send_json({'chats': store.chats_page(limit=int(query.get('limit', ['50'])[0]),
                                                                 before=float(before) if before else None,
                                                                 archived=archived),
                                       'total': store.chats_count(archived)})
            if path == '/api/runs':
                return self.send_json({'runs': [_clean_run(r) for r in store.runs_page(
                    chat_id=query.get('chat_id', [''])[0] or None, status=query.get('status', [''])[0] or None,
                    limit=int(query.get('limit', ['50'])[0]),
                    before=float(query.get('before', ['0'])[0]) if query.get('before', ['0'])[0] not in ('', '0') else None)]})
            if path.startswith('/api/chats/'):
                identity = path.split('/')[3]
                chat = store.get('chats', identity)
                if not chat: return self.send_json({'error': 'Chat not found'}, 404)
                limit = int(query.get('limit', ['500'])[0]); before = query.get('before', [None])[0]
                page = store.messages_page(identity, limit=limit, before=float(before) if before else None)
                runs = store.runs_page(chat_id=identity, limit=50)
                feedback = {f['id']: f['value'] for f in store.documents_for_chat('feedback', identity)}
                return self.send_json({'chat': chat, 'messages': page['messages'], 'has_more': page['has_more'],
                                       'before': page['before'], 'runs': [_clean_run(r) for r in runs],
                                       'branches': [branches.public(b) for b in branches.for_chat(store, identity)],
                                       'feedback': feedback,
                                       'draft': store.draft_get(identity),
                                       'artifacts': [_artifact_dict(store, a) for a in store.artifacts(chat_id=identity, limit=100)]})
            if path.startswith('/api/events/'):
                run_id = path.split('/')[-1]
                after = int(query.get('after', ['0'])[0])
                return self.send_json({'events': store.events(run_id, after), 'run': store.get('runs', run_id)})
            return self.send_json({'error': 'Not found'}, 404)

        def stream(self, run_id, query):
            after = int(query.get('after', ['0'])[0])
            header = self.headers.get('Last-Event-ID', '')
            if header.isdigit(): after = int(header)
            self.send_response(200)
            self.send_header('Content-Type', 'text/event-stream')
            self.send_header('Cache-Control', 'no-store')
            self.send_header('Connection', 'keep-alive')
            self.send_header('X-Accel-Buffering', 'no')
            self.end_headers()
            self.wfile.write(b'retry: 2000\n\n'); self.wfile.flush()
            try:
                while True:
                    events = store.events(run_id, after, limit=500)
                    for event in events:
                        after = event['seq']
                        payload = json.dumps(event, ensure_ascii=False)
                        self.wfile.write(('id: %s\nevent: %s\ndata: %s\n\n' % (event['seq'], event['type'], payload)).encode())
                    run = store.get('runs', run_id)
                    if run:
                        self.wfile.write(('event: run\ndata: %s\n\n' % json.dumps(_clean_run(run), ensure_ascii=False)).encode())
                    self.wfile.flush()
                    if run and run.get('status') in ('complete', 'error', 'cancelled', 'interrupted'):
                        if not events: break
                    if not events:
                        store.wait_event(run_id, after, timeout=1.0)
                        self.wfile.write(b': ping\n\n'); self.wfile.flush()
            except (BrokenPipeError, ConnectionResetError):
                pass

        def do_POST(self):
            path = urllib.parse.urlsplit(self.path).path
            if not browser_host_allowed(self.headers, self.server.browser_origins):
                self.close_connection = True
                return self.send_json({'error': 'Open FloydBot from its own address.'}, 403)
            if path == '/api/upload':
                try: self.upload()
                except (BrokenPipeError, ConnectionResetError): pass
                except AccessDenied as e: self.send_json({'error': str(e)}, 403)
                except Exception as e: self.send_json({'error': str(e)}, 400)
                return
            try:
                if not browser_request_allowed(self.headers, self.server.browser_origins):
                    self.close_connection = True
                    return self.send_json({'error': 'Open FloydBot and try this action from its own page.'}, 403)
                length = int(self.headers.get('Content-Length', 0))
                if length > JSON_LIMIT: return self.send_json({'error': 'This request is too large.'}, 413)
                data = json.loads(self.rfile.read(length) or b'{}')
                self.post(data)
            except (BrokenPipeError, ConnectionResetError): pass
            except AccessDenied as e: self.send_json({'error': str(e)}, 403)
            except Exception as e: self.send_json({'error': str(e)}, 400)

        def upload(self):
            if not browser_request_allowed(self.headers, self.server.browser_origins):
                self.close_connection = True
                return self.send_json({'error': 'Open FloydBot and try this action from its own page.'}, 403)
            length = int(self.headers.get('Content-Length', 0))
            if length <= 0: raise ValueError('Choose a file to upload.')
            if length > UPLOAD_LIMIT: raise ValueError('Files larger than 100 MB are not supported.')
            name = _safe_name(urllib.parse.unquote(self.headers.get('X-Filename', 'upload.bin')))
            chat_id = self.headers.get('X-Chat-Id', '') or 'unfiled'
            folder = _chat_attachments(store, chat_id)
            target = folder / (uid() + '-' + name)
            temporary = target.with_suffix(target.suffix + '.part')
            remaining = length
            with temporary.open('wb') as output:
                while remaining:
                    block = self.rfile.read(min(1024 * 1024, remaining))
                    if not block: break
                    output.write(block); remaining -= len(block)
            if remaining:
                temporary.unlink(missing_ok=True)
                raise ValueError('The upload ended before all bytes arrived. Try again.')
            os.chmod(temporary, 0o600)
            os.replace(temporary, target)
            chat = store.get('chats', chat_id) or {}
            mime = self.headers.get('Content-Type', '') or mimetypes.guess_type(name)[0] or 'application/octet-stream'
            if self.headers.get('X-Purpose') == 'dictation':
                # A dictation clip is working material for the voice tool, not a file of the conversation.
                return self.send_json({'name': name, 'path': str(target), 'bytes': target.stat().st_size, 'mime': mime, 'kind': 'audio'})
            artifact = store.artifact(run_id='', chat_id=chat_id if chat else '', bot_id=chat.get('bot_id', ''),
                                      path=str(target), kind=media.kind_for(target, mime), title=name, mime=mime)
            store.audit('file.upload', str(target), detail={'bytes': target.stat().st_size})
            return self.send_json({'name': name, 'path': str(target), 'bytes': target.stat().st_size,
                                   'mime': mime, 'kind': media.kind_for(target, mime),
                                   'artifact': _artifact_dict(store, artifact)})

        def post(self, d):
            path = urllib.parse.urlsplit(self.path).path
            if path == '/api/plugin-prepare':
                return self.send_json(plugins.prepare_bundle(store, d['package']))
            if path == '/api/plugin-connect':
                return self.send_json(plugins.connect(store, d))
            if path == '/api/mcp-oauth-start':
                origin = self.headers.get('Origin') or 'http://' + self.headers.get('Host', '127.0.0.1:' + str(self.server.server_port))
                return self.send_json(mcp_oauth.begin(store, d, origin))
            if path == '/api/mcp-oauth-cancel':
                mcp_oauth.cancel(d['id']); return self.send_json({'cancelled': True})
            if path == '/api/skill-install':
                return self.send_json(skills.install(store, d))
            if path == '/api/skill-delete':
                return self.send_json(skills.delete(store, d['id'], bool(d.get('confirm'))))
            if path == '/api/skill-toggle':
                return self.send_json(skills.toggle(store, d['id'], d.get('enabled')))
            if path == '/api/mcp-connection':
                return self.send_json(mcp_connections.save(store, d))
            if path == '/api/mcp-connection-delete':
                return self.send_json(mcp_connections.delete(store, d['id'], bool(d.get('confirm'))))
            if path == '/api/mcp-check':
                return self.send_json(mcp_connections.check(store, d['id']))
            if path == '/api/mcp-toggle':
                return self.send_json(mcp_connections.toggle(store, d['id'], d.get('enabled')))
            if path == '/api/zapier':
                return self.send_json(zapier.save(store, d))
            if path == '/api/zapier-delete':
                return self.send_json(zapier.delete(store, d['id'], bool(d.get('confirm'))))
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
                identity = uid(); folder = store.directory / 'backgrounds'; folder.mkdir(exist_ok=True, mode=0o700)
                filename = identity + '.' + ext
                (folder / filename).write_bytes(data); os.chmod(folder / filename, 0o600)
                return self.send_json(store.put('backgrounds', {'id': identity, 'name': str(d.get('name') or 'My background'),
                    'filename': filename, 'mime': mime, 'url': '/backgrounds/' + filename}))
            if path == '/api/file-save':
                ctx = tools.ToolContext(store, workspace=store.get('settings', 'main')['workspace'], cancel=threading.Event())
                result = tools.execute_registered('write_file', {'path': d['path'], 'content': d['content']}, ctx)
                if result.get('kind') == 'denied': raise access.PathDenied(result['error'])
                if not result['ok']: raise ValueError(result['error'])
                return self.send_json(json.loads(result['output']))
            if path == '/api/artifact-delete':
                record = store.artifact_get(d['id'])
                if not record: raise ValueError('Artifact not found.')
                if not d.get('confirm'):
                    return self.send_json({'artifact': _artifact_dict(store, record)})
                if d.get('delete_file') and record.get('path'): access.check(store, record['path'])
                trashed = None
                source = Path(record.get('path') or '').expanduser()
                managed = False
                try: managed = source.resolve().is_relative_to((store.directory / 'artifacts').resolve())
                except OSError: managed = False
                existed = bool(record.get('path') and (source.exists() or source.is_symlink()))
                if d.get('delete_file') and record.get('path') and not managed and existed:
                    trashed = trash_path(store, str(source), confirm=True)
                store.artifact_delete(d['id'], delete_file=bool(d.get('delete_file')))
                shared = bool(record.get('path') and store.artifact_for_path(record['path']))
                return self.send_json({'deleted': d['id'],
                                       'file_deleted': bool(d.get('delete_file') and managed and existed and not shared),
                                       'file_kept_shared': bool(d.get('delete_file') and shared),
                                       'trashed_to': trashed.get('trashed_to') if trashed else None})
            if path == '/api/background-delete':
                return self.send_json(delete_background(store, d['id'], bool(d.get('confirm'))))
            if path == '/api/file-delete':
                return self.send_json(trash_path(store, d.get('path'), bool(d.get('confirm'))))
            if path == '/api/file-upload':
                data = base64.b64decode(d['base64'], validate=True)
                if len(data) > UPLOAD_LIMIT: raise ValueError('Files larger than 100 MB are not supported.')
                p = access.check(store, d['path'])
                p.parent.mkdir(parents=True, exist_ok=True)
                prior = None
                if p.exists():
                    versions = store.directory / 'versions' / 'manual'
                    versions.mkdir(parents=True, exist_ok=True, mode=0o700)
                    prior = versions / (p.name + '.' + str(time.time_ns()))
                    prior.write_bytes(p.read_bytes())
                    store.version_add(str(p), str(prior), bytes=p.stat().st_size)
                p.write_bytes(data); os.chmod(p, 0o600)
                artifact = store.artifact(path=str(p), kind=media.kind_for(p), title=p.name)
                return self.send_json({'written': str(p), 'bytes': p.stat().st_size,
                                       'backup': str(prior) if prior else None, 'artifact_id': artifact['id']})
            if path == '/api/folder':
                p = access.check(store, d['path']); p.mkdir(parents=True, exist_ok=True)
                return self.send_json({'path': str(p)})
            if path == '/api/settings':
                if d.get('workspace'): access.check(store, d['workspace'])
                if 'contact_policy' in d:
                    from . import outbound
                    raw = d.get('contact_policy') or {}
                    mode = str(raw.get('mode') or outbound.MODE_OWNER).strip().lower()
                    if mode not in (outbound.MODE_OWNER, outbound.MODE_ANYONE):
                        raise ValueError('Choose "owner" (only the addresses you list) or "anyone".')
                    d['contact_policy'] = {'mode': mode,
                                           'contacts': [str(c).strip() for c in (raw.get('contacts') or []) if str(c).strip()]}
                if 'budget' in d: d['budget'] = spending.validate_budget(d['budget'])
                if 'run_limits' in d:
                    limits = d['run_limits'] or {}
                    d['run_limits'] = {'max_steps': max(1, int(limits.get('max_steps') or 60)),
                                       'max_seconds': max(10, int(limits.get('max_seconds') or 1800)),
                                       'max_tokens': max(0, int(limits.get('max_tokens') or 0))}
                if d.get('coding', {}).get('id') not in (None, '', 'builtin'):
                    coding.argv_for(d['coding'], 'configuration check')
                def change(settings):
                    if 'provider_id' in d and d['provider_id'] != settings.get('provider_id'): settings['model'] = ''
                    for k in ('provider_id', 'workspace', 'theme', 'coding', 'appearance', 'budget', 'run_limits',
                              'coding_worktree', 'notify_macos', 'notify_imessage', 'notify_imessage_enabled',
                              'notify_email', 'notify_email_enabled', 'auto_titles', 'contact_policy'):
                        if k in d: settings[k] = d[k]
                    if 'auto_titles' in d: settings['auto_titles'] = d['auto_titles'] is not False
                    return settings
                return self.send_json(store.update_document('settings', 'main', change))
            if path == '/api/spending-reset':
                return self.send_json({'reset': spending.reset(store)})
            if path == '/api/login-delete':
                return self.send_json(logins.delete(store, d['id'], bool(d.get('confirm'))))
            if path == '/api/browser-logins':
                return self.send_json(logins.save(store, d))
            if path == '/api/providers':
                identity = d.get('id') or uid()
                store.provider_assert_editable(identity)  # before any Keychain write: ids are Keychain account names
                old = store.get('providers', identity) or {}
                profile = {**old, **{k: d[k] for k in ('name', 'kind', 'base_url', 'model', 'models', 'key_env', 'max_tokens', 'timeout', 'model_options', 'include_cloud', 'context_window') if k in d}}
                profile.update(id=identity, has_key=old.get('has_key', False))
                if profile.get('kind') not in providers.KINDS: raise ValueError('Choose OpenAI-compatible, Anthropic, or Ollama.')
                profile['models'] = providers.saved_models(profile)
                if 'model_options' in profile: profile['model_options'] = cache.validate_model_options(profile['model_options'])
                if d.get('api_key'):
                    providers.secret_save(identity, d['api_key']); profile['has_key'] = True
                elif old.get('has_key') and (profile.get('base_url') != old.get('base_url') or
                                            profile.get('kind') != old.get('kind')):
                    providers.secret_delete(identity)
                    profile['has_key'] = False
                store.put('providers', profile)
                changed = not old or d.get('api_key') or any(profile.get(k) != old.get(k) for k in ('kind', 'base_url', 'key_env', 'include_cloud'))
                return self.send_json(store.provider_view(providers.sync(store, identity, force=True) if changed else profile))
            if path == '/api/provider-delete':
                return self.send_json(providers.delete(store, d.get('id', ''), confirm=d.get('confirm') is True))
            if path == '/api/provider-sync':
                if d.get('id'): store.provider_assert_editable(d['id'])
                # Only an owner refreshes a connection's catalog; shared users just use it.
                ids = [d['id']] if d.get('id') else [p['id'] for p in store.all('providers') if store.provider_mine(p['id'])]
                return self.send_json({'providers': [store.provider_view(providers.sync(store, i, d.get('force', False))) for i in ids]})
            if path == '/api/worktrees':
                return self.send_json({'worktrees': coding.worktrees(store)})
            if path == '/api/model-import':
                return self.send_json(local_models.start(store, d))
            if path == '/api/retained-artifacts-clear':
                return self.send_json(store.clear_kept_artifacts(confirm=d.get('confirm') is True))
            if path == '/api/plugin-cleanup':
                return self.send_json(plugins.cleanup(store, confirm=d.get('confirm') is True))
            if path == '/api/automatic-chats-clear':
                with engine.lock:
                    result = store.clear_automatic_chats(int(d.get('days') or 30), confirm=d.get('confirm') is True)
                for item in result.get('deleted_chats', []):
                    chat_id = item['id']
                    folder = _chat_attachment_path(store, chat_id)
                    if folder.exists(): shutil.rmtree(folder, ignore_errors=True)
                    transcript = (context.directory(store, item.get('bot_id') or 'floyd') /
                                  'conversations' / (chat_id + '.json'))
                    transcript.unlink(missing_ok=True)
                return self.send_json(result)
            if path == '/api/model-uninstall':
                return self.send_json(local_models.uninstall(store, d['id'], confirm=d.get('confirm') is True))
            if path == '/api/model-import-delete':
                return self.send_json(local_models.delete(store, d['id']))
            if path == '/api/worktree-cleanup':
                return self.send_json(coding.cleanup_worktrees(store, confirm=d.get('confirm') is True))
            if path == '/api/model-import-stop':
                return self.send_json(local_models.stop(d['id']))
            if path == '/api/default-model':
                p = store.get('providers', d.get('provider_id')); model = d.get('model', '').strip()
                if not p or not model: raise ValueError('Choose a provider and model for your default.')
                def change(settings):
                    settings.update(provider_id=p['id'], model=model)
                    return settings
                return self.send_json(store.update_document('settings', 'main', change))
            if path == '/api/models':
                p = store.get('providers', d.get('id')) if d.get('id') else d
                if not p: raise ValueError('Save your provider first.')
                return self.send_json({'models': providers.models(p)})
            if path == '/api/bots':
                return self.send_json(bots.save(store, d))
            if path == '/api/bot-delete':
                with engine.lock:
                    result = bots.delete(store, d.get('id', ''), confirm=d.get('confirm') is True)
                return self.send_json(result)
            if path == '/api/bot-context':
                bot = store.get('bots', d['id'])
                if not bot: raise ValueError('Bot not found.')
                # Skill folders are judged first (bots.save), so a refusal leaves the other edits unapplied.
                if 'skill_paths' in d: bots.save(store, {'id': bot['id'], 'skill_paths': d['skill_paths']})
                context.save_layers(store, bot, d.get('layers', {}))
                if 'shared_layers' in d: context.save_shared(store, d['shared_layers'])
                data = context.describe(store, bot)
                data.update(memories=store.memories(bot['id'], limit=100),
                            knowledge=store.knowledge_docs(bot_id=bot['id'], limit=100),
                            tasks=store.tasks(assignee_id=bot['id'], limit=100))
                return self.send_json(data)
            if path == '/api/autonomy':
                return self.send_json(autonomy.configure(engine, d))
            if path == '/api/heartbeat-run':
                return self.send_json(autonomy.launch(engine, d['bot_id'], manual=True) or {'waiting': True})
            if path == '/api/chats':
                if d.get('workspace'): access.check(store, d['workspace'])
                chat = {'id': uid(), 'title': d.get('title') or 'New chat', 'bot_id': d.get('bot_id', 'floyd'),
                        'workspace': d.get('workspace', ''), 'provider_id': d.get('provider_id', ''),
                        'model': d.get('model', ''), 'archived': False, 'created': time.time(), 'updated': time.time()}
                return self.send_json(store.put('chats', chat))
            if path == '/api/chat-update':
                if d.get('workspace'): access.check(store, d['workspace'])
                def change(chat):
                    if 'bot_id' in d and d['bot_id'] != chat.get('bot_id') and store.messages(chat['id']):
                        raise ValueError('Start a new conversation to change the bot; existing history keeps its original model.')
                    for k in ('title', 'archived', 'provider_id', 'model', 'workspace', 'bot_id'):
                        if k in d: chat[k] = d[k]
                    if 'title' in d: chat['title_source'] = 'owner'
                    if 'pinned' in d: chat['pinned'] = bool(d['pinned'])
                    if 'provider_id' in d and d['provider_id'] and not store.get('providers', d['provider_id']):
                        raise ValueError('That provider is no longer saved.')
                    if any(k in d for k in ('archived', 'provider_id', 'model', 'workspace', 'bot_id')): chat['updated'] = time.time()
                    return chat
                updated = store.update_document('chats', d['id'], change)
                if not updated: raise ValueError('Chat not found.')
                return self.send_json(updated)
            if path == '/api/run':
                chat = store.get('chats', d['chat_id'])
                if not chat: raise ValueError('Chat not found.')
                for item in d.get('attachments') or []:
                    if isinstance(item, dict) and item.get('path'): access.check(store, item['path'])
                attachments, moves = adopt_attachments_with_rollback(store, chat, d.get('attachments') or [])
                try:
                    run = engine.start(d['chat_id'], d['prompt'], d.get('mode', 'chat'), attachments)
                except Exception:
                    undo_attachment_adoption(store, chat, moves)
                    raise
                return self.send_json(run)
            if path == '/api/stop':
                if not engine.stop(d['id']):
                    raise ValueError('This run is not active. If it was interrupted, open its conversation to resume it.')
                return self.send_json({'stopping': d['id']})
            if path == '/api/stop-all':
                return self.send_json({'stopped': engine.stop_all()})
            if path == '/api/resume':
                return self.send_json(engine.resume(d['id']))
            if path == '/api/answer':
                return self.send_json(engine.answer(d['id'], d['answer']))
            if path == '/api/retry':
                run = store.get('runs', d['id'])
                if not run: raise ValueError('Run not found.')
                chat = store.get('chats', run['chat_id'])
                if not chat: raise ValueError('Chat not found.')
                user = next((m for m in reversed(store.messages(chat['id'])) if m.get('role') == 'user' and m.get('run_id') == run['id']), None)
                if not user: raise ValueError('This run has no owner message to retry.')
                return self.send_json(engine.replace_history(chat['id'], user['created'], user['content'],
                                                            run.get('mode', 'chat'), attachments=user.get('attachments')))
            if path == '/api/message-edit':
                message = store.message_get(d['message_id'])
                if not message: raise ValueError('Message not found.')
                chat = store.get('chats', message['chat_id'])
                if not chat: raise ValueError('Chat not found.')
                return self.send_json(engine.replace_history(chat['id'], message['created'], d['content'],
                                                            d.get('mode', 'chat'), attachments=message.get('attachments')))
            if path == '/api/branch-switch':
                return self.send_json(branches.switch(engine, d['chat_id'], d['branch_id']))
            if path == '/api/message-feedback':
                message = store.message_get(d['message_id'])
                if not message: raise ValueError('Message not found.')
                value = d.get('value') or ''
                if value not in ('', 'up', 'down'): raise ValueError('Feedback is up, down or cleared.')
                if value: store.put('feedback', {'id': message['id'], 'chat_id': message['chat_id'], 'value': value,
                                                 'note': str(d.get('note') or '')[:2000], 'created': time.time()})
                elif store.get('feedback', message['id']): store.delete_document('feedback', message['id'])
                return self.send_json({'message_id': message['id'], 'value': value})
            if path == '/api/voice':
                return self.send_json(mcp_connections.voice(store, d.get('bot_id') or '', d.get('action', ''), d))
            if path == '/api/fork':
                return self.send_json(fork_chat(store, d['chat_id'], d['message_id']))
            if path == '/api/chat-delete':
                chat_id = d['id']
                result = engine.delete_chat(chat_id)
                folder = _chat_attachment_path(store, chat_id)
                if folder.exists():
                    shutil.rmtree(folder, ignore_errors=True)
                for path in result.get('artifact_paths', []):
                    store.discard_artifact_file(path)
                for artifact_id in result.get('artifact_ids', []):
                    (store.directory / 'thumbs' / (artifact_id + '.png')).unlink(missing_ok=True)
                branches.delete_for_chat(store, chat_id)
                transcript = (context.directory(store, result.get('bot_id') or 'floyd') /
                              'conversations' / (chat_id + '.json'))
                transcript.unlink(missing_ok=True)
                return self.send_json({'deleted': chat_id, 'counts': result['counts']})
            if path == '/api/report-delete':
                return self.send_json({'deleted': store.report_delete(d['id'])})
            if path == '/api/message-delete':
                store.delete_message(d['id']); return self.send_json({'deleted': d['id']})
            if path == '/api/drafts':
                if d.get('delete'):
                    store.draft_delete(d['chat_id']); return self.send_json({'deleted': d['chat_id']})
                return self.send_json(store.draft_save(d['chat_id'], d.get('body', ''), d.get('attachments') or []))
            if path == '/api/memories':
                if d.get('id'):
                    return self.send_json(store.memory_update(d['id'], **{k: d[k] for k in ('text', 'scope', 'status', 'confidence') if k in d}))
                return self.send_json(store.memory_add(d.get('bot_id', ''), d['text'], scope=d.get('scope', 'bot'),
                    source_type=d.get('source_type', 'owner'), source_id=d.get('source_id', ''),
                    status=d.get('status', 'accepted'), confidence=float(d.get('confidence') or 1)))
            if path == '/api/memory-delete':
                store.memory_delete(d['id']); return self.send_json({'deleted': d['id']})
            if path == '/api/memory-promote':
                memory = store.memory_update(d['id'], scope=d.get('scope', 'team'), status='accepted')
                return self.send_json(memory)
            if path == '/api/knowledge':
                bot_id = d.get('bot_id', ''); scope = d.get('scope', 'bot')
                if d.get('text'):
                    return self.send_json(store.knowledge_doc(bot_id, d.get('title') or 'Pasted note',
                                                              d.get('source') or 'owner', d['text'], scope=scope))
                if d.get('url'):
                    text, mime = _ingest_url(d['url'])
                    return self.send_json(store.knowledge_doc(bot_id, d.get('title') or d['url'], d['url'], text,
                                                              scope=scope, mime=mime, data={'url': d['url']}))
                return self.send_json(import_knowledge(store, bot_id, d.get('path', ''), scope=scope))
            if path == '/api/knowledge-delete':
                store.knowledge_delete(d['id']); return self.send_json({'deleted': d['id']})
            if path == '/api/tasks':
                if d.get('clear') == 'finished':
                    return self.send_json({'deleted': store.task_clear_finished()})
                if d.get('delete'):
                    return self.send_json({'deleted': store.task_delete(d['id'])})
                if d.get('id'):
                    return self.send_json(store.task_update(d['id'], **{k: d[k] for k in
                        ('title', 'instructions', 'status', 'priority', 'assignee_id', 'chat_id', 'run_id', 'result', 'dependencies', 'budget', 'due') if k in d}))
                return self.send_json(store.task_add(d['title'], instructions=d.get('instructions', ''),
                    bot_id=d.get('bot_id', ''), assignee_id=d.get('assignee_id', ''), chat_id=d.get('chat_id', ''),
                    run_id=d.get('run_id', ''), parent_id=d.get('parent_id', ''), status=d.get('status', 'queued'),
                    priority=d.get('priority', 0), dependencies=d.get('dependencies') or [],
                    budget=d.get('budget') or {}, due=d.get('due')))
            if path == '/api/notifications':
                if d.get('clear'): store.clear_notifications(bool(d.get('read_only')))
                elif d.get('all'): store.mark_all_notifications()
                elif d.get('id'): store.mark_notification(d['id'], d.get('read', True))
                return self.send_json({'unread': store.unread_notifications(), 'notifications': store.notifications()})
            if path == '/api/version-clear':
                return self.send_json(store.clear_versions())
            if path == '/api/restore-version':
                return self.send_json(store.restore_version(d['id']))
            if path == '/api/native-request':
                from . import native
                return self.send_json(native.request_accessibility())
            if path == '/api/native-test':
                from . import native
                allowed = {'mac_screenshot', 'mac_screen_capture', 'computer_permissions', 'computer_state'}
                tool_name = str(d.get('tool') or '')
                if tool_name not in allowed: raise ValueError('Choose a safe native check.')
                ctx = tools.ToolContext(store, workspace=store.get('settings', 'main')['workspace'], cancel=threading.Event())
                return self.send_json(native.execute(tool_name, {}, ctx))
            if path == '/api/native-warmup':
                from . import native
                ctx = tools.ToolContext(store, workspace=store.get('settings', 'main')['workspace'], cancel=threading.Event())
                checks = [('mac_mail_read', {'limit': 1}), ('mac_notes_read', {'limit': 1}),
                          ('mac_calendar_list', {}), ('mac_reminders_list', {}),
                          ('mac_contacts_search', {'query': 'a'}), ('mac_messages_read', {'limit': 1})]
                results = {}
                for name, args in checks:
                    result = native.execute(name, args, ctx)
                    results[name] = {'ok': bool(result.get('ok')), 'error': result.get('error', '')}
                return self.send_json({'checks': results,
                                       'note': 'Read-only checks only. macOS prompts may appear; approve the ones you want to grant, then restart the service.'})
            if path == '/api/computer-stop':
                (store.directory / 'COMPUTER_STOP').write_text(str(time.time()))
                state = store.get('computer_state', 'main') or {'id': 'main'}
                state.update(active=False, action='stopped', updated=time.time())
                store.put('computer_state', state)
                store.audit('computer.stop', 'owner')
                return self.send_json({'stopped': True, 'state': state})
            if path == '/api/computer-start':
                try: (store.directory / 'COMPUTER_STOP').unlink()
                except FileNotFoundError: pass
                state = store.get('computer_state', 'main') or {'id': 'main'}
                state.update(active=False, action='cleared', updated=time.time())
                store.put('computer_state', state)
                store.audit('computer.start', 'owner')
                return self.send_json({'started': True, 'state': state})
            if path == '/api/backup':
                return self.send_json(backup.create(store))
            if path == '/api/backup-delete':
                return self.send_json(backup.delete(store, d.get('name')))
            if path == '/api/restore':
                with engine.lock:
                    if engine.active or any(run.get('status') in ('queued', 'running', 'waiting')
                                            for run in store.active_runs()):
                        raise ValueError('Stop active runs before restoring a backup.')
                    archive = store.directory / 'backups' / _safe_name(d.get('name', ''))
                    return self.send_json(backup.restore(store, archive, d.get('confirm')))
            if path == '/api/schedules':
                if d.get('delete'):
                    return self.send_json({'deleted': engine.delete_schedule(d['id'])})
                if d.get('workspace'): access.check(store, d['workspace'])
                job = {k: d.get(k, '') for k in ('name', 'prompt', 'bot_id', 'workspace', 'provider_id', 'mode')}
                job.update(id=d.get('id') or uid(), enabled=bool(d.get('enabled', True)), next_run=float(d['next_run']),
                           interval_minutes=float(d.get('interval_minutes', 0)))
                weekdays = d.get('weekdays', [])
                if weekdays is None: weekdays = []
                if not isinstance(weekdays, list) or any(type(x) is not int or not 0 <= x <= 6 for x in weekdays):
                    raise ValueError('Weekdays must be numbers from 0 (Monday) to 6 (Sunday).')
                job['weekdays'] = sorted(set(weekdays))
                if not job['prompt'].strip(): raise ValueError('Enter the scheduled task.')
                job['bot_id'] = job.get('bot_id') or 'floyd'
                with engine.lock:
                    if not store.get('bots', job['bot_id']): raise ValueError('Choose a bot that exists.')
                    saved = store.put('schedules', job)
                return self.send_json(saved)
            return self.send_json({'error': 'Not found'}, 404)

        def diagnostics(self):
            data = {'app': 'FLOYDBOT', 'version': VERSION, 'pid': os.getpid(),
                    'scheduler_last_tick': engine.scheduler_last_tick, 'active_runs': len(engine.active),
                    'stats': store.stats(), 'computer_active': dict(engine.computer_active),
                    'providers': [{k: p.get(k) for k in ('id', 'name', 'kind', 'base_url', 'has_key', 'catalog_error')}
                                  for p in store.all('providers')],
                    'disk_free': shutil.disk_usage(store.directory).free}
            try:
                from . import native
                data['native'] = native.status()
            except Exception as error:
                data['native'] = {'available': False, 'error': str(error)}
            return data

    return Handler


def make_server(port, directory):
    """One profile in one folder, no sign-in. The platform server below is the multi-user entry."""
    store = Store(directory)
    engine = boot_engine(store)
    server = WorkspaceServer(('127.0.0.1', port), make_profile_handler(store, engine))
    server.daemon_threads = True
    server.store, server.engine = store, engine
    server.browser_origins = browser_origins(server.server_port)
    return server


# ------------------------------------------------------------------ platform
class ProfileRuntime:
    def __init__(self, user_id, profile_id, store, engine, handler, thread):
        self.user_id, self.profile_id = user_id, profile_id
        self.store, self.engine, self.handler, self.thread = store, engine, handler, thread


class Platform:
    """The Instance plus a Store, Engine and scheduler thread for every profile.

    Every profile is opened at start and when it is added, so each user's scheduled
    bots run whoever is signed in.
    """

    def __init__(self, root):
        self.instance = Instance(root)
        self.lock = threading.RLock()
        self.runtimes = {}
        try:
            for user in self.instance.list_users():
                for profile in user['profiles']: self.open(user['id'], profile['id'])
        except Exception:
            self.close()
            raise

    def open(self, user_id, profile_id):
        with self.lock:
            key = (user_id, profile_id)
            if key in self.runtimes: return self.runtimes[key]
            store = Store(self.instance.profile_dir(user_id, profile_id), instance=self.instance, user_id=user_id)
            try:
                store.peers = self.stores
                engine = boot_engine(store)
            except Exception:
                store.close()
                raise
            thread = threading.Thread(target=engine.scheduler, name='scheduler-%s-%s' % key, daemon=True)
            thread.start()
            self.runtimes[key] = ProfileRuntime(user_id, profile_id, store, engine, make_profile_handler(store, engine), thread)
            return self.runtimes[key]

    def runtime(self, user_id, profile_id):
        return self.runtimes.get((user_id, profile_id))

    def stores(self):
        with self.lock:
            return [runtime.store for runtime in self.runtimes.values()]

    def create_user(self, name, passcode=None, first_profile='Main', first_only=False):
        with self.lock:
            user = self.instance.create_user(name, passcode, first_profile, first_only=first_only)
            for profile in user['profiles']: self.open(user['id'], profile['id'])
            return user

    def add_profile(self, user_id, name):
        with self.lock:
            profile = self.instance.add_profile(user_id, name)
            self.open(user_id, profile['id'])
            return profile

    def shutdown(self, timeout=15):
        """Stop every profile's runs and scheduler, close managed clients, wait briefly for workers."""
        runtimes = list(self.runtimes.values())
        for runtime in runtimes: runtime.engine.shutdown.set()
        for runtime in runtimes: runtime.engine.stop_all()
        local_models.shutdown()
        mcp_connections.shutdown()
        deadline = time.monotonic() + max(0, float(timeout))
        while any(runtime.engine.active for runtime in runtimes) and time.monotonic() < deadline:
            time.sleep(.05)
        for runtime in runtimes: runtime.thread.join(max(0, deadline - time.monotonic()))

    def close(self):
        """Close every store and the instance, once nothing can use them (call after shutdown)."""
        with self.lock:
            runtimes = list(self.runtimes.values())
            for runtime in runtimes: runtime.engine.shutdown.set()
            for runtime in runtimes: runtime.thread.join(2)
            for runtime in runtimes: runtime.store.close()
            self.instance.close()


def session_cookie(token):
    return '%s=%s; HttpOnly; SameSite=Strict; Path=/; Max-Age=%d' % (SESSION_COOKIE, token, SESSION_SECONDS if token else 0)


class PlatformHandler(Responder):
    """Signs a browser in to one profile, then hands the request to that profile's own handler."""

    def do_GET(self): self.route('GET')
    def do_POST(self): self.route('POST')
    def do_DELETE(self): self.route('DELETE')

    @property
    def platform(self):
        return self.server.platform

    def read_token(self):
        cookies = http.cookies.SimpleCookie()
        try: cookies.load(self.headers.get('Cookie', ''))
        except http.cookies.CookieError: return None
        morsel = cookies.get(SESSION_COOKIE)
        return morsel.value if morsel else None

    def session(self, auto=True):
        """The signed-in {user_id, profile_id}, or None. A lone user without a passcode is signed in here."""
        instance = self.platform.instance
        info = instance.verify_session(self.read_token())
        if info and self.platform.runtime(info['user_id'], info['profile_id']): return info
        sole = instance.sole_profile() if auto else None
        if not sole: return None
        self.set_cookies.append(session_cookie(instance.open_session(*sole, trusted=True)))
        return {'user_id': sole[0], 'profile_id': sole[1]}

    def stale_page(self, info):
        """True when the page names the profile it loaded and the shared session cookie is on another one now.

        Every tab of a browser shares one cookie, so switching in one tab changes where the other tabs'
        requests go. A page that sends nothing (curl, older pages) is not held to anything.
        """
        claimed = self.headers.get('X-FloydBot-Profile')
        return bool(claimed) and claimed != '%s/%s' % (info['user_id'], info['profile_id'])

    def refuse_stale_page(self, body_unread=True):
        if body_unread and int(self.headers.get('Content-Length') or 0): self.close_connection = True
        self.send_json({'error': 'profile_changed'}, 409)

    def route(self, method):
        self.set_cookies = []
        if not browser_host_allowed(self.headers, self.server.browser_origins):
            self.close_connection = True
            return self.send_json({'error': 'Open FloydBot from its own address.'}, 403)
        parsed = urllib.parse.urlsplit(self.path)
        path = parsed.path
        try:
            if path == '/api/instance' or path.startswith('/api/instance/'):
                return self.instance_api(method, path)
            if method == 'GET':
                if path == '/api/health': return self.health()
                # The sign-in redirect from a provider is cross-site, so a Strict cookie never arrives with it.
                if path == '/api/mcp-oauth-callback': return self.send_oauth_return(urllib.parse.parse_qs(parsed.query))
                if not path.startswith(('/api/', '/media/', '/backgrounds/')): return self.send_web_file(path)
            info = self.session()
            runtime = info and self.platform.runtime(info['user_id'], info['profile_id'])
            if runtime and self.stale_page(info): return self.refuse_stale_page()
            if not runtime or method == 'DELETE':
                if int(self.headers.get('Content-Length') or 0): self.close_connection = True  # body left unread
                if runtime: return self.send_json({'error': 'Not found'}, 404)
                return self.signed_out()
            target = runtime.handler.__new__(runtime.handler)
            target.__dict__.update(self.__dict__)
            target._headers_buffer = []   # never share the front handler's list: stale headers would be sent again on a kept-alive connection
            try: getattr(target, 'do_' + method)()
            finally: self.close_connection = target.close_connection
        except (BrokenPipeError, ConnectionResetError): pass
        except Exception as error: self.fail(error)

    def fail(self, error):
        code = (403 if isinstance(error, AccessDenied) else 404 if isinstance(error, NotFound)
                else 429 if isinstance(error, Throttled) else 400)
        self.send_json({'error': str(error)}, code)

    def signed_out(self):
        self.send_json({'error': 'signed_out', 'onboarding_needed': not self.platform.instance.has_users()}, 401)

    def health(self):
        runtimes = list(self.platform.runtimes.values())
        ticks = [runtime.engine.scheduler_last_tick for runtime in runtimes]
        self.send_json({'app': 'FLOYDBOT', 'version': VERSION, 'status': 'running', 'pid': os.getpid(),
                        'profiles': len(runtimes),
                        'scheduler_last_tick': None if not ticks or None in ticks else min(ticks),
                        'active_runs': sum(len(runtime.engine.active) for runtime in runtimes),
                        'autonomous_bots': sum(bool(job.get('enabled')) for runtime in runtimes
                                               for job in runtime.store.all('heartbeats'))})

    def instance_api(self, method, path):
        parts = [part for part in path[len('/api/instance'):].split('/') if part]
        body = {}
        if method != 'GET':
            if not browser_request_allowed(self.headers, self.server.browser_origins):
                self.close_connection = True
                return self.send_json({'error': 'Open FloydBot and try this action from its own page.'}, 403)
            length = int(self.headers.get('Content-Length') or 0)
            if length > 65536:
                self.close_connection = True
                return self.send_json({'error': 'This request is too large.'}, 413)
            body = json.loads((self.rfile.read(length) if length else b'') or b'{}')
            if not isinstance(body, dict): raise ValueError('Send a JSON object.')
        instance = self.platform.instance
        if method == 'GET' and parts in ([], ['state']):
            info = self.session()
            return self.send_json({'onboarding_needed': not instance.has_users(), 'users': instance.list_users(), 'session': info})
        if method == 'POST' and parts == ['users']:
            # Without a session of an existing user, only the very first user may be created (first run).
            # A lone user's automatic sign-in does not count: the caller must actually hold the session cookie.
            signed_in = bool(self.session(auto=False))
            try:
                user = self.platform.create_user(body.get('name'), body.get('passcode'), body.get('profile') or 'Main',
                                                 first_only=not signed_in)
            except SignInRequired:
                return self.signed_out()
            return self.send_json(user)
        if method == 'POST' and len(parts) == 3 and parts[0] == 'users' and parts[2] == 'profiles':
            user = instance.get_user(parts[1])
            if user['has_passcode']:
                info = self.session(auto=False)
                if not (info and info['user_id'] == user['id']) and not instance.verify_passcode(user['id'], body.get('passcode')):
                    raise AccessDenied('This user has a passcode. Enter it, or sign in as this user, to add a profile.')
            profile = self.platform.add_profile(user['id'], body.get('name'))
            return self.send_json({**profile, 'user': instance.get_user(user['id'])})
        if method == 'POST' and parts == ['session']:
            user_id, current = str(body.get('user_id') or ''), self.session(auto=False)
            token = instance.open_session(user_id, body.get('profile_id'), body.get('passcode'),
                                          trusted=bool(current and current['user_id'] == user_id))
            instance.close_session(self.read_token())
            self.set_cookies.append(session_cookie(token))
            return self.send_json({'session': instance.verify_session(token)})
        if method == 'DELETE' and parts == ['session']:
            instance.close_session(self.read_token())
            self.set_cookies.append(session_cookie(''))
            return self.send_json({'session': None})
        if parts == ['tailscale'] and method in ('GET', 'POST'):
            if not self.session(): return self.signed_out()
            port = self.server.server_port
            try: state = tailscale.enable(port, body.get('https_port')) if method == 'POST' else tailscale.status(port)
            except tailscale.TailscaleError as error:
                return self.send_json({'error': str(error), 'url': error.url}, 400)
            # A route made now, or by someone else since start, must be accepted as this instance's own address.
            routes = {('https', route['host'], route['port']) for route in state['routes']}
            if not routes <= self.server.browser_origins: self.server.browser_origins = self.server.browser_origins | routes
            return self.send_json(state)
        if parts == ['sharing'] and method in ('GET', 'POST'):
            info = self.session()
            if not info: return self.signed_out()
            if self.stale_page(info): return self.refuse_stale_page(body_unread=False)
            if method == 'POST':
                if 'share_all' in body: instance.set_share_all(info['user_id'], body['share_all'] is True)
                if body.get('connection_id'):
                    instance.connection_share(info['user_id'], body['connection_id'], body.get('shared_with', []))
            return self.send_json(instance.sharing(info['user_id']))
        return self.send_json({'error': 'Not found'}, 404)


def make_platform_server(port, data_root):
    """Many users, each with profiles, one folder of data per profile. Refuses an old single-profile root."""
    platform = Platform(data_root)
    try:
        server = WorkspaceServer(('127.0.0.1', port), PlatformHandler)
    except Exception:
        platform.close()
        raise
    server.daemon_threads = True
    server.platform = platform
    server.browser_origins = browser_origins(server.server_port)
    return server


def shutdown_server(server, timeout=15):
    """Stop runs, close managed clients and wait briefly for their workers."""
    platform = getattr(server, 'platform', None)
    if platform:
        platform.shutdown(timeout)
        server.server_close()
        platform.close()
        return
    engine = server.engine
    engine.shutdown.set()
    engine.stop_all()
    local_models.shutdown()
    mcp_connections.shutdown()
    deadline = time.monotonic() + max(0, float(timeout))
    while engine.active and time.monotonic() < deadline:
        time.sleep(.05)
    server.server_close()


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--port', type=int, default=8815)
    parser.add_argument('--data-dir', default=os.environ.get('FLOYDBOT_DATA') or str(REPO / 'data'),
                        help='The data root: instance/ and users/<user>/profiles/<profile>/ live under it.')
    parser.add_argument('--log-dir', default=None, help='Where the service logs live (default: the data directory).')
    parser.add_argument('--create-profile', metavar='USER/PROFILE',
                        help='Create this user and/or profile if missing, then exit (headless installs).')
    args = parser.parse_args()
    try:
        if args.create_profile:
            user, _, profile = args.create_profile.partition('/')
            instance = Instance(args.data_dir)
            try: user_id, profile_id, created = instance.ensure_profile(user, profile)
            except ValueError as error: sys.exit('--create-profile needs USER/PROFILE: %s' % error)
            finally: instance.close()
            print('%s %s/%s' % ('Created' if created else 'Already exists:', user_id, profile_id), flush=True)
            return
        rotate_logs(args.log_dir or args.data_dir)
        server = make_platform_server(args.port, args.data_dir)
    except LegacyDataRoot as error:
        print(error, file=sys.stderr)
        sys.exit(2)
    print(f'FLOYDBOT http://127.0.0.1:{server.server_port}', flush=True)
    def terminate(signum, frame): raise KeyboardInterrupt
    signal.signal(signal.SIGTERM, terminate)
    try: server.serve_forever()
    except KeyboardInterrupt: pass
    finally:
        shutdown_server(server)


if __name__ == '__main__': main()
