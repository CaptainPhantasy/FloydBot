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
from pathlib import Path
from . import providers
from .store import uid

_active = {}
_lock = threading.Lock()


def find(path=''):
    roots = [Path.home()/'.ollama/models', Path.home()/'.cache/lm-studio/models',
             Path.home()/'.lmstudio/models', Path.home()/'.cache/huggingface/hub',
             Path('/Volumes/SanDisk1Tb/Model_Data')]
    result = {'folders': [str(p) for p in roots if p.is_dir()], 'files': [], 'services': [], 'errors': []}
    if path:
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
           'status': 'running', 'started': time.time(), 'output': ''}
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
