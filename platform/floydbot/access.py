"""One policy for every file a signed-in user, or a bot working for them, names by path.

A request or tool run belongs to one profile P (a Store). The real location is worked out first, with every
symlink followed, and only then judged:

* inside the data root of a platform server (users/, instance/ and everything else there) is refused, except
  inside P's own profile folder, so other profiles, other users' folders and instance/instance.sqlite3 are out of reach;
* P's own database (floydbot.sqlite3 with its -wal, -shm and -journal files) and its backups folder are refused
  too: the app reaches them through the Store and the backup controls, never as files;
* everything else (the owner's drives and workspace folders) stays as it was.

Places are compared by device and inode as well as by name, so a hard link to the database, a different spelling
of the same folder, or a case-insensitive disk cannot get past a check made on the text of the path.
`make_server` has one profile and no data root: the same policy with its own folder as P.

Every file API and tool calls `check` and acts on the path it returns. A walker that lists many entries asks
`allowed` of each one instead. Files the app itself manages inside P's folder (versions, artifacts, thumbnails)
are not named by users and do not go through here.
"""
import os
from pathlib import Path

from .instance import AccessDenied

DATABASE = 'floydbot.sqlite3'
PROTECTED = (DATABASE, DATABASE + '-wal', DATABASE + '-shm', DATABASE + '-journal', 'backups')
OTHER_DATA = ('That location is not allowed: it is inside FloydBot’s data folder and belongs to another profile '
              'or to the installation itself.')
OWN_DATABASE = ('That location is not allowed: this profile’s database and backups are reached through FloydBot, '
                'not as files.')


class PathDenied(AccessDenied):
    """The path is real and the caller is known, but the policy keeps it out of reach (HTTP 403)."""


def _identity(path):
    try:
        status = os.stat(path)
    except (OSError, ValueError):
        return None
    return status.st_dev, status.st_ino


def _ancestors(real):
    """{identity: depth} for the path and each parent that exists, and the path's parts."""
    parts = Path(real).parts
    found = {}
    for depth in range(len(parts), 0, -1):
        identity = _identity(os.path.join(*parts[:depth]))
        if identity is not None: found.setdefault(identity, depth)
    return found, parts


def _judge(store, real):
    """The refusal for a real path, or None when it may be used."""
    own = os.fspath(store.directory)
    instance = getattr(store, 'instance', None)
    root = os.fspath(instance.root) if instance is not None else None
    found, parts = _ancestors(real)
    inside_own = found.get(_identity(own))
    if root is not None and _identity(root) in found and inside_own is None:
        return OTHER_DATA
    # The database and the backups folder by identity, wherever the path to them lives (a hard link included)...
    if any(_identity(os.path.join(own, name)) in found for name in PROTECTED):
        return OWN_DATABASE
    # ...and by name inside her own folder, for a -wal or -shm file that is not on disk right now.
    if inside_own is not None and len(parts) > inside_own and parts[inside_own].casefold() in PROTECTED:
        return OWN_DATABASE
    return None


def _places(value, base):
    """Where a path really is, and where the entry itself is (a final symlink not followed)."""
    path = Path(os.path.expanduser(os.fspath(value)))
    if not path.is_absolute():
        path = Path(os.path.expanduser(os.fspath(base)) if base else os.getcwd()) / path
    text = os.fspath(path)
    full = os.path.realpath(text)
    parent, name = os.path.split(text.rstrip(os.sep) or os.sep)
    entry = full if name in ('', '.', '..') else os.path.join(os.path.realpath(parent), name)
    return full, entry


def check(store, value, base=None):
    """The real path to act on, or PathDenied. Relative paths start at `base` (a tool's workspace) or the working folder."""
    full, entry = _places(value, base)
    for place in dict.fromkeys((entry, full)):
        reason = _judge(store, place)
        if reason: raise PathDenied(reason)
    return Path(full)


def allowed(store, value, base=None):
    try:
        check(store, value, base)
    except PathDenied:
        return False
    return True
