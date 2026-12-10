"""Install standard Agent Skills without a proprietary skill format."""
import json
import re
import shutil
import tempfile
import time
import urllib.parse
import urllib.request
import zipfile
from pathlib import Path
import yaml
from . import access
from .store import uid

LIBRARIES = [
    {'name': 'Anthropic skills', 'repo': 'anthropics/skills', 'folder': 'skills'},
    {'name': 'OpenAI skills', 'repo': 'openai/skills', 'folder': 'skills/.curated'},
]


def github(path):
    request = urllib.request.Request('https://api.github.com/' + path,
        headers={'Accept': 'application/vnd.github+json', 'User-Agent': 'FLOYDBOT'})
    with urllib.request.urlopen(request, timeout=25) as response: return json.load(response)


def metadata(path):
    text = path.read_text()
    front = re.match(r'\A---\n(.*?)\n---(?:\n|$)', text, re.S)
    if not front: raise ValueError('SKILL.md needs standard name and description metadata between --- lines.')
    data = yaml.safe_load(front[1]) or {}
    if not isinstance(data, dict): raise ValueError('SKILL.md metadata must contain named fields.')
    name, description = str(data.get('name', '')), str(data.get('description', ''))
    if not re.fullmatch(r'[a-z0-9]+(?:-[a-z0-9]+)*', name) or len(name) > 64 or not description.strip():
        raise ValueError('SKILL.md needs a standard skill name and a description.')
    return {'name': name, 'description': description, 'license': data.get('license', ''),
            'compatibility': data.get('compatibility', '')}


def catalog(repo='anthropics/skills', folder='skills'):
    if not re.fullmatch(r'[\w.-]+/[\w.-]+', repo): raise ValueError('Enter a GitHub owner/repository.')
    contents = github('repos/' + repo + '/contents/' + urllib.parse.quote(folder.strip('/')))
    return {'libraries': LIBRARIES, 'repo': repo, 'folder': folder,
        'skills': [{'name': item['name'], 'path': item['path'], 'url': item['html_url']}
                   for item in contents if item['type'] == 'dir']}


def install(store, data):
    identity = data.get('id') or uid()
    old = store.get('skills', identity) or {}
    source = data.get('source') or old.get('source', {})
    base = store.directory / 'skills'
    base.mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(prefix='install-', dir=base) as temporary:
        staging = Path(temporary) / 'skill'
        if source.get('local'):
            origin = access.check(store, source['local']).resolve(strict=True)
            if origin.is_file(): origin = access.check(store, origin.parent)

            def refuse_forbidden(folder, names):
                # copytree follows links: a link to another profile's folder must not be copied into this one.
                for name in names: access.check(store, Path(folder) / name)
                return ()
            shutil.copytree(origin, staging, symlinks=False, ignore=refuse_forbidden)
            revision = ''
        else:
            repo, folder = source.get('repo', ''), source.get('path', '')
            if not re.fullmatch(r'[\w.-]+/[\w.-]+', repo): raise ValueError('Enter a GitHub owner/repository.')
            # Resolve the moving branch once, then download that exact revision.
            ref = source.get('ref') or github('repos/' + repo)['default_branch']
            revision = github('repos/' + repo + '/commits/' + urllib.parse.quote(ref, safe=''))['sha']
            archive = Path(temporary) / 'source.zip'
            request = urllib.request.Request(f'https://api.github.com/repos/{repo}/zipball/{revision}', headers={'User-Agent': 'FLOYDBOT'})
            with urllib.request.urlopen(request, timeout=60) as response, archive.open('wb') as output:
                shutil.copyfileobj(response, output)
            unpacked = Path(temporary) / 'source'
            with zipfile.ZipFile(archive) as z:
                for member in z.infolist():
                    destination = (unpacked / member.filename).resolve()
                    if not destination.is_relative_to(unpacked.resolve()): raise ValueError('The package contains an invalid file path.')
                z.extractall(unpacked)
            root = next(unpacked.iterdir())
            origin = (root / folder).resolve()
            if not origin.is_relative_to(root.resolve()): raise ValueError('Choose a skill folder inside the repository.')
            shutil.copytree(origin, staging)
        info = metadata(staging / 'SKILL.md')
        destination = base / identity / info['name']
        destination.parent.mkdir(exist_ok=True)
        if destination.exists():
            destination.rename(destination.with_name(destination.name + '.backup-' + str(time.time_ns())))
        shutil.move(str(staging), destination)
        def backup_rank(path):
            suffix = path.name.rsplit('.backup-', 1)[-1]
            try: return int(suffix)
            except ValueError: return 0
        backups = sorted(destination.parent.glob(destination.name + '.backup-*'), key=backup_rank)
        for old_backup in backups[:-1]:
            shutil.rmtree(old_backup, ignore_errors=True)
    record = {**old, **info, 'id': identity, 'source': source, 'revision': revision,
              'path': str(destination / 'SKILL.md'), 'installed_at': time.time(), 'enabled': True}
    return store.put('skills', record)


def delete(store, identity, confirm=False):
    """Report, then permanently remove, an installed skill and its files."""
    record = store.get('skills', identity)
    if not record: raise ValueError('Skill not found.')
    root = (store.directory / 'skills' / identity).resolve()
    parent = (store.directory / 'skills').resolve()
    files = [path for path in root.rglob('*') if path.is_file()] if root.is_dir() and root.parent == parent else []
    bots = [bot for bot in store.all('bots') if identity in (bot.get('skill_ids') or [])]
    plan = {'confirm': bool(confirm), 'skill': {'id': identity, 'name': record.get('name', '')},
            'bots': [{'id': bot['id'], 'name': bot.get('name', '')} for bot in bots], 'files': len(files)}
    if not confirm: return plan
    if root.is_dir() and root.parent == parent: shutil.rmtree(root)
    for bot in bots:
        store.put('bots', {**bot, 'skill_ids': [x for x in bot['skill_ids'] if x != identity]})
    store.delete_document('skills', identity)
    store.audit('skill-delete', identity, detail={'name': record.get('name', ''), 'files': len(files)})
    return {**plan, 'deleted': identity}


def toggle(store, identity, enabled):
    record = store.get('skills', identity)
    if not record: raise ValueError('Skill not found.')
    return store.put('skills', {**record, 'enabled': enabled is True})


def assigned(store, bot):
    return [r for r in store.all('skills') if r.get('enabled') and r['id'] in (bot.get('skill_ids') or [])]
