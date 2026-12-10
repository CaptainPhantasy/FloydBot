"""Find local services and model files; import selected weights through one Ollama client."""
import concurrent.futures
import json
import os
import re
import shutil
import subprocess
import tempfile
import threading
import time
import urllib.parse
from pathlib import Path
from . import access, providers
from .store import uid

_active = {}
_lock = threading.Lock()


def find(path='', store=None):
    """Local services and model files. With a `store`, only places that profile may read are searched or reported."""
    roots = [Path.home()/'.ollama/models', Path.home()/'.cache/lm-studio/models',
             Path.home()/'.lmstudio/models', Path.home()/'.cache/huggingface/hub',
             Path('/Volumes/SanDisk1Tb/Model_Data')]
    result = {'folders': [str(p) for p in roots if p.is_dir()], 'files': [], 'services': [], 'errors': []}
    if path:
        if store is not None: access.check(store, path)
        selected = Path(path).expanduser().absolute()
        root = selected.resolve(strict=True)
        result['path'] = str(root)
        if not root.exists(): raise ValueError('Model folder was not found: ' + str(root))
        def add(p):
            if p.suffix.lower() == '.gguf':
                result['files'].append({'path': str(p), 'name': p.stem, 'format': 'GGUF', 'bytes': p.stat().st_size})
        if root.is_file(): add(selected)
        else:
            def error(e): result['errors'].append(str(e))
            for folder, dirs, names in os.walk(root, onerror=error, followlinks=False):
                p = Path(folder)
                if store is not None:   # a search that starts above the data root must not walk into it
                    dirs[:] = [d for d in dirs if access.allowed(store, p / d)]
                    names = [n for n in names if access.allowed(store, p / n)]
                for name in names:
                    if name.lower().endswith('.gguf'):
                        try: add(p/name)
                        except OSError as e: error(e)
                if 'config.json' in names and any(n.endswith('.safetensors') for n in names):
                    result['files'].append({'path': str(p), 'name': p.name, 'format': 'Safetensors folder', 'bytes': None})
        return result
    candidates = [('Ollama', 'ollama', 'http://127.0.0.1:11434'),
                  ('LM Studio', 'openai', 'http://127.0.0.1:1234/v1'),
                  ('Local OpenAI API', 'openai', 'http://127.0.0.1:8080/v1')]
    def probe(c):
        name, kind, url = c
        try:
            found = providers.models({'kind': kind, 'base_url': url}, timeout=2)
            return {'name': name, 'kind': kind, 'base_url': url, 'models': found}
        except Exception as e:
            return {'name': name, 'base_url': url, 'error': str(e)}
    with concurrent.futures.ThreadPoolExecutor(max_workers=3) as pool:
        for service in pool.map(probe, candidates):
            if 'error' in service: result['errors'].append(service['name'] + ': ' + service['error'])
            else: result['services'].append(service)
    return result


def start(store, data):
    if data.get('path'): access.check(store, data['path'])
    profile = store.get('providers', data.get('provider_id'))
    if not profile or profile['kind'] != 'ollama': raise ValueError('Choose an Ollama connection for the import.')
    source = Path(data['path']).expanduser().absolute()
    if not source.exists(): raise ValueError('Model file was not found: ' + str(source))
    name = str(data.get('name', '')).strip()
    if not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9._:/-]*', name): raise ValueError('Enter a model name using letters, numbers, dots, dashes or a tag.')
    executable = shutil.which('ollama')
    if not executable: raise ValueError('Install Ollama on this Mac to import model files.')
    if source.is_dir():
        if not (source/'config.json').is_file() or not list(source.glob('*.safetensors')):
            raise ValueError('Choose a folder containing config.json and Safetensors weights.')
    elif source.suffix.lower() != '.gguf':
        raise ValueError('Choose a GGUF file or a Safetensors model folder.')
    job = {'id': uid(), 'provider_id': profile['id'], 'name': name, 'path': str(source),
           'base_url': profile.get('base_url', ''), 'status': 'running',
           'started': time.time(), 'output': ''}
    cancel = threading.Event()
    with _lock: _active[job['id']] = cancel
    store.put('model_imports', job)
    def work():
        proc = None
        done = threading.Event()
        try:
            with tempfile.TemporaryDirectory(prefix='floydbot-import-') as folder:
                modelfile = Path(folder)/'Modelfile'
                modelfile.write_text('FROM ' + json.dumps(str(source)) + '\n')
                proc = subprocess.Popen([executable, 'create', name, '-f', str(modelfile)],
                    env={**os.environ, 'OLLAMA_HOST': profile['base_url']},
                    stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
                def watch():
                    while not done.wait(.1):
                        if cancel.is_set():
                            proc.terminate()
                            try: proc.wait(timeout=3)
                            except subprocess.TimeoutExpired: proc.kill()
                            return
                threading.Thread(target=watch, daemon=True).start()
                for line in proc.stdout:
                    job['output'] = (job['output'] + re.sub(r'\x1b\[[0-?]*[ -/]*[@-~]', '', line))[-20000:]
                    store.put('model_imports', job)
                code = proc.wait()
                if cancel.is_set(): job['status'] = 'cancelled'
                elif code: raise ValueError('Ollama import failed: ' + job['output'][-3000:])
                else:
                    saved = providers.sync(store, profile['id'], force=True)
                    if name not in providers.saved_models(saved) and name+':latest' not in providers.saved_models(saved):
                        raise ValueError('Ollama finished but did not list the imported model. Refresh this connection to check its catalog.')
                    job['status'] = 'complete'
        except Exception as e:
            job.update(status='error', error=str(e))
        finally:
            done.set()
            if proc and proc.stdout: proc.stdout.close()
            job['finished'] = time.time()
            store.put('model_imports', job)
            with _lock: _active.pop(job['id'], None)
    threading.Thread(target=work, daemon=True).start()
    return job


def _endpoint(profile):
    url = urllib.parse.urlsplit(str(profile.get('base_url') or '').strip())
    scheme = url.scheme.lower()
    port = url.port if url.port is not None else (443 if scheme == 'https' else 80)
    return scheme, (url.hostname or '').lower(), port


def uninstall(store, identity, confirm=False):
    """Report, then remove, a model this app imported into Ollama."""
    job = store.get('model_imports', identity)
    if not job: raise ValueError('Import not found.')
    with _lock:
        if identity in _active or job.get('status') == 'running':
            raise ValueError('Stop the import before uninstalling the model.')
    provider = store.get('providers', job.get('provider_id', ''))
    if not provider: raise ValueError('The provider for this import no longer exists.')
    if provider.get('kind') != 'ollama':
        raise ValueError('Only models imported into Ollama can be uninstalled here.')
    name = str(job.get('name') or '')
    if not name: raise ValueError('This import has no model name.')
    base_name = name[:-7] if name.endswith(':latest') else name
    variants = {base_name, base_name + ':latest'}
    settings = store.get('settings', 'main') or {}
    profiles = {item['id']: item for item in store.all('providers') if item.get('kind') == 'ollama'}
    import_url = str(job.get('base_url') or provider.get('base_url') or '')
    endpoint = _endpoint({'base_url': import_url})
    matching = {item_id: item for item_id, item in profiles.items() if _endpoint(item) == endpoint}

    def selects(record):
        provider_id = record.get('provider_id')
        if provider_id not in matching: return False
        model = record.get('model') or matching[provider_id].get('model') or ''
        return base_name_of(model) in variants

    def base_name_of(value):
        value = str(value or '')
        return value[:-7] if value.endswith(':latest') else value

    bots = [bot.get('name', '') for bot in store.all('bots') if selects(bot)]
    chats = [chat.get('title', '') for chat in store.all('chats') if selects(chat)]
    schedules = [schedule.get('name', '') for schedule in store.all('schedules') if selects(schedule)]
    default = selects({'provider_id': settings.get('provider_id'),
                       'model': settings.get('model')})
    active = [run for run in store.active_runs()
              if run.get('provider_id') in matching or run.get('provider_id') == provider['id']]
    active = [run for run in active
              if base_name_of(run.get('model')
                              or (matching.get(run['provider_id']) or provider).get('model')) in variants]
    blockers = {'bots': bots, 'chats': chats, 'schedules': schedules, 'default': default,
                'active_runs': len(active)}
    plan = {'confirm': bool(confirm), 'model': name, 'provider': provider.get('name', ''),
            'blockers': blockers}
    if not confirm: return plan
    if any((bots, chats, schedules, default, active)):
        parts = [label for label, values in (('bots', bots), ('chats', chats), ('schedules', schedules)) if values]
        detail = ', '.join(parts + (['your default model'] if default else [])
                           + ([str(len(active)) + ' active run(s)'] if active else []))
        raise ValueError('This model is still selected by ' + detail + '. Choose another model first.')
    executable = shutil.which('ollama')
    if not executable: raise ValueError('Install Ollama on this Mac to uninstall model files.')
    result = subprocess.run([executable, 'rm', name], capture_output=True, text=True, timeout=300,
                            env={**os.environ, 'OLLAMA_HOST': import_url})
    if result.returncode:
        raise ValueError('Ollama could not remove the model: ' + (result.stderr or result.stdout or 'no detail')[-1000:])
    with store.lock:
        for profile_id in matching:
            current = store.get('providers', profile_id)
            if not current: continue
            current['models'] = [model for model in providers.saved_models(current)
                                 if base_name_of(model) not in variants]
            if base_name_of(current.get('model')) in variants: current['model'] = ''
            store.put('providers', current)
    try: providers.sync(store, provider['id'], force=True)
    except Exception: pass
    store.delete_document('model_imports', identity)
    store.audit('model.uninstall', name, detail={'provider_id': provider['id']})
    return {**plan, 'uninstalled': name}


def recover(store):
    """Mark imports interrupted by a previous process so they never show as forever running."""
    changed = 0
    for job in store.all('model_imports'):
        if job.get('status') == 'running':
            job.update(status='interrupted', finished=time.time(),
                       error='FLOYDBOT restarted while this import was running. Start the import again.')
            store.put('model_imports', job)
            changed += 1
    return changed


def delete(store, identity):
    with _lock:
        if identity in _active:
            raise ValueError('Stop the import before removing it.')
    if not store.get('model_imports', identity):
        raise ValueError('Import not found.')
    store.delete_document('model_imports', identity)
    store.audit('model-import.delete', identity)
    return {'deleted': identity}


def stop(identity):
    with _lock:
        cancel = _active.get(identity)
        if cancel: cancel.set()
    return {'id': identity, 'stopping': bool(cancel)}


def shutdown():
    with _lock:
        for cancel in _active.values(): cancel.set()
