"""Install the user's local launch agent; keep the app alive after this terminal closes."""
import os
import plistlib
import subprocess
import sys
from pathlib import Path

root = Path(__file__).resolve().parent.parent
preview = root.name.endswith('-Preview')
label = 'com.floyd.floydbot' + ('-preview' if preview else '')
logs = Path.home() / ('.floydbot-preview' if preview else '.floydbot')
logs.mkdir(exist_ok=True, mode=0o700)
target = Path.home() / 'Library/LaunchAgents' / (label + '.plist')
if target.exists():
    raise SystemExit('The FLOYDBOT launch agent already exists. Inspect it before replacing it.')
python = str(root / '.venv/bin/python') if (root / '.venv/bin/python').exists() else sys.executable
content = {'Label':label,'ProgramArguments':[python,'-m','floydbot.server','--port','8815' if preview else '8795','--data-dir',str(logs)],
           'WorkingDirectory':str(root),'RunAtLoad':True,'KeepAlive':True,'ThrottleInterval':15,
           'EnvironmentVariables':{'PATH':os.environ['PATH']},
           'StandardOutPath':str(logs/'server.log'),'StandardErrorPath':str(logs/'server-error.log')}
target.write_bytes(plistlib.dumps(content))
subprocess.run(['/bin/launchctl','bootstrap',f'gui/{os.getuid()}',str(target)],check=True)
print('Installed',target)
