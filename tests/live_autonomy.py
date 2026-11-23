"""Explicit live acceptance against FLOYDBOT and its owner-approved Ollama cloud connection.

Creates one named QA bot, two scheduled check-ins and disposable output under evidence.
Pauses that bot afterward; never changes existing bot assignments or provider configuration.
"""
import json
import os
import subprocess
import time
import urllib.request
import uuid
from pathlib import Path

BASE = 'http://127.0.0.1:' + (os.environ.get('FLOYDBOT_PORT') or '8815') + '/api/'
ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / 'evidence' / 'live-autonomy'
REPORT = ROOT / 'evidence' / 'preview-live-autonomy.json'


def api(path, data=None):
    req = urllib.request.Request(BASE + path, data=None if data is None else json.dumps(data).encode(), headers={'Content-Type':'application/json'})
    with urllib.request.urlopen(req, timeout=15) as r: return json.load(r)


def wait_for(predicate, seconds=180):
    until = time.monotonic() + seconds
    while time.monotonic() < until:
        result = predicate()
        if result: return result
        time.sleep(.3)
    raise TimeoutError('Observation window ended without the requested result.')


def main():
    OUT.mkdir(parents=True, exist_ok=True)
    before = api('state')
    assert not any(r['status']=='running' for r in before['runs']), 'An owner run is active; do not restart it.'
    p = next(p for p in before['providers'] if p['kind']=='ollama' and p['base_url']=='http://127.0.0.1:11434')
    token = uuid.uuid4().hex
    target = OUT / (token + '.json')
    bot = api('bots', {'name':'QA autonomous restart proof','provider_id':p['id'],'model':p['model'],
        'instructions':'Carry out only the recurring-work instruction. Use file tools directly. Do not browse, delegate, change settings or touch unrelated files. Verify saved file contents before replying.'})
    proof = {'bot_id':bot['id'], 'provider_id':p['id'], 'model':p['model'], 'target':str(target), 'token':token, 'runs':[], 'status':'RUNNING'}
    REPORT.write_text(json.dumps(proof, indent=2))
    memory = Path(api('bot-context?id='+bot['id'])['directory']) / 'MEMORY.md'
    api('bot-context', {'id':bot['id'],'layers':{
        'bootstrap':'This is an authorized disposable autonomy check. Complete the recurring work.',
        'boot':'Read your durable memory, then do the recurring task once.',
        'memory':'',
        'heartbeat':f'Create {target} with exactly this JSON: {{"token":"{token}","phase":1}}. Then write your MEMORY.md at {memory} with exactly the token {token}. Read both saved files and verify. Reply only after these actual file actions. This is one check-in; do not schedule anything yourself.'}})
    def finished_after(exclude):
        runs = [r for r in api('state')['runs'] if r.get('bot_id')==bot['id'] and r['id'] not in exclude and r['status']!='running']
        return runs[0] if runs else None
    try:
        api('autonomy', {'bot_id':bot['id'],'enabled':True,'interval_minutes':.05,'workspace':str(OUT)})
        first = wait_for(lambda: finished_after(set()))
        api('autonomy', {'bot_id':bot['id'],'enabled':False})
        proof['runs'].append(first)
        assert first['status']=='complete', first.get('error')
        assert json.loads(target.read_text())=={'token':token,'phase':1}
        assert memory.read_text().strip()==token
        assert first['model']==p['model'] and first['trigger']=='heartbeat'
        api('bot-context', {'id':bot['id'],'layers':{'heartbeat':f'Read your durable MEMORY.md file at {memory}. It contains a verification token. Write {target} as JSON with exactly two fields: token equal to the saved token you read from memory, and phase equal to 2. Do not invent the token. Read the output back to verify and then reply. Touch no other files.'}})
        second_job = api('autonomy', {'bot_id':bot['id'],'enabled':True,'interval_minutes':.25,'workspace':str(OUT)})
        old_pid = api('health')['pid']
        subprocess.run(['/bin/launchctl','kickstart','-k',f'gui/{os.getuid()}/com.floyd.floydbot'],check=True)
        def ready():
            try:
                h=api('health'); return h if h['pid']!=old_pid and h.get('scheduler_last_tick') else None
            except OSError:return None
        health=wait_for(ready,30)
        restored=next(j for j in api('state')['heartbeats'] if j['id']==bot['id'])
        assert restored['enabled'] and restored['next_run']==second_job['next_run']
        proof['restart']={'old_pid':old_pid,'new_pid':health['pid'],'job_before':second_job,'job_after':restored}
        second=wait_for(lambda:finished_after({first['id']}))
        api('autonomy',{'bot_id':bot['id'],'enabled':False})
        proof['runs'].append(second)
        assert second['status']=='complete',second.get('error')
        assert json.loads(target.read_text())=={'token':token,'phase':2}
        assert second['model']==p['model']
        assert second['started']>=first['finished']
        proof['final_file']=json.loads(target.read_text())
        proof['context_state']=api('bot-context?id='+bot['id'])['state']
        proof['conversations']=[api('chats/'+r['chat_id']) for r in proof['runs']]
        proof['status']='PASS'
        proof['scope']='Two real scheduled Ollama cloud check-ins, actual file writes and memory recovery across a service restart. Not a 24-hour soak test or live OpenAI/Anthropic cache hit test.'
    finally:
        api('autonomy',{'bot_id':bot['id'],'enabled':False})
        proof['paused']=True
        REPORT.write_text(json.dumps(proof,indent=2)+'\n')
    print(json.dumps({'status':proof['status'],'bot_id':bot['id'],'runs':[r['id'] for r in proof['runs']],'report':str(REPORT)}))


if __name__=='__main__': main()
