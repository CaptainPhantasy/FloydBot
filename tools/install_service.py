"""Install the user's local launch agent; keep the app alive after this terminal closes."""
import os
import plistlib
import subprocess
import sys
from pathlib import Path

root = Path(__file__).resolve().parent.parent
label = 'com.floyd.floydbot'
logs = Path(os.environ.get('FLOYDBOT_DATA', str(Path.home() / '.floydbot'))).expanduser()
port = os.environ.get('FLOYDBOT_PORT', '8815')
logs.mkdir(exist_ok=True, mode=0o700)
target = Path.home() / 'Library/LaunchAgents' / (label + '.plist')
legacy = Path.home() / 'Library/LaunchAgents' / 'com.floyd.floydbot-preview.plist'
if legacy.exists():
    raise SystemExit(
        'Retire the old Preview launch agent first: it holds port 8815 that FLOYDBOT now uses. '
        'Run: launchctl bootout gui/%d %s ; mv %s ~/.Trash/'
        % (os.getuid(), legacy, legacy)
    )
if target.exists():
    raise SystemExit('The FLOYDBOT launch agent already exists. Inspect it before replacing it.')
python = str(root / '.venv/bin/python') if (root / '.venv/bin/python').exists() else sys.executable
content = {'Label': label, 'ProgramArguments': [python, '-m', 'floydbot.server', '--port', port, '--data-dir', str(logs)],
           'WorkingDirectory': str(root), 'RunAtLoad': True, 'KeepAlive': True, 'ThrottleInterval': 15,
           'EnvironmentVariables': {'PATH': os.environ['PATH']},
           'StandardOutPath': str(logs / 'server.log'), 'StandardErrorPath': str(logs / 'server-error.log')}
target.write_bytes(plistlib.dumps(content))
subprocess.run(['/bin/launchctl', 'bootstrap', f'gui/{os.getuid()}', str(target)], check=True)
print('Installed', target)
