"""Declarative tools with timeouts, output caps and artifact offload."""
import base64
import concurrent.futures
import json
import mimetypes
import os
import re
import signal
import subprocess
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass, field
from pathlib import Path

from . import access

MAX_INLINE = 64 * 1024
DEFAULT_TIMEOUT = 60


def tool(name, description, props, required):
    return {'type': 'function', 'function': {'name': name, 'description': description,
            'parameters': {'type': 'object', 'properties': props, 'required': required}}}


def confined(ctx, path):
    """The real path a tool may act on, relative to the run's workspace, or PathDenied (see access.py)."""
    return access.check(ctx.store, path, ctx.workspace)


def _truncate(text, limit=MAX_INLINE):
    text = str(text)
    if len(text.encode()) <= limit: return text, False
    # Prefer complete lines near the cap.
    encoded, out = 0, []
    for line in text.splitlines(True):
        size = len(line.encode())
        if encoded + size > limit: break
        out.append(line); encoded += size
    return ''.join(out), True


@dataclass
class ToolSpec:
    name: str
    description: str
    parameters: dict
    required: list = field(default_factory=list)
    handler: callable = None
    timeout: float = DEFAULT_TIMEOUT
    max_output: int = MAX_INLINE
    parallel_safe: bool = True
    side_effect: bool = False
    kind: str = 'builtin'

    def definition(self):
        return tool(self.name, self.description, self.parameters, self.required)


class ToolContext:
    def __init__(self, store, run=None, bot=None, chat=None, workspace='.', cancel=None):
        self.store, self.run, self.bot, self.chat = store, run or {}, bot or {}, chat or {}
        self.workspace = str(Path(workspace or '.').expanduser().resolve())
        self.cancel = cancel or threading.Event()
        self.timeout_event = threading.Event()
        self.artifact_count = 0

    def register(self, path, kind='file', title='', mime='', run=None, chat=None, bot=None):
        if not path: return None
        mime = mime or mimetypes.guess_type(str(path))[0] or 'application/octet-stream'
        try:
            return self.store.artifact(run_id=(run or self.run).get('id', ''),
                                       chat_id=(chat or self.chat).get('id', ''),
                                       bot_id=(bot or self.bot).get('id', ''),
                                       path=str(path), mime=mime, kind=kind, title=title)
        except Exception:
            return None

    def offload(self, text, kind='tool-output', title='Tool output'):
        self.artifact_count += 1
        folder = self.store.directory / 'artifacts' / (self.run.get('id') or 'shared')
        folder.mkdir(parents=True, exist_ok=True, mode=0o700)
        path = folder / ('%s-%s.txt' % (re.sub(r'[^a-zA-Z0-9_.-]', '-', kind), self.artifact_count))
        path.write_text(str(text))
        os.chmod(path, 0o600)
        record = self.register(path, kind='text', title=title, mime='text/plain')
        return record, str(path)


def _result(ok, output='', error='', kind='result', retryable=False, outcome_unknown=False,
            artifact=None, truncated=False):
    return {'ok': bool(ok), 'output': output or '', 'error': error or '', 'kind': kind,
            'retryable': bool(retryable), 'outcome_unknown': bool(outcome_unknown),
            'artifact_id': (artifact or {}).get('id', ''),
            'artifact_path': (artifact or {}).get('path', ''),
            'truncated': bool(truncated)}


def tool_content(result):
    if result.get('ok'):
        text = result.get('output', '')
        if result.get('artifact_path') and result.get('truncated'):
            text += '\n\n[Full result saved to ' + result['artifact_path'] + ']'
        if result.get('truncated'): text += '\n[Output was truncated]'
        return text or 'Completed.'
    text = 'Tool error'
    if result.get('kind'): text += ' (' + str(result['kind']) + ')'
    text += ': ' + (result.get('error') or 'The tool did not complete.')
    if result.get('outcome_unknown'):
        text += ' The outcome is unknown; inspect the current state before retrying.'
    if result.get('retryable'): text += ' This error may be retryable.'
    return text


# ------------------------------------------------------------------ handlers
def _list_files(ctx, args):
    p = confined(ctx, args['path'])
    if not p.is_dir(): raise ValueError('Not a folder: ' + str(p))
    entries = []
    for child in sorted(p.iterdir(), key=lambda x: (not x.is_dir(), x.name.lower())):
        if not access.allowed(ctx.store, child): continue
        if len(entries) >= 2000: break
        try: size = child.stat().st_size if child.is_file() else None
        except OSError: size = None
        entries.append(('📁 ' if child.is_dir() else '📄 ') + child.name + (('/' if child.is_dir() else '') +
                        ('' if size is None else ' · ' + str(size) + ' bytes')))
    return '\n'.join(entries) or 'This folder is empty.'


def _read_file(ctx, args):
    p = confined(ctx, args['path'])
    if not p.is_file(): raise ValueError('File not found: ' + str(p))
    size = p.stat().st_size
    if size > 2 * 1024 * 1024: raise ValueError('File is larger than the 2 MB text limit: ' + str(p))
    data = p.read_bytes()
    if b'\x00' in data[:8192]: raise ValueError('This is a binary file. Use the Files view to preview or download it.')
    return data.decode('utf-8', errors='replace')


def _write_file(ctx, args):
    p = confined(ctx, args['path'])
    content = str(args.get('content', ''))
    if len(content.encode()) > 10 * 1024 * 1024: raise ValueError('Refusing to write more than 10 MB in one tool call.')
    p.parent.mkdir(parents=True, exist_ok=True)
    backup = None
    if p.exists():
        versions = ctx.store.directory / 'versions' / (ctx.run.get('id') or 'shared')
        versions.mkdir(parents=True, exist_ok=True, mode=0o700)
        backup = versions / (p.name + '.' + str(time.time_ns()))
        backup.write_bytes(p.read_bytes())
        os.chmod(backup, 0o600)
        ctx.store.version_add(str(p), str(backup), ctx.run.get('id', ''), p.stat().st_size)
    p.write_text(content)
    ctx.store.audit('file.write', str(p), detail={'bytes': p.stat().st_size})
    artifact = ctx.register(p, kind='file')
    return {'written': str(p), 'bytes': p.stat().st_size, 'backup': str(backup) if backup else None,
            'artifact_id': (artifact or {}).get('id', '')}


def _shell():
    """zsh on macOS, as before; the first POSIX shell present elsewhere (inference runs Linux)."""
    for candidate in ('/bin/zsh', '/bin/bash', '/bin/sh'):
        if os.path.exists(candidate): return candidate
    return None


def _run_command(ctx, args):
    command = str(args.get('command', ''))
    if not command.strip(): raise ValueError('Enter a command.')
    from . import outbound
    outbound.refuse_send_command(ctx.store.get('settings', 'main') or {}, command)
    timeout = float(args.get('timeout') or 120)
    timeout = max(1.0, min(timeout, 600.0))
    p = subprocess.Popen(command, shell=True, executable=_shell(), cwd=ctx.workspace,
                         stdout=subprocess.PIPE, stderr=subprocess.STDOUT, start_new_session=True)
    started = time.monotonic()
    chunks, total = [], 0
    truncated = False
    while True:
        try:
            output, _ = p.communicate(timeout=.2)
            if output:
                total += len(output)
                chunks.append(output)
            break
        except subprocess.TimeoutExpired:
            if ctx.cancel.is_set() or ctx.timeout_event.is_set():
                try: os.killpg(p.pid, signal.SIGTERM)
                except ProcessLookupError: pass
                try: p.communicate(timeout=3)
                except subprocess.TimeoutExpired:
                    try: os.killpg(p.pid, signal.SIGKILL)
                    except ProcessLookupError: pass
                    p.communicate()
                if ctx.timeout_event.is_set():
                    return {'exit_code': None, 'output': b''.join(chunks).decode(errors='replace'),
                            'timed_out': True}
                return {'exit_code': None, 'output': b''.join(chunks).decode(errors='replace'), 'stopped': True}
            if time.monotonic() - started > timeout:
                ctx.timeout_event.set()
                continue
            # Keep the child's output bounded while it runs.
            if total > 512 * 1024:
                truncated = True
                try: os.killpg(p.pid, signal.SIGTERM)
                except ProcessLookupError: pass
    text = b''.join(chunks).decode(errors='replace')
    if len(text) > 200 * 1024: text, truncated = _truncate(text, 200 * 1024)
    ctx.store.audit('command.run', command[:1000], detail={'exit_code': p.returncode, 'truncated': truncated})
    return {'exit_code': p.returncode, 'output': text, 'truncated': truncated}


def _fetch_url(ctx, args):
    url = str(args.get('url', '')).strip()
    parsed = urllib.parse.urlsplit(url)
    if parsed.scheme not in ('http', 'https') or not parsed.hostname:
        raise ValueError('Enter a complete http:// or https:// address.')
    request = urllib.request.Request(url, headers={'User-Agent': 'FLOYDBOT/1.0'})
    with urllib.request.urlopen(request, timeout=60) as response:
        data = response.read(2 * 1024 * 1024 + 1)
        content_type = response.headers.get('Content-Type', '')
    truncated = len(data) > 2 * 1024 * 1024
    data = data[:2 * 1024 * 1024]
    if 'text' in content_type or 'json' in content_type or 'xml' in content_type or not content_type:
        text = data.decode('utf-8', errors='replace')
    else:
        raise ValueError('The address returned ' + (content_type or 'binary data') + ', not text.')
    if truncated: text += '\n[Response truncated at 2 MB]'
    return text


def _search_files(ctx, args):
    pattern = str(args.get('pattern', '') or '')
    root = confined(ctx, args.get('path', '.') or '.')
    if not pattern: raise ValueError('Enter a file-name pattern.')
    found = []
    for p in root.rglob(pattern):
        # A search that starts above the data root walks into it: only what the policy allows is reported.
        if not access.allowed(ctx.store, p): continue
        found.append(str(p.relative_to(root)) if p.is_relative_to(root) else str(p))
        if len(found) >= 500: break
    return '\n'.join(found) or 'No matching files.'


def _remember(ctx, args):
    text = str(args.get('text', '')).strip()
    memory = ctx.store.memory_add(ctx.bot.get('id', ''), text, scope=str(args.get('scope') or 'bot'),
                                  source_type='run', source_id=ctx.run.get('id', ''), status='proposed')
    return 'Saved for owner review: ' + memory['text']


def _recall(ctx, args):
    found = ctx.store.search_memories(str(args.get('query', '')), ctx.bot.get('id', ''), limit=8)
    if not found: return 'No matching memories.'
    return '\n'.join('- ' + m['text'] + ' (source: ' + m['source_type'] + ')' for m in found)


def _forget(ctx, args):
    identity = str(args.get('id', '')).strip()
    if not identity: raise ValueError('Choose a memory id to forget.')
    ctx.store.memory_delete(identity)
    return 'Memory removed.'


def _create_task(ctx, args):
    task = ctx.store.task_add(str(args.get('title', '')), instructions=str(args.get('instructions', '')),
                              bot_id=ctx.bot.get('id', ''), assignee_id=str(args.get('assignee_id') or ''),
                              chat_id=ctx.chat.get('id', ''), run_id=ctx.run.get('id', ''),
                              dependencies=args.get('dependencies') or [], priority=int(args.get('priority') or 0),
                              budget=args.get('budget') or {})
    return json.dumps(task)


def _list_tasks(ctx, args):
    tasks = ctx.store.tasks(assignee_id=str(args.get('assignee_id') or ctx.bot.get('id', '')), limit=100)
    return json.dumps([{k: t[k] for k in ('id', 'title', 'status', 'assignee_id', 'created', 'result')} for t in tasks])


def _notify(ctx, args):
    title = str(args.get('title') or 'FLOYDBOT')
    body = str(args.get('body') or '')
    ctx.store.notify('agent', title, body, chat_id=ctx.chat.get('id', ''), run_id=ctx.run.get('id', ''))
    return 'Notification recorded.'


def _list_artifacts(ctx, args):
    found = ctx.store.artifacts(chat_id=ctx.chat.get('id', ''), limit=int(args.get('limit') or 50))
    return json.dumps([{k: a[k] for k in ('id', 'title', 'path', 'mime', 'kind', 'bytes', 'created')} for a in found])


BUILTIN_SPECS = [
    ToolSpec('list_files', 'List a directory on this computer. Relative paths use the chat workspace.',
             {'path': {'type': 'string'}}, ['path'], _list_files, parallel_safe=True),
    ToolSpec('read_file', 'Read a UTF-8 text file on this computer.', {'path': {'type': 'string'}}, ['path'],
             _read_file, parallel_safe=True),
    ToolSpec('write_file', 'Write a UTF-8 file; existing content is saved in FLOYDBOT version history.',
             {'path': {'type': 'string'}, 'content': {'type': 'string'}}, ['path', 'content'],
             _write_file, parallel_safe=False, side_effect=True),
    ToolSpec('run_command', 'Run a shell command in the workspace. Returns exit code and capped output.',
             {'command': {'type': 'string'}, 'timeout': {'type': 'number', 'description': 'Seconds; default 120, maximum 600.'}},
             ['command'], _run_command, timeout=605, parallel_safe=False, side_effect=True),
    ToolSpec('fetch_url', 'Retrieve a text web page or API using GET.', {'url': {'type': 'string'}}, ['url'],
             _fetch_url, parallel_safe=True),
    ToolSpec('search_files', 'Find files by name pattern under a folder.', {'pattern': {'type': 'string'}, 'path': {'type': 'string'}},
             ['pattern'], _search_files, parallel_safe=True),
    ToolSpec('remember', 'Save a durable fact about the owner or their work for later recall.',
             {'text': {'type': 'string'}, 'scope': {'type': 'string', 'enum': ['bot', 'team', 'global']}},
             ['text'], _remember, parallel_safe=False),
    ToolSpec('recall', 'Search durable memories for relevant facts.', {'query': {'type': 'string'}}, ['query'],
             _recall, parallel_safe=True),
    ToolSpec('forget', 'Remove one durable memory by id.', {'id': {'type': 'string'}}, ['id'],
             _forget, parallel_safe=False, side_effect=True),
    ToolSpec('create_task', 'Create a durable task the owner can track.', {
        'title': {'type': 'string'}, 'instructions': {'type': 'string'}, 'assignee_id': {'type': 'string'},
        'priority': {'type': 'number'}, 'dependencies': {'type': 'array', 'items': {'type': 'string'}},
        'budget': {'type': 'object'}}, ['title'], _create_task, parallel_safe=False),
    ToolSpec('list_tasks', 'List durable tasks for this bot or assignee.', {'assignee_id': {'type': 'string'}},
             [], _list_tasks, parallel_safe=True),
    ToolSpec('notify', 'Record an owner notification, shown in the notification center.',
             {'title': {'type': 'string'}, 'body': {'type': 'string'}}, ['title'], _notify, parallel_safe=False),
    ToolSpec('list_artifacts', 'List files and artifacts produced in this conversation.', {'limit': {'type': 'number'}},
             [], _list_artifacts, parallel_safe=True),
]
REGISTRY = {spec.name: spec for spec in BUILTIN_SPECS}


def definitions():
    return [spec.definition() for spec in BUILTIN_SPECS]


def spec_for(name):
    return REGISTRY.get(name)


def execute_registered(name, args, ctx):
    spec = REGISTRY.get(name)
    if not spec: return _result(False, error='Unknown tool: ' + str(name), kind='configuration')
    if not isinstance(args, dict): return _result(False, error='Tool arguments must be an object.', kind='validation')
    try:
        for key in spec.required:
            if key not in args: raise ValueError('Missing required argument: ' + key)
    except ValueError as error:
        return _result(False, error=str(error), kind='validation')
    pool = concurrent.futures.ThreadPoolExecutor(max_workers=1, thread_name_prefix='floydbot-tool')
    future = pool.submit(spec.handler, ctx, args)
    try:
        value = future.result(timeout=spec.timeout)
    except concurrent.futures.TimeoutError:
        ctx.timeout_event.set()
        return _result(False, error='The tool exceeded its %gs time limit.' % spec.timeout,
                       kind='timeout', outcome_unknown=spec.side_effect, retryable=not spec.side_effect)
    except access.PathDenied as error:
        return _result(False, error=str(error), kind='denied')
    except Exception as error:
        return _result(False, error=str(error), kind='tool-error', retryable=not spec.side_effect)
    finally:
        # A timed-out command may still be finishing; let its own handler observe
        # the stop event rather than blocking the run on shutdown.
        pool.shutdown(wait=False, cancel_futures=True)
    if isinstance(value, dict):
        if value.get('stopped'): return _result(False, error='Stopped by the owner.', kind='cancelled')
        if value.get('timed_out'):
            return _result(False, error='The command exceeded its time limit.', kind='timeout', outcome_unknown=True)
        text = value.get('output', json.dumps(value, ensure_ascii=False))
        if 'truncated' in value and value['truncated']: text += '\n[Output was truncated]'
    else:
        text = str(value)
    text, truncated = _truncate(text, spec.max_output)
    artifact = None
    if truncated:
        artifact, _ = ctx.offload(text, kind=name, title=name + ' output')
    if name == 'write_file' and isinstance(value, dict):
        # Preserve the legacy shape tests and the Files UI rely on.
        text = json.dumps(value, ensure_ascii=False)
        if value.get('artifact_id'): artifact = {'id': value['artifact_id'], 'path': value.get('written', '')}
    if name == 'run_command' and isinstance(value, dict):
        text = json.dumps(value, ensure_ascii=False)
    return _result(True, output=text, artifact=artifact, truncated=truncated)


# -------------------------------------------------------------- compatibility
def legacy_execute(name, args, workspace, cancel):
    """Old `agent.execute` contract used by tests and file-save endpoints."""
    store = _LegacyStore()
    ctx = ToolContext(store, workspace=workspace, cancel=cancel)
    result = execute_registered(name, args, ctx)
    if not result['ok']: raise ValueError(result['error'])
    if name in ('write_file', 'run_command') and result['output'].startswith('{'):
        return result['output']
    return result['output']


class _LegacyStore:
    """Tiny shim for callers that only use built-in file tools."""
    def __init__(self):
        import tempfile
        self.directory = Path(tempfile.mkdtemp(prefix='floydbot-tool-'))
    def artifact(self, **kwargs): return None
    def audit(self, *args, **kwargs): return None
    def version_add(self, *args, **kwargs): return None
