"""Real Ollama hierarchy run, initiated in Safari, using disposable app data.
Reuses only the owner's existing approved connection and selected model.
"""
import json,os,sys,tempfile,threading,time,urllib.request
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1] / 'platform'))
from floydbot.server import make_server
from floydbot import bots
from floydbot.providers import selection
from floydbot.store import uid
from safari_workflows import Browser, ROOT, OUT
PORT=os.environ.get('FLOYDBOT_PORT') or '8815'


def main():
 with urllib.request.urlopen(f'http://127.0.0.1:{PORT}/api/state') as response:owner=json.load(response)
 selected=owner['settings']['provider_id']
 provider=next(p for p in owner['providers'] if p['id']==selected)
 model=owner['settings'].get('model') or provider['model']
 assert provider['kind']=='ollama' and provider['base_url'].startswith('http://127.0.0.1:'),'This test reuses only the approved local Ollama connection.'
 with tempfile.TemporaryDirectory(prefix='floydbot-live-team-') as directory:
  server=make_server(0,Path(directory)/'data');store=server.store
  store.put('settings',{**store.get('settings','main'),'workspace':directory,'provider_id':provider['id'],'model':model})
  store.put('providers',provider)
  lead=bots.save(store,{'name':'Delivery orchestrator','provider_id':provider['id'],'model':model,'is_orchestrator':True,'instructions':'Own the complete result. Delegate independent work in parallel. Independently inspect and verify the actual files before handing off. Keep this small verification task concise.'})
  workers=[]
  for name,instructions in [('Left specialist','Write the requested left artifact exactly. Use write_file and report the path and contents.'),('Right specialist','Write the requested right artifact exactly. Use write_file and report the path and contents.')]:
   workers.append(bots.save(store,{'name':name,'provider_id':provider['id'],'model':model,'instructions':instructions,'orchestrator_id':lead['id'],'report_only_to_orchestrator':True}))
  threading.Thread(target=server.serve_forever,daemon=True).start()
  b=Browser();started=time.time()
  try:
   b.open(f'http://127.0.0.1:{server.server_port}/');b.call('set_viewport_size',{'width':1440,'height':900})
   b.select(r'select .*label=Bot','Delivery orchestrator')
   prompt='Use your team to produce a tiny verified deliverable. First list_team. Then use ONE delegate_tasks call with two tasks, so both specialists run in parallel: Left specialist writes left.txt containing exactly LEFT; Right specialist writes right.txt containing exactly RIGHT. After BOTH report, independently read both files yourself with read_file. Use run_command to assert both exact contents and create final.txt containing exactly LEFT + RIGHT (one space on each side of the plus, no newline). The command must print VERIFIED. Fix any mismatch before finishing. In your final reply give final.txt, its exact contents, and the observed check result. Do not browse or modify any other files.'
   b.fill([(r'textarea .*label=Message',prompt)]);b.click('Send message')
   deadline=time.monotonic()+600;run=None
   while time.monotonic()<deadline:
    run=next((r for r in store.all('runs') if r.get('bot_id')==lead['id']),None)
    if run and run['status']!='running':break
    time.sleep(.5)
   assert run and run['status']=='complete',run
   final=Path(directory)/'final.txt';assert final.read_text()=='LEFT + RIGHT',final.read_text() if final.exists() else 'missing final file'
   children=[r for r in store.all('runs') if r.get('parent_run_id')==run['id']]
   assert len(children)>=2,children
   first=sorted(children,key=lambda r:r['started'])[:2]
   overlap=min(r['finished'] for r in first)-max(r['started'] for r in first)
   assert overlap>0,first
   messages=store.messages(run['chat_id'])
   calls=[c for m in messages for c in m.get('tool_calls',[])]
   names=[c['function']['name'] for c in calls]
   assert names.count('read_file')>=2 and 'delegate_tasks' in names and 'run_command' in names,names
   verification=[json.loads(m['content']) for m in messages if m.get('name')=='run_command']
   assert any(v.get('exit_code')==0 and 'VERIFIED' in v.get('output','') for v in verification),verification
   assert all(r['model']==model and r['provider_id']==provider['id'] for r in [run]+children)
   reports=store.all('reports');assert len(reports)==len(children) and all(r['orchestrator_id']==lead['id'] for r in reports)
   # Let the UI's regular polling display the completed handoff.
   time.sleep(.7);tree=b.tree();assert 'LEFT + RIGHT' in tree and 'VERIFIED' in tree,tree
   b.shot('hierarchy-live-deliverable.png');b.click('My bots');tree=b.tree()
   assert 'Work reports' in tree and 'Delivery orchestrator' in tree,tree
   b.shot('hierarchy-live-team.png')
   proof={'status':'PASS','checked_at':time.time(),'scope':'Real existing owner-selected Ollama cloud model, isolated app data; message sent through Safari UI','provider':provider['name'],'model':model,'run':run,'children':children,'reports':reports,'parallel_overlap_seconds':overlap,'parent_tools':names,'verification_commands':verification,'final_file_contents':final.read_text(),'messages':messages,'screenshots':['screenshots/hierarchy-live-deliverable.png','screenshots/hierarchy-live-team.png']}
   (OUT/'hierarchy-live.json').write_text(json.dumps(proof,indent=2)+'\n')
   print(json.dumps({'status':'PASS','model':model,'child_runs':len(children),'overlap_seconds':overlap,'tools':names,'final':final.read_text()},indent=2),flush=True)
  finally:
   for identity in list(server.engine.active):server.engine.stop(identity)
   b.close();server.shutdown();server.server_close()
   deadline=time.monotonic()+10
   while server.engine.active and time.monotonic()<deadline:time.sleep(.1)
   store.close()
 with urllib.request.urlopen(f'http://127.0.0.1:{PORT}/api/state') as response:after=json.load(response)
 assert after['settings']==owner['settings'] and after['bots']==owner['bots'] and after['providers']==owner['providers'],'Owner settings changed during isolated proof'

if __name__=='__main__':main()
