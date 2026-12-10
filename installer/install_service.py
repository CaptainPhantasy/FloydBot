"""Install the user's local launch agent; keep the app alive after this terminal closes."""
import os
import plistlib
import shlex
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

LABEL = 'com.floyd.floydbot'
LEGACY_LABEL = 'com.floyd.floydbot-preview'
LEGACY_DATA = '.floydbot-preview'
OLD_DEFAULT_DATA = '.floydbot'   # where the single-profile versions kept their data
DEFAULT_PORT = '8815'
REPO = Path(__file__).resolve().parent.parent


def setting(name, default):
    """Return an environment override; an empty value counts as unset."""
    return os.environ.get(name) or default


def service_config(home=None):
    home = Path(home) if home is not None else Path.home()
    # Absolute from the start: launchd runs the service in <repo>/platform, so a relative folder would mean another place there.
    data_dir = Path(os.path.abspath(Path(setting('FLOYDBOT_DATA', str(REPO / 'data'))).expanduser()))
    agents = home / 'Library' / 'LaunchAgents'
    port = setting('FLOYDBOT_PORT', DEFAULT_PORT)
    return {
        # FloydBot's code lives in the platform folder of the repository; launchd starts it there.
        'root': Path(__file__).resolve().parent.parent / 'platform',
        'label': LABEL,
        'port': port,
        'data_dir': data_dir,
        # launchd opens these log files itself, before FloydBot starts. It may not be allowed to
        # write on an external drive, so service logs live in the user's own Logs folder.
        'logs_dir': home / 'Library' / 'Logs' / ('FloydBot' if port == DEFAULT_PORT else 'FloydBot-' + port),
        'target': agents / (LABEL + '.plist'),
        'legacy_agent': agents / (LEGACY_LABEL + '.plist'),
        'legacy_data': home / LEGACY_DATA,
        'old_default_data': home / OLD_DEFAULT_DATA,
    }


def old_layout_store(data_dir):
    """The old single-profile Store folder in `data_dir` (floydbot.sqlite3 directly in it, or in its instance/), or None."""
    data_dir = Path(data_dir)
    for folder in (data_dir, data_dir / 'instance'):
        if (folder / 'floydbot.sqlite3').exists(): return folder
    return None


def migrate_command(old_data, new_data, python=None):
    """The exact command that moves an old install into a new data folder."""
    return '%s %s --from %s --to %s --user-name %s' % (
        shlex.quote(python or sys.executable), shlex.quote(str(REPO / 'installer' / 'migrate.py')),
        shlex.quote(str(old_data)), shlex.quote(str(new_data)), shlex.quote('YOUR NAME'))


def suggested_new_data(old_data):
    """Where migrated data should go: this checkout's data folder, unless that is (inside) the old one."""
    default = REPO / 'data'
    old = Path(old_data).resolve()
    if default == old or default in old.parents or old in default.parents:
        return old.with_name(old.name + '-new')
    return default


def refuse_old_layout(data_dir, python=None):
    """Stop, with the migrate command, when the data folder still holds an old single-profile install."""
    store = old_layout_store(data_dir)
    if not store:
        return
    target = suggested_new_data(data_dir)
    python = python or python_executable(REPO / 'platform')
    raise SystemExit(
        f'{data_dir} holds an old single-profile FloydBot install ({store / "floydbot.sqlite3"}).\n'
        'Nothing was changed. FloydBot now keeps each user\'s profiles in their own folders, so move that data\n'
        'into a new data folder first (add --dry-run to preview it; your old folder is only read;\n'
        'replace YOUR NAME with the name the app should show):\n'
        f'  {migrate_command(data_dir, target, python)}\n'
        'Then run FloydBot on the new folder:\n'
        f'  FLOYDBOT_DATA={shlex.quote(str(target))} {shlex.quote(python)} {shlex.quote(str(REPO / "installer" / "install_service.py"))}'
    )


def notice_old_default_data(old_default, data_dir):
    """Older versions kept data in ~/.floydbot; say so when a different folder is chosen, never act on it."""
    if old_default.resolve() != Path(data_dir).resolve() and old_layout_store(old_default):
        print(f'Notice: {old_default} holds data from an older FloydBot, which is not used. To bring it along:\n'
              f'  {migrate_command(old_default, data_dir)}\n'
              '(run that before the first start; a data folder that already has profiles needs --profile-name).',
              file=sys.stderr)


def check_data(config):
    """Exit non-zero, printing the migrate command, if the chosen data folder is an old single-profile install."""
    refuse_old_layout(config['data_dir'])
    return 0


def open_app(config, attempts=40):
    """Open FloydBot in the browser once the new service answers; a fresh data folder shows the first-run setup."""
    url = 'http://127.0.0.1:%s/' % config['port']
    for _ in range(attempts):
        try:
            urllib.request.urlopen(url + 'api/health', timeout=1).close()
            break
        except OSError:
            time.sleep(.5)
    else:
        print(f'FLOYDBOT is installed but not answering yet. Open {url} when it is.')
        return False
    if os.path.exists('/usr/bin/open'):
        subprocess.run(['/usr/bin/open', url], check=False)
    print(f'Opened {url}')
    return True


def desired_settings(label, port, data_dir, root, logs_dir=None):
    settings = {'Label': label, 'Port': port, 'DataDir': str(data_dir), 'WorkingDirectory': str(root)}
    if logs_dir is not None:
        settings['LogDir'] = str(logs_dir)
    return settings


def agent_settings(plist):
    """Describe the fields that identify an installed agent's launch configuration."""
    arguments = [str(value) for value in plist.get('ProgramArguments', [])]

    def value(flag):
        try:
            return arguments[arguments.index(flag) + 1]
        except (ValueError, IndexError):
            return None

    stdout = plist.get('StandardOutPath')
    return {'Label': plist.get('Label'), 'Port': value('--port'),
            'DataDir': value('--data-dir'), 'WorkingDirectory': plist.get('WorkingDirectory'),
            'LogDir': str(Path(stdout).parent) if stdout else None}


def migration_advice(legacy_data, data_dir):
    """Describe a non-destructive way to keep Preview data, tailored to what exists."""
    if not legacy_data.exists():
        return ['     No legacy Preview data directory was found, so nothing needs copying.']
    if not data_dir.exists():
        return [
            '     Move the old data into the new layout after the service has stopped',
            '     (add --dry-run to preview it; the old folder is only read, never changed):',
            f'       {migrate_command(legacy_data, data_dir)}',
        ]
    return [
        f'     Both {legacy_data} and {data_dir} already exist; nothing was moved.',
        f'     To bring the Preview data along as a profile in {data_dir} (it is only read, never changed):',
        f'       {migrate_command(legacy_data, data_dir)} --profile-name Preview',
    ]


def refuse_legacy_agent(legacy_agent, legacy_data, data_dir):
    """Stop before writing while the old Preview agent still owns the port and data."""
    if not legacy_agent.exists():
        return
    steps = [
        '  1. Stop the legacy agent (this may fail if it is not loaded):',
        f'       launchctl bootout gui/$UID {legacy_agent}',
        '     Confirm its process has exited before copying data.',
        '  2. Migrate the old data:',
        *migration_advice(legacy_data, data_dir),
        '  3. Inspect and remove its plist only after it is no longer loaded:',
        f'       plutil -p {legacy_agent}',
        f'       rm {legacy_agent}',
        'Then re-run this installer.',
    ]
    raise SystemExit(
        f'The legacy Preview launch agent still exists: {legacy_agent}\n'
        f'It still owns port {DEFAULT_PORT} and the data directory {legacy_data}.\n'
        'Nothing was changed. To migrate safely:\n'
        + '\n'.join(steps)
    )


def refuse_changed_or_report_installed(target, desired):
    """Return True when the existing agent matches; otherwise explain the difference and stop."""
    if not target.exists():
        return False
    try:
        existing = plistlib.loads(target.read_bytes())
    except Exception as error:  # malformed plists raise OSError, InvalidFileException, ExpatError or ValueError
        raise SystemExit(
            f'Cannot read the existing FLOYDBOT launch agent at {target}: {error}\n'
            f'Inspect it with: plutil -p {target}\n'
            f'If it is not needed, unload it with: launchctl bootout gui/$UID {target}\n'
            'The plist was not changed.'
        )
    actual = agent_settings(existing)
    print(f'Found an existing launch agent at {target}:')
    for key in desired:
        print(f'  {key}: {actual[key]}')
    differences = [
        f'  {key}: installed {actual[key]!r}, wanted {desired[key]!r}'
        for key in desired if actual[key] != desired[key]
    ]
    if not differences:
        print('FLOYDBOT is already installed with this configuration; nothing to do.')
        return True
    raise SystemExit(
        'The existing FLOYDBOT launch agent does not match this configuration:\n'
        + '\n'.join(differences)
        + f'\nBoot it out before re-running:\n  launchctl bootout gui/$UID {target}\n'
        'The existing plist was not changed.'
    )


def check_legacy_data(legacy_data, data_dir, custom_data=False):
    """Stop before creating a destination while legacy data remains unmigrated."""
    if not legacy_data.exists():
        return False
    if data_dir.exists():
        print(
            f'Warning: legacy Preview data exists at {legacy_data}, and the configured data\n'
            f'directory {data_dir} already exists. FLOYDBOT will use {data_dir}; nothing was\n'
            'moved, merged or deleted. If you intended to migrate the Preview data, bring it in as a profile:\n'
            f'  {migrate_command(legacy_data, data_dir)} --profile-name Preview',
            file=sys.stderr,
        )
        return True
    if custom_data:
        print(
            f'Notice: FLOYDBOT_DATA selects {data_dir}; the legacy Preview data at {legacy_data}\n'
            'will not be used. Nothing was copied, merged or deleted.',
            file=sys.stderr,
        )
        return True
    raise SystemExit(
        f'Legacy Preview data exists at {legacy_data}, but {data_dir} does not.\n'
        'Nothing was changed and no service was installed. Move the old data into the new layout first\n'
        '(add --dry-run to preview it; the old folder is only read, never changed):\n'
        f'  {migrate_command(legacy_data, data_dir)}\n'
        'Then re-run this installer.\n'
        'To start a new empty data directory deliberately, move the legacy directory aside '
        'or set FLOYDBOT_DATA to a different path.'
    )


def build_plist(root, label, port, data_dir, python, logs_dir=None):
    logs = Path(logs_dir) if logs_dir is not None else Path(data_dir)
    arguments = [python, '-m', 'floydbot.server', '--port', port, '--data-dir', str(data_dir)]
    if logs_dir is not None:
        # The server rotates its own logs at startup, so it must know where launchd writes them.
        arguments += ['--log-dir', str(logs)]
    return {
        'Label': label,
        'ProgramArguments': arguments,
        'WorkingDirectory': str(root),
        'RunAtLoad': True,
        'KeepAlive': True,
        'ThrottleInterval': 15,
        'EnvironmentVariables': {'PATH': os.environ.get('PATH', '')},
        'StandardOutPath': str(logs / 'server.log'),
        'StandardErrorPath': str(logs / 'server-error.log'),
    }


def python_executable(root):
    for candidate in (root / '.venv/bin/python', root.parent / '.venv/bin/python'):
        if candidate.exists(): return str(candidate)
    return sys.executable


def install(config, content):
    config['data_dir'].mkdir(parents=True, exist_ok=True, mode=0o700)
    if config.get('logs_dir'): Path(config['logs_dir']).mkdir(parents=True, exist_ok=True, mode=0o700)
    target = config['target']
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(plistlib.dumps(content))
    subprocess.run(['/bin/launchctl', 'bootstrap', f'gui/{os.getuid()}', str(target)], check=True)


def domain():
    return 'gui/' + str(os.getuid())


def status(config):
    result = subprocess.run(['/bin/launchctl', 'print', domain() + '/' + config['label']],
                            capture_output=True, text=True)
    state = 'running' if result.returncode == 0 else 'not loaded'
    print(config['label'] + ': ' + state)
    return 0 if result.returncode == 0 else 3


def restart(config):
    if not config['target'].exists():
        raise SystemExit('FLOYDBOT is not installed. Run installer/install_service.py first.')
    subprocess.run(['/bin/launchctl', 'kickstart', '-k', domain() + '/' + config['label']], check=True)
    print('Restarted', config['label'])
    return 0


def service_loaded(config):
    result = subprocess.run(['/bin/launchctl', 'print', domain() + '/' + config['label']],
                            capture_output=True, text=True)
    return result.returncode == 0


def bootout(config):
    result = subprocess.run(['/bin/launchctl', 'bootout', domain(), str(config['target'])],
                            capture_output=True, text=True)
    if result.returncode:
        detail = (result.stderr or result.stdout or '').strip() or 'launchctl returned ' + str(result.returncode)
        print('Could not stop ' + config['label'] + ': ' + detail, file=sys.stderr)
        print('The launch agent was not removed. Your data remains at ' + str(config['data_dir']), file=sys.stderr)
        return False
    return True


def stop(config):
    if not config['target'].exists():
        raise SystemExit('FLOYDBOT is not installed. Run installer/install_service.py first.')
    if not service_loaded(config):
        print(config['label'], 'is not loaded; nothing to stop. Your data remains at', config['data_dir'])
        return 0
    if not bootout(config):
        return 1
    print('Stopped', config['label'], '· your data remains at', config['data_dir'])
    return 0


def uninstall(config, confirmed=False):
    if not confirmed:
        print('This stops FLOYDBOT and removes its launch agent,', config['target'])
        print('Your data at', config['data_dir'], 'is kept.')
        print('Re-run with: python3 installer/install_service.py uninstall --yes')
        return 2
    if config['target'].exists():
        if service_loaded(config) and not bootout(config):
            return 1
        config['target'].unlink()
        print('Uninstalled', config['label'] + '. Your data remains at', config['data_dir'])
    else:
        print('No FLOYDBOT launch agent is installed; nothing to remove.')
    return 0


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    action = 'install'
    if argv and not argv[0].startswith('-'):
        action = argv.pop(0)
    elif argv and argv[0].lstrip('-') in ('status', 'restart', 'stop', 'uninstall', 'check-data'):
        action = argv.pop(0).lstrip('-')
    config = service_config()
    if action == 'status': return status(config)
    if action == 'restart': return restart(config)
    if action == 'stop': return stop(config)
    if action == 'uninstall': return uninstall(config, confirmed=('--yes' in argv))
    if action == 'check-data': return check_data(config)
    if action != 'install': raise SystemExit('Choose install, status, restart, stop, uninstall or check-data.')
    # First, before any "already installed" answer: a server on an old-layout folder would exit and restart forever.
    refuse_old_layout(config['data_dir'])
    refuse_legacy_agent(config['legacy_agent'], config['legacy_data'], config['data_dir'])
    desired = desired_settings(config['label'], config['port'], config['data_dir'], config['root'],
                               config['logs_dir'])
    if refuse_changed_or_report_installed(config['target'], desired):
        return 0
    check_legacy_data(config['legacy_data'], config['data_dir'],
                      custom_data=bool(os.environ.get('FLOYDBOT_DATA')))
    notice_old_default_data(config['old_default_data'], config['data_dir'])
    content = build_plist(config['root'], config['label'], config['port'], config['data_dir'],
                          python_executable(config['root']), config['logs_dir'])
    install(config, content)
    print('Installed', config['target'])
    print('Data folder:', config['data_dir'])
    open_app(config)
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
