"""Portable instance backup and transactional restore."""
import json
import os
import shutil
import sqlite3
import tempfile
import time
import zipfile
from pathlib import Path

APP = 'FLOYDBOT'
TABLES = ('documents', 'messages', 'events', 'runs', 'message_parts', 'run_steps', 'artifacts',
          'memories', 'knowledge_docs', 'knowledge_chunks', 'tasks', 'notifications', 'drafts',
          'chat_summaries', 'audit', 'media', 'file_versions')
DIRECTORIES = ('agents', 'global', 'skills', 'backgrounds', 'media', 'artifacts', 'attachments', 'versions')


def _manifest(store):
    return json.dumps({'app': APP, 'schema_version': store._version(), 'created': time.time(),
                       'tables': list(TABLES), 'directories': list(DIRECTORIES)}, indent=2)


def _write_connections(store, folder):
    """This user's model connections, as configuration only.

    They live in the instance, not in the profile database. A key is never part of one: it stays in
    the Keychain under the connection's id, so putting the same id back is what makes the key apply again.
    """
    if store.instance is None: return
    bodies = [{k: v for k, v in body.items() if k != 'api_key'} for body in store.instance.connections_owned(store.user_id)]
    (folder / 'connections.json').write_text(json.dumps(bodies, indent=2))


def _read_connections(root):
    path = Path(root) / 'connections.json'
    if not path.is_file(): return []   # a backup from a single-profile install has none
    bodies = json.loads(path.read_text())
    if not isinstance(bodies, list): raise ValueError('The backup has damaged connection records.')
    return [{k: v for k, v in body.items() if k != 'api_key'} for body in bodies if isinstance(body, dict) and body.get('id')]


def _restore_connections(store, bodies):
    """Add back the connections this user had. Nothing is ever replaced or removed: one that is already
    there is left as it is, and an id that someone else owns is skipped."""
    if store.instance is None: return {'restored': [], 'skipped': []}
    identities = [str(body['id']) for body in bodies]
    present = {identity for identity in identities if store.instance.connection_owner(identity) is not None}
    kept = set(store.instance.adopt_connections(store.user_id, bodies))
    return {'restored': [i for i in identities if i in kept and i not in present],
            'skipped': [i for i in identities if i not in kept]}


def create(store):
    folder = store.directory / 'backups'
    folder.mkdir(exist_ok=True, mode=0o700)
    base = 'floydbot-backup-' + time.strftime('%Y%m%dT%H%M%S')
    name = base + '.zip'
    destination = folder / name
    index = 2
    while destination.exists():
        name = base + '-' + str(index) + '.zip'
        destination = folder / name
        index += 1
    temporary = folder / (name + '.part')
    try:
        with tempfile.TemporaryDirectory(prefix='floydbot-backup-') as staging:
            root = Path(staging)
            db_path = root / 'floydbot.sqlite3'
            backup_db = sqlite3.connect(db_path)
            try:
                store.db.backup(backup_db)
            finally:
                backup_db.close()
            for directory in DIRECTORIES:
                source = store.directory / directory
                if source.is_dir():
                    shutil.copytree(source, root / directory, symlinks=False)
            _write_connections(store, root)
            (root / 'manifest.json').write_text(_manifest(store))
            with zipfile.ZipFile(temporary, 'w', zipfile.ZIP_DEFLATED) as archive:
                for file in root.rglob('*'):
                    if file.is_file(): archive.write(file, file.relative_to(root))
        os.chmod(temporary, 0o600)
        os.replace(temporary, destination)
    except BaseException:
        temporary.unlink(missing_ok=True)
        raise
    return {'name': name, 'path': str(destination), 'bytes': destination.stat().st_size,
            'url': '/api/backup-download?name=' + name}


def _zip_healthy(path):
    try:
        if not zipfile.is_zipfile(path): return False
        with zipfile.ZipFile(path) as archive:
            if 'manifest.json' not in archive.namelist(): return False
            if archive.testzip() is not None: return False
            return json.loads(archive.read('manifest.json')).get('app') == APP
    except (OSError, ValueError, zipfile.BadZipFile):
        return False


def _directory_bytes(path):
    total = 0
    for file in path.rglob('*'):
        if file.is_file():
            try: total += file.stat().st_size
            except OSError: pass
    return total


def _safety_healthy(path):
    if not (path / 'floydbot.sqlite3').is_file() or not (path / 'manifest.json').is_file(): return False
    try: return json.loads((path / 'manifest.json').read_text()).get('app') == APP
    except (OSError, ValueError): return False


def listing(store):
    folder = store.directory / 'backups'
    if not folder.is_dir(): return []
    items = []
    for path in folder.iterdir():
        try: stat = path.stat()
        except OSError: continue
        if path.is_file() and path.name.startswith('floydbot-backup-') and path.suffix == '.zip':
            healthy = _zip_healthy(path)
            items.append({'name': path.name, 'kind': 'backup', 'bytes': stat.st_size,
                          'created': stat.st_mtime, 'valid': healthy, 'restorable': healthy})
        elif path.is_file() and path.name.startswith('pre-migration-') and path.suffix == '.sqlite3':
            items.append({'name': path.name, 'kind': 'safety', 'bytes': stat.st_size,
                          'created': stat.st_mtime, 'valid': True, 'restorable': False})
        elif path.is_dir() and path.name.startswith('pre-restore-'):
            healthy = _safety_healthy(path)
            items.append({'name': path.name, 'kind': 'safety', 'bytes': _directory_bytes(path),
                          'created': stat.st_mtime, 'valid': healthy, 'restorable': healthy})
    return sorted(items, key=lambda item: item['created'], reverse=True)


def trash_folder():
    return Path.home() / '.Trash'


def delete(store, name):
    folder = (store.directory / 'backups').resolve()
    name = str(name or '')
    if not name or Path(name).name != name:
        raise ValueError('Backup not found.')
    target = (folder / name).resolve()
    if target.parent != folder:
        raise ValueError('Backup not found.')
    backup = target.is_file() and name.startswith('floydbot-backup-') and name.endswith('.zip')
    safety = target.is_dir() and name.startswith('pre-restore-')
    migration = target.is_file() and name.startswith('pre-migration-') and name.endswith('.sqlite3')
    if not (backup or safety or migration):
        raise ValueError('Backup not found.')
    trash = trash_folder()
    trash.mkdir(mode=0o700, parents=True, exist_ok=True)
    destination = trash / name
    index = 2
    while destination.exists() or destination.is_symlink():
        if target.is_dir(): destination = trash / (name + ' ' + str(index))
        else: destination = trash / (target.stem + ' ' + str(index) + target.suffix)
        index += 1
    try:
        shutil.move(str(target), str(destination))
    except OSError as error:
        raise ValueError('Could not move this backup to the Trash: ' + (error.strerror or str(error))) from error
    store.audit('backup.delete', target.name, detail={'trashed_to': str(destination)})
    return {'deleted': target.name, 'trashed_to': str(destination)}


def _safe_extract(archive, root):
    root = Path(root).resolve()
    for member in archive.infolist():
        target = (root / member.filename).resolve()
        if not target.is_relative_to(root): raise ValueError('The backup contains an invalid path.')
        if member.is_dir(): target.mkdir(parents=True, exist_ok=True)
        else:
            target.parent.mkdir(parents=True, exist_ok=True)
            with archive.open(member) as source, target.open('wb') as destination:
                shutil.copyfileobj(source, destination)


def _copy_table(source, target, table):
    columns = [row[1] for row in target.execute('PRAGMA table_info(' + table + ')')]
    if not columns: return 0
    available = {row[1] for row in source.execute('PRAGMA table_info(' + table + ')')}
    if not set(columns).issubset(available): raise ValueError('The backup is missing columns for ' + table + '.')
    placeholders = ','.join('?' for _ in columns)
    rows = source.execute('SELECT ' + ','.join(columns) + ' FROM ' + table).fetchall()
    target.execute('DELETE FROM ' + table)
    target.executemany('INSERT INTO ' + table + ' VALUES(' + placeholders + ')', rows)
    return len(rows)


def restore(store, archive_path, confirm):
    if confirm != 'RESTORE':
        raise ValueError('Type RESTORE to confirm replacing this instance with the backup.')
    archive_path = Path(archive_path)
    temporary = None
    if archive_path.is_dir() and archive_path.name.startswith('pre-restore-'):
        root = archive_path
    elif archive_path.is_file():
        if not zipfile.is_zipfile(archive_path):
            raise ValueError('This is not a readable FLOYDBOT backup.')
        temporary = tempfile.mkdtemp(prefix='floydbot-restore-')
        root = Path(temporary)
        try:
            with zipfile.ZipFile(archive_path) as archive:
                if 'manifest.json' not in archive.namelist():
                    raise ValueError('This is not a FLOYDBOT backup.')
                if archive.testzip() is not None:
                    raise ValueError('The backup archive is damaged. Choose another backup.')
                _safe_extract(archive, root)
            if not (root / 'floydbot.sqlite3').is_file():
                raise ValueError('This backup is missing its database.')
        except BaseException:
            shutil.rmtree(temporary, ignore_errors=True)
            raise
    else:
        raise ValueError('Backup file not found.')
    try:
        manifest = json.loads((root / 'manifest.json').read_text())
        if manifest.get('app') != APP: raise ValueError('This is not a FLOYDBOT backup.')
        if int(manifest.get('schema_version', 0)) > store._version():
            raise ValueError('This backup needs a newer FLOYDBOT version.')
        connections = _read_connections(root)   # read before anything is replaced, so a damaged record stops the restore early
        source = sqlite3.connect(root / 'floydbot.sqlite3')
        source.row_factory = sqlite3.Row
        restored = {}
        safety = store.directory / 'backups' / ('pre-restore-%s-%s' % (
            time.strftime('%Y%m%dT%H%M%S'), time.time_ns()))
        try:
            with store.lock:
                safety.mkdir(parents=True, exist_ok=True, mode=0o700)
                snapshot = sqlite3.connect(safety / 'floydbot.sqlite3')
                try:
                    store.db.backup(snapshot)
                finally:
                    snapshot.close()
                for directory in DIRECTORIES:
                    current = store.directory / directory
                    if current.is_dir():
                        shutil.copytree(current, safety / directory, dirs_exist_ok=True, symlinks=False)
                _write_connections(store, safety)
                (safety / 'manifest.json').write_text(_manifest(store))
                with store.db:
                    for table in TABLES:
                        restored[table] = _copy_table(source, store.db, table)
                    store._rebuild_search()
                    for row in store.db.execute('SELECT id,doc_id,text FROM knowledge_chunks'):
                        store.db.execute('DELETE FROM knowledge_fts WHERE key=?', (row[0],))
                        store.db.execute('INSERT INTO knowledge_fts(key,owner,text) VALUES(?,?,?)',
                                         (row[0], row[1], row[2]))
                    for row in store.db.execute('SELECT id,bot_id,text FROM memories'):
                        store.db.execute('DELETE FROM memories_fts WHERE key=?', (row[0],))
                        store.db.execute('INSERT INTO memories_fts(key,owner,text) VALUES(?,?,?)',
                                         (row[0], row[1], row[2]))
                    for row in store.db.execute('SELECT id,chat_id,title,path FROM artifacts'):
                        store.db.execute('DELETE FROM artifacts_fts WHERE key=?', (row[0],))
                        store.db.execute('INSERT INTO artifacts_fts(key,owner,text) VALUES(?,?,?)',
                                         (row[0], row[1], (row[2] or '') + ' ' + (row[3] or '')))
                for directory in DIRECTORIES:
                    source_dir, target_dir = root / directory, store.directory / directory
                    if not source_dir.is_dir(): continue
                    if target_dir.exists():
                        shutil.rmtree(target_dir)
                    shutil.copytree(source_dir, target_dir, symlinks=False)
            restored_connections = _restore_connections(store, connections)   # last, so a restore that rolled back adds nothing
            store._adopt_providers()   # a backup made before connections moved to the instance has them in the profile database
        finally:
            source.close()
    finally:
        if temporary:
            shutil.rmtree(temporary, ignore_errors=True)
    changed = store.recover_runs()
    from . import notifier
    for run in changed:
        try:
            chat = store.get('chats', run.get('chat_id', '')) or {}
            bot = store.get('bots', run.get('bot_id') or chat.get('bot_id') or 'floyd') or {}
            if chat and bot: notifier.run_finished(store, run, chat, bot)
        except Exception:
            pass
    try:
        from . import local_models
        local_models.recover(store)
    except Exception:
        pass
    return {'restored': restored, 'connections': restored_connections, 'safety_copy': str(safety),
            'interrupted': [run['id'] for run in changed],
            'note': 'Restart the service to reload all caches.'}
