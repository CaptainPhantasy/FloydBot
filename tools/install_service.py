"""Install the user's local launch agent; keep the app alive after this terminal closes."""
import os
import plistlib
import subprocess
from pathlib import Path

root = Path(__file__).resolve().parent.parent
logs = Path.home() / '.floydbot'
logs.mkdir(exist_ok=True, mode=0o700)
target = Path.home() / 'Library/LaunchAgents/com.floyd.floydbot.plist'
if target.exists():
    raise SystemExit('The FLOYDBOT launch agent already exists. Inspect it before replacing it.')
content = {'Label':'com.floyd.floydbot','ProgramArguments':['/opt/homebrew/bin/python3','-m','floydbot.server','--port','8795'],
           'WorkingDirectory':str(root),'RunAtLoad':True,'KeepAlive':True,'ThrottleInterval':15,
           'EnvironmentVariables':{'PATH':os.environ['PATH']},
           'StandardOutPath':str(logs/'server.log'),'StandardErrorPath':str(logs/'server-error.log')}
target.write_bytes(plistlib.dumps(content))
subprocess.run(['/bin/launchctl','bootstrap',f'gui/{os.getuid()}',str(target)],check=True)
print('Installed',target)
