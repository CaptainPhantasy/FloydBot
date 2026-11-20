"""Verify saved acceptance evidence, matching source bytes, and the live service."""
import hashlib,json,os,urllib.request
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]
PORT=os.environ.get('FLOYDBOT_PORT') or '8815'
def read(name):return json.loads((ROOT/name).read_text())
proof=read('evidence/mvp-verification.json')
assert proof['status']=='PASS'
for name,expected in proof['source_sha256'].items():
 assert hashlib.sha256((ROOT/name).read_bytes()).hexdigest()==expected,'Source changed: '+name
for name in ['model-library','bot-model-routing','owner-model-selection','safari-browser','safari-profile-isolation','password-selection','browser-lifecycle','safari-console-final','openai-feedback','bot-controls','bot-hierarchy','hierarchy-execution','parallel-orchestration','hierarchy-live']:
 data=read('evidence/'+name+'.json');assert data['status']=='PASS',name
 for image in data.get('screenshots',[]):assert (ROOT/'evidence'/image).is_file(),image
manifest=read('dogfood-output/evidence-manifest.json')
for item in manifest['files']:
 assert hashlib.sha256((ROOT/'dogfood-output'/item['path']).read_bytes()).hexdigest()==item['sha256'],item['path']
with urllib.request.urlopen(f'http://127.0.0.1:{PORT}/api/health') as r:assert json.load(r)['status']=='running'
with urllib.request.urlopen(f'http://127.0.0.1:{PORT}/api/state') as r:s=json.load(r)
assert 'browser_logins' in s and 'reports' in s and all('models' in p for p in s['providers'])
print('PASS: acceptance artifacts, source hashes, report links and live service match.')
print('Live provider profiles:',len(s['providers']),'; bots:',len(s['bots']),'; browser logins:',len(s['browser_logins']))
