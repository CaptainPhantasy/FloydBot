"""Coding tools run as user-configured processes, never through a Cursor account."""
import json
import os
import shutil
import signal
import subprocess
import threading
from pathlib import Path

PRESETS = {
    'codex': {'label': 'Codex', 'command': 'codex', 'args': ['exec', '--json', '--skip-git-repo-check', '{prompt}']},
    'claude': {'label': 'Claude Code', 'command': 'claude', 'args': ['--print', '--output-format', 'stream-json', '--verbose', '{prompt}']},
    'custom': {'label': 'Custom command', 'command': '', 'args': ['{prompt}']},
    'builtin': {'label': 'FLOYDBOT built-in agent', 'command': '', 'args': []},
}


def inventory():
    return [{**v, 'command': shutil.which(v['command']) or v['command'], 'id': k, 'available': k == 'builtin' or bool(shutil.which(v['command']))}
            for k, v in PRESETS.items()]


def argv_for(config, prompt):
    command = config.get('command', '')
    found = shutil.which(command)
    if not found: raise ValueError(f'Coding command was not found: {command}. Set its full path in Settings.')
    args = config.get('args', ['{prompt}'])
    if not isinstance(args, list) or not all(isinstance(a, str) for a in args):
        raise ValueError('Coding arguments must be a JSON list of strings.')
    return [found] + [a.replace('{prompt}', prompt) for a in args]


def worktrees(store):
    """List isolated coding worktrees and their owning run state."""
    folder = (store.directory / 'worktrees').resolve()
    items = []
    if not folder.is_dir(): return items
    for path in folder.iterdir():
        if not path.is_dir(): continue
        run = store.get('runs', path.name) or {}
        size = 0
        for file in path.rglob('*'):
            if file.is_file():
                try: size += file.stat().st_size
                except OSError: pass
        items.append({'run_id': path.name, 'path': str(path), 'bytes': size,
                      'status': run.get('status', 'missing'), 'repo': run.get('workspace_original', ''),
                      'active': run.get('status') in ('queued', 'running', 'waiting')})
    return sorted(items, key=lambda item: item['run_id'])


def cleanup_worktrees(store, confirm=False):
    """Report, then remove worktrees whose runs are no longer active."""
    folder = (store.directory / 'worktrees').resolve()
    items = worktrees(store)
    removable = [item for item in items if not item['active']]
    plan = {'confirm': bool(confirm), 'worktrees': removable,
            'kept_active': len(items) - len(removable),
            'bytes': sum(item['bytes'] for item in removable)}
    if not confirm: return plan
    removed = []
    for item in removable:
        target = Path(item['path']).resolve()
        if target.parent != folder: continue
        repo = item.get('repo') or ''
        if repo and (Path(repo) / '.git').exists():
            subprocess.run(['git', '-C', repo, 'worktree', 'remove', '--force', str(target)],
                           capture_output=True, text=True, timeout=60)
            subprocess.run(['git', '-C', repo, 'worktree', 'prune'],
                           capture_output=True, text=True, timeout=60)
        if target.exists(): shutil.rmtree(target, ignore_errors=True)
        removed.append(item['run_id'])
    store.audit('coding-worktree.cleanup', str(folder), detail={'removed': removed})
    return {**plan, 'removed': removed}


def run(config, prompt, workspace, emit, cancelled):
    argv = argv_for(config, prompt)
    proc = subprocess.Popen(argv, cwd=workspace, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                            text=True, bufsize=1, start_new_session=True)
    done = threading.Event()
    def stop_watch():
        while not done.wait(.15):
            if cancelled.is_set():
                try: os.killpg(proc.pid, signal.SIGTERM)
                except ProcessLookupError: pass
                if not done.wait(3):
                    try: os.killpg(proc.pid, signal.SIGKILL)
                    except ProcessLookupError: pass
                return
    threading.Thread(target=stop_watch, daemon=True).start()
    collected = []
    try:
        for line in proc.stdout:
            text = line
            try:
                event = json.loads(line)
                if config.get('id') == 'codex':
                    item = event.get('item', {})
                    text = item.get('text') or item.get('aggregated_output') or ''
                    if event.get('type') == 'error': text = event.get('message', line)
                elif config.get('id') == 'claude':
                    text = ''.join(x.get('text', '') for x in event.get('message', {}).get('content', []) if isinstance(x, dict))
                    if event.get('type') == 'result' and not collected: text = event.get('result', '')
            except (ValueError, TypeError): pass
            if text:
                collected.append(text)
                emit('delta', {'text': text if text.endswith('\n') else text + '\n'})
        code = proc.wait()
    finally:
        done.set()
        proc.stdout.close()
    if cancelled.is_set(): return ''.join(collected), {'cancelled': True}
    if code: raise ValueError(f'{config.get("label", "Coding tool")} exited with code {code}. ' + ''.join(collected)[-2000:])
    return '\n'.join(collected) or 'Coding tool completed successfully.', {'exit_code': code}
