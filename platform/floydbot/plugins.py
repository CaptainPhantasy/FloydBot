"""Launch public registry packages and standard MCP bundles."""
import hashlib
import json
import os
import re
import shutil
import stat
import sys
import subprocess
import tempfile
import urllib.request
import zipfile
from pathlib import Path
from . import access, mcp_connections


def runtime(name):
    path = shutil.which(name)
    if not path:
        for root in ('/opt/homebrew/bin', '/usr/local/bin', str(Path.home() / '.local/bin')):
            candidate = Path(root) / name
            if candidate.is_file() and os.access(candidate, os.X_OK): return str(candidate)
        raise ValueError(f'{name} is not installed on this Mac. Install the publisher’s required runtime, then connect again. Your existing connections are unchanged.')
    return path


def prepare_bundle(store, package):
    source = package['identifier']
    if not source.startswith(('https://', 'http://')): source = str(access.check(store, source))
    root = store.directory / 'plugins' / hashlib.sha256(source.encode()).hexdigest()[:24]
    root.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=root.parent) as temporary:
        archive = Path(temporary) / 'download.mcpb'
        if source.startswith(('https://', 'http://')):
            with urllib.request.urlopen(source, timeout=60) as incoming, archive.open('wb') as output:
                shutil.copyfileobj(incoming, output)
        else: shutil.copyfile(Path(source).expanduser(), archive)
        digest = hashlib.sha256(archive.read_bytes()).hexdigest()
        if package.get('fileSha256') and digest != package['fileSha256']:
            raise ValueError('The downloaded bundle differs from the publisher’s checksum. The previous working copy was kept.')
        extracted = Path(temporary) / 'unpacked'
        extracted.mkdir()
        with zipfile.ZipFile(archive) as bundle:
            links = []
            for item in bundle.infolist():
                target = (extracted / item.filename).resolve()
                if not target.is_relative_to(extracted): raise ValueError('The bundle contains an invalid file path.')
                if stat.S_ISLNK(item.external_attr >> 16):
                    link = bundle.read(item).decode()
                    if not (target.parent / link).resolve().is_relative_to(extracted): raise ValueError('The bundle contains a link outside its files.')
                    links.append((target, link)); continue
                bundle.extract(item, extracted)
                mode = (item.external_attr >> 16) & 0o777
                if mode: target.chmod(mode)
            for target, link in links:
                target.parent.mkdir(parents=True, exist_ok=True)
                target.symlink_to(link)
        manifest = json.loads((extracted / 'manifest.json').read_text())
        if not manifest.get('server'): raise ValueError('The bundle has no server configuration.')
        # Keep each downloaded revision separate; existing connections can
        # continue using their working revision during an update.
        destination = root / digest
        if not destination.exists(): shutil.move(str(extracted), destination)
    return {'directory': str(destination), 'manifest': manifest, 'sha256': digest}


def bundle_config(prepared, values):
    manifest, root = prepared['manifest'], Path(prepared['directory'])
    base = {'__dirname': str(root), 'HOME': str(Path.home()), 'DESKTOP': str(Path.home() / 'Desktop'),
            'DOCUMENTS': str(Path.home() / 'Documents'), 'DOWNLOADS': str(Path.home() / 'Downloads'),
            'pathSeparator': os.sep, '/': os.sep}
    for key, field in manifest.get('user_config', {}).items():
        value = values.get(key, field.get('default', ''))
        if field.get('multiple') and isinstance(value, str): value = [p for p in value.splitlines() if p]
        base['user_config.' + key] = value

    def expand(value):
        if not isinstance(value, str): return value
        exact = re.fullmatch(r'\$\{([^}]+)\}', value)
        if exact and isinstance(base.get(exact[1]), list): return [expand(v) for v in base[exact[1]]]
        def replace(match):
            if match[1] not in base: raise ValueError('Enter the bundle setting: ' + match[1])
            v = base[match[1]]
            return str(v).lower() if isinstance(v, bool) else str(v)
        return re.sub(r'\$\{([^}]+)\}', replace, value)

    server = manifest['server']
    config = dict(server.get('mcp_config') or {})
    override = config.pop('platform_overrides', {}).get(sys.platform, {})
    config = {**config, **override, 'env': {**config.get('env', {}), **override.get('env', {})}}
    entry = str(root / server.get('entry_point', ''))
    if not config.get('command'):
        kind = server.get('type')
        if kind == 'uv': config.update(command='uv', args=['run', '--project', str(root), entry])
        elif kind == 'node': config.update(command='node', args=[entry])
        elif kind == 'python': config.update(command=sys.executable, args=[entry])
        elif kind == 'binary': config.update(command=entry, args=[])
        else: raise ValueError('The bundle does not specify a program to run.')
    command = expand(config['command'])
    if '/' in command and not Path(command).is_absolute(): command = str(root / command)
    if command in ('python', 'python3'): command = sys.executable
    else: command = runtime(command)
    args = []
    for value in config.get('args', []):
        expanded = expand(value)
        args.extend(expanded if isinstance(expanded, list) else [str(expanded)])
    return {'transport': 'stdio', 'command': command, 'args': args,
            'env': {k: str(expand(v)) for k, v in config.get('env', {}).items()}, 'cwd': str(root)}


def _tree_bytes(path):
    total = 0
    for file in path.rglob('*'):
        if file.is_file():
            try: total += file.stat().st_size
            except OSError: pass
    return total


def storage(store):
    root = (store.directory / 'plugins').resolve()
    items = []
    if root.is_dir():
        for path in root.iterdir():
            if path.is_dir():
                items.append({'name': path.name, 'bytes': _tree_bytes(path)})
    return {'count': len(items), 'bytes': sum(item['bytes'] for item in items), 'directories': items}


def _referenced_paths(store):
    referenced, failed = set(), False
    root = (store.directory / 'plugins').resolve()
    for record in store.all('mcp_connections'):
        try: config = mcp_connections.credentials(record)
        except Exception:
            failed = True
            continue
        for value in (config.get('command'), config.get('cwd'), *(config.get('args') or [])):
            if not isinstance(value, str) or not value:
                continue
            try: path = str(Path(value).resolve())
            except OSError:
                continue
            if Path(path).is_relative_to(root):
                referenced.add(path)
    return referenced, failed


def cleanup(store, confirm=False):
    """Remove plugin downloads that no saved connection references."""
    root = (store.directory / 'plugins').resolve()
    referenced, failed = _referenced_paths(store)
    if failed:
        raise ValueError('FloydBot could not read every saved connection credential. Nothing was removed.')
    def in_use(path):
        resolved = str(path.resolve())
        return any(ref == resolved or ref.startswith(resolved + os.sep) for ref in referenced)

    removable = []
    if root.is_dir():
        for source in root.iterdir():
            if not source.is_dir():
                continue
            if source.name.startswith('cargo-'):
                if not in_use(source):
                    removable.append(source)
                continue
            children = [child for child in source.iterdir() if child.is_dir()]
            obsolete = [child for child in children if not in_use(child)]
            if children and len(obsolete) == len(children) and not any(item.is_file() for item in source.iterdir()):
                removable.append(source)
            else:
                removable.extend(obsolete)
    plan = {'confirm': bool(confirm), 'count': len(removable),
            'bytes': sum(_tree_bytes(path) for path in removable),
            'directories': [path.name for path in removable]}
    if not confirm:
        return plan
    removed = []
    for path in removable:
        resolved = path.resolve()
        if resolved == root or not resolved.is_relative_to(root):
            continue
        shutil.rmtree(resolved, ignore_errors=True)
        removed.append(path.name)
    store.audit('plugins.cleanup', detail={'removed': removed})
    return {**plan, 'removed': removed}


def connect(store, data):
    package, server = data['package'], data['server']
    values, environment = data.get('arguments', []), data.get('environment', {})
    if package['registryType'] == 'mcpb':
        if data.get('prepared'):
            root = Path(data['prepared']).resolve()
            if not root.is_relative_to((store.directory / 'plugins').resolve()): raise ValueError('Open the plugin bundle again.')
            prepared = {'directory': str(root), 'manifest': json.loads((root / 'manifest.json').read_text())}
        else: prepared = prepare_bundle(store, package)
        config = bundle_config(prepared, data.get('user_config', {}))
    else:
        before, after, replacements = [], [], dict(environment)
        specs = [*(dict(a, phase='runtime') for a in package.get('runtimeArguments', [])),
                 *(dict(a, phase='package') for a in package.get('packageArguments', []))]
        for index, spec in enumerate(specs):
            value = spec.get('value', values[index] if index < len(values) else spec.get('default', ''))
            variables = (data.get('argument_variables') or {}).get(str(index), {})
            def substitute(match):
                key = match[1]
                if key not in variables: raise ValueError('Enter the plugin setting: ' + key)
                return str(variables[key])
            if spec.get('variables'): value = re.sub(r'\{([^}]+)\}', substitute, str(value))
            key = spec.get('name') or spec.get('valueHint')
            if key: replacements[key] = value
            if value == '' and not spec.get('isRequired'): continue
            destination = before if spec['phase'] == 'runtime' else after
            for entry in (str(value).splitlines() if spec.get('isRepeated') else [str(value)]):
                if spec.get('type') == 'named':
                    name = spec['name']; destination.append(name if name.startswith('-') else '--' + name)
                destination.append(entry)
        kind, identifier, version = package['registryType'], package['identifier'], package.get('version')
        if kind == 'npm': command, args = package.get('runtimeHint') or 'npx', ['-y', *before, identifier + ('@' + version if version else ''), *after]
        elif kind == 'pypi': command, args = package.get('runtimeHint') or 'uvx', [*before, identifier + ('==' + version if version else ''), *after]
        elif kind == 'nuget': command, args = package.get('runtimeHint') or 'dnx', [*before, identifier + ('@' + version if version else ''), '--', *after]
        elif kind == 'cargo':
            root = store.directory / 'plugins' / ('cargo-' + hashlib.sha256((identifier + '@' + (version or 'latest')).encode()).hexdigest()[:24])
            command = root / 'bin' / identifier
            if not command.is_file():
                root.mkdir(parents=True, exist_ok=True)
                installed = subprocess.run([runtime(package.get('runtimeHint') or 'cargo'), 'install', '--root', str(root),
                    *(['--version', version] if version else []), identifier], capture_output=True, text=True)
                if installed.returncode: raise ValueError('Cargo could not install this plugin: ' + installed.stderr[-3000:])
                if not command.is_file():
                    programs = list((root / 'bin').iterdir())
                    if len(programs) == 1: command = programs[0]
                    else: raise ValueError('The package installed multiple programs. Use Add connection to choose its MCP program in ' + str(root / 'bin'))
            command, args = str(command), [*before, *after]
        elif kind == 'oci': command, args = package.get('runtimeHint') or 'docker', ['run', '--rm', '-i', *(v for key in environment for v in ('-e', key)), *before, identifier, *after]
        else: raise ValueError('This publisher has not supplied a supported package format. Import its program setup with Add connection.')
        config = {'transport': 'stdio', 'command': runtime(command), 'args': args, 'env': environment}
        transport = package.get('transport', {})
        if transport.get('type', 'stdio') != 'stdio':
            def replace(match):
                if match[1] not in replacements: raise ValueError('Enter the server setting: ' + match[1])
                return str(replacements[match[1]])
            config.update(transport='sse' if transport['type'] == 'sse' else 'http',
                          url=re.sub(r'\{([^}]+)\}', replace, transport['url']), managed_process=True)
    return mcp_connections.save(store, {**config, 'name': data.get('name') or server.get('title') or server['name'],
        'source': {'name': server['name'], 'version': server.get('version', ''), 'package': package,
                   'registry_type': package.get('registryType'), 'sha256': (prepared or {}).get('sha256', '')}})
