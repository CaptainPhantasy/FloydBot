"""Native Safari acceptance for bot avatars, roles, assignments and report inbox.
Uses isolated app state and local model fixtures, with one Safari connection.
"""
import base64,hashlib,io,json,math,re,sys,tempfile,threading,time
from pathlib import Path
from http.server import ThreadingHTTPServer
from PIL import Image,ImageDraw
sys.path.insert(0,str(Path(__file__).resolve().parents[1] / 'platform'))
from floydbot.server import make_server
from safari_workflows import Browser,ROOT,OUT,DIMENSIONS
from safari_logins import automation_pids
from test_model_library import ModelFixture


def main():
 checks=[];shots=[];b=Browser();before=automation_pids();owned=set();snapshots={}
 def check(name,condition):assert condition,name;checks.append(name);print('PASS '+name,flush=True)
 def shot(name):b.shot(name);shots.append('screenshots/'+name)
 def evaluate(script):return b.call('evaluate_javascript',{'expression':script})
 def click_named_attribute(attribute,value):
  # Native content was read before each action. Attribute identity disambiguates
  # the rendered controls that share the same visible label across bot cards.
  b.tree();return evaluate(f'const e=document.querySelector("[{attribute}=\\"{value}\\"]"); if(!e)throw Error("Rendered control missing"); e.click();return true;')
 def wait_ui(expression):
  for _ in range(40):
   if evaluate('return '+expression+';'):return
   time.sleep(.1)
  raise AssertionError('UI did not reach expected visible state: '+expression)
 def checkbox(name):
  return b.act({'type':'click','node':b.node(r'input checkbox .*\bname='+re.escape(name)+r'\b'),'purpose':'Owner changes '+name,'scrollToVisible':True})
 def edit(identity):click_named_attribute('data-edit-bot',identity)
 def choose(name,label):
  b.tree();return evaluate(f'const e=document.querySelector("#editor [name={name}]");const o=[...e.options].find(o=>o.textContent==={json.dumps(label)});if(!o)throw Error("Missing owner choice");e.value=o.value;e.dispatchEvent(new Event("change",{{bubbles:true}}));return e.value;')
 def avatar(mime):
  im=Image.new('RGB',(64,64),(130,190,83) if mime=='image/png' else (100,144,210));ImageDraw.Draw(im).text((18,20),'F',fill=(10,20,10))
  buf=io.BytesIO();im.save(buf,format='PNG' if mime=='image/png' else 'JPEG');data=buf.getvalue();encoded=base64.b64encode(data).decode();name='owner-avatar.png' if mime=='image/png' else 'owner-avatar.jpg'
  b.tree();evaluate('const bytes=Uint8Array.from(atob('+json.dumps(encoded)+'),c=>c.charCodeAt(0));const file=new File([bytes],'+json.dumps(name)+',{type:'+json.dumps(mime)+'});const dt=new DataTransfer();dt.items.add(file);const input=document.querySelector("#bot-avatar-file");input.files=dt.files;input.dispatchEvent(new Event("change",{bubbles:true}));return {filename:input.files[0].name,type:input.files[0].type};')
  for _ in range(30):
   preview=evaluate('const i=document.querySelector("#avatar-preview img");return {ready:!!i&&i.complete&&i.naturalWidth===64,src:i?.src||"",status:document.querySelector("#avatar-status").textContent};')
   if preview['ready']:break
   time.sleep(.1)
  expected='data:'+mime+';base64,'+encoded
  check(mime+' file input produces decoded preview',preview['ready'] and preview['src']==expected and name in preview['status'])
  evaluate('document.querySelector("#avatar-preview").scrollIntoView({block:"center"});return true;')
  shot('hierarchy-avatar-'+('png' if mime=='image/png' else 'jpeg')+'-preview.png')
  return expected
 with tempfile.TemporaryDirectory(prefix='floydbot-hierarchy-') as tmp:
  app=make_server(0,Path(tmp)/'data');fixture=ThreadingHTTPServer(('127.0.0.1',0),ModelFixture)
  ModelFixture.requests=[]
  app.store.put('settings',{**app.store.get('settings','main'),'workspace':tmp})
  for p in [{'id':'writer-api','name':'Writer API','kind':'openai','model':'writer-a','models':['writer-a','writer-b'],'base_url':f'http://127.0.0.1:{fixture.server_port}/openai/v1'}, {'id':'planner-api','name':'Planner API','kind':'anthropic','model':'planner-a','models':['planner-a','planner-b'],'base_url':f'http://127.0.0.1:{fixture.server_port}/anthropic/v1'}]:app.store.put('providers',p)
  for server in [app,fixture]:threading.Thread(target=server.serve_forever,daemon=True).start()
  url=f'http://127.0.0.1:{app.server_port}/'
  def getbot(name):return next(x for x in app.store.all('bots') if x['name']==name)
  def botdict():return {x['id']:x for x in app.store.all('bots')}
  def create(name,provider,model,instructions,role=False,parent=None,exclusive=False,mime=None):
   b.click('New bot');b.fill([(r'\bname=name\b',name)]);choose('provider_id',provider);choose('model',model)
   if role:checkbox('is_orchestrator')
   if parent:choose('orchestrator_id',parent)
   if exclusive:checkbox('report_only_to_orchestrator')
   b.fill([(r'textarea .*Instructions',instructions)])
   image=avatar(mime) if mime else ''
   b.submit_dialog();saved=getbot(name);assert saved['avatar']==image or saved['avatar'].startswith('/media/')
   return saved
  def run_direct(bot):
   click_named_attribute('data-talk-bot',bot['id']);wait_ui('!document.querySelector("#chat-view").hidden && document.querySelector("#prompt").getClientRects().length>0');b.fill([(r'textarea .*label=Message','Say hello for hierarchy UI verification')]);b.click('Send message')
   for _ in range(100):
    runs=[r for r in app.store.all('runs') if r.get('bot_id')==bot['id']]
    if runs and runs[0]['status']!='running':break
    time.sleep(.05)
   run=runs[0];wait_ui('document.querySelector("#conversation").textContent.includes('+json.dumps('Served '+bot['model'])+')');check('Direct conversation uses '+bot['model'],run['status']=='complete' and run['model']==bot['model'] and 'Served '+bot['model'] in b.tree());b.click('My bots');return run
  try:
   b.open(url);owned=automation_pids()-before;b.call('set_viewport_size',{'width':1440,'height':900});b.click('My bots')
   a=create('Alpha orchestrator','Writer API','writer-a','Own the complete writing deliverable.',role=True)
   z=create('Beta orchestrator','Planner API','planner-a','Own the complete planning deliverable.',role=True)
   w=create('Writer specialist','Writer API','writer-b','Write concrete documentation.',parent=a['name'],exclusive=True,mime='image/png')
   p=create('Planner specialist','Planner API','planner-b','Plan work in clear steps.',parent=a['name'],mime='image/jpeg')
   check('Owner creates two orchestrators and independently modeled specialists',a['is_orchestrator'] and z['is_orchestrator'] and w['provider_id']!=p['provider_id'] and w['model']=='writer-b' and p['model']=='planner-b')
   check('Reporting-only option persists',w['report_only_to_orchestrator'] and not p['report_only_to_orchestrator'])
   hierarchy=evaluate('return [...document.querySelectorAll("[data-bot-card]")].map(e=>({id:e.dataset.botCard,parent:e.closest("li").parentElement.closest("li")?.querySelector(":scope > [data-bot-card]")?.dataset.botCard||""}));')
   parents={x['id']:x['parent'] for x in hierarchy};check('Rendered tree nests both specialists under Alpha',parents[w['id']]==a['id'] and parents[p['id']]==a['id'])
   snapshots['initial']=botdict();shot('hierarchy-desktop.png')
   edit(w['id']);options=evaluate('return [...document.querySelector("#editor [name=orchestrator_id]").options].map(o=>o.textContent);')
   check('Reports-to choices contain only designated orchestrators',set(options)=={'Independent · no orchestrator',a['name'],z['name']})
   b.fill([(r'\bname=name\b','Documentation specialist'),(r'textarea .*Instructions','Write and verify the requested documentation.')]);b.submit_dialog();w=getbot('Documentation specialist')
   check('Rename and specialty instructions persist without changing model/avatar',w['instructions']=='Write and verify the requested documentation.' and w['model']=='writer-b' and w['avatar']==snapshots['initial'][w['id']]['avatar'])
   b.call('navigate_to_url',{'url':url});b.click('My bots')
   images=evaluate('return [...document.querySelectorAll("[data-bot-card] img")].map(i=>({id:i.closest("[data-bot-card]").dataset.botCard,loaded:i.complete&&i.naturalWidth===64,src:i.src}));')
   check('PNG and JPEG avatars render after reload',len(images)==2 and all(i['loaded'] and i['src']==botdict()[i['id']]['avatar'] for i in images))
   edit(a['id']);options=evaluate('return [...document.querySelector("#editor [name=orchestrator_id]").options].map(o=>o.textContent);')
   check('An orchestrator cannot select itself from its own reporting menu',set(options)=={'Independent · no orchestrator',z['name']});b.click('Cancel')
   edit(w['id']);choose('orchestrator_id',z['name']);b.submit_dialog();w=getbot(w['name'])
   check('Owner can reassign a specialist while preserving its model',w['orchestrator_id']==z['id'] and w['model']=='writer-b' and w['report_only_to_orchestrator'])
   edit(p['id']);choose('orchestrator_id','Independent · no orchestrator');b.submit_dialog();p=getbot(p['name'])
   check('Independent selection clears reporting-only setting',not p['orchestrator_id'] and not p['report_only_to_orchestrator'])
   prun=run_direct(p);check('Independent work produces no orchestrator report',not app.store.get('reports',prun['id']))
   wrun=run_direct(w);report=app.store.get('reports',wrun['id'])
   check('Direct specialist work reports to its assigned orchestrator',bool(report) and report['orchestrator_id']==z['id'] and report['worker_bot_id']==w['id'] and 'Served writer-b' in report['content'])
   b.click('Work reports (1)');tree=b.tree();check('Orchestrator inbox displays the specialist result','Served writer-b' in tree and 'Documentation specialist' in tree);shot('hierarchy-report-inbox.png')
   click_named_attribute('data-report-chat',wrun['chat_id']);wait_ui('!document.querySelector("#chat-view").hidden && document.querySelector("#conversation").textContent.includes("Served writer-b")');check('Inspect work opens the actual specialist conversation','Served writer-b' in b.tree());b.click('My bots')
   edit(z['id']);checkbox('is_orchestrator');check('Role removal explains the child assignment change','makes its 1 assigned bot independent' in b.tree());b.submit_dialog()
   w=getbot(w['name']);z=getbot(z['name'])
   check('Removing orchestrator role makes its child independent',not z['is_orchestrator'] and not w['orchestrator_id'] and not w['report_only_to_orchestrator'])
   check('Demotion preserves child identity, instructions, model and avatar',w['name']=='Documentation specialist' and w['instructions']=='Write and verify the requested documentation.' and w['model']=='writer-b' and w['avatar']==snapshots['initial'][w['id']]['avatar'])
   snapshots['final']=botdict();shot('hierarchy-demoted.png')
   desktop=evaluate(DIMENSIONS);check('Desktop bot tree fits without horizontal overflow',desktop['scrollWidth']<=math.ceil(desktop['layoutWidth']))
   b.call('set_viewport_size',{'width':390,'height':1055});time.sleep(.3);dims=evaluate(DIMENSIONS)
   b.call('set_viewport_size',{'width':round(390*dims['outerWidth']/dims['width']),'height':1055});time.sleep(.3);mobile=evaluate(DIMENSIONS)
   check('Mobile bot tree fits measured 390 CSS pixels',abs(mobile['width']-390)<=1 and mobile['scrollWidth']<=math.ceil(mobile['layoutWidth']) and mobile['sidebarRight']<=0);shot('hierarchy-mobile.png')
   edit(w['id']);dialog=evaluate('const r=document.querySelector("#editor").getBoundingClientRect();return {left:r.left,right:r.right,top:r.top,bottom:r.bottom,width:innerWidth,height:innerHeight,scrollWidth:document.querySelector("#editor").scrollWidth,clientWidth:document.querySelector("#editor").clientWidth};')
   check('Bot editor fits mobile width and height',dialog['left']>=0 and dialog['right']<=dialog['width']+1 and dialog['top']>=0 and dialog['bottom']<=dialog['height']+1 and dialog['scrollWidth']<=dialog['clientWidth']);shot('hierarchy-edit-mobile.png');b.click('Cancel')
   console=b.call('browser_console_messages',{'level_filter':['error']})
   result={'status':'PASS','checked_at':time.time(),'scope':'One isolated app, local OpenAI/Anthropic protocol fixtures, native Safari UI; no live account or owner configuration changed. Parallel orchestration engine verification is separate.','checks':checks,'snapshots':snapshots,'model_requests':[{'path':r['path'],'model':r['model']} for r in ModelFixture.requests],'reports':app.store.all('reports'),'desktop':desktop,'mobile':mobile,'mobile_dialog':dialog,'console':console,'screenshots':shots,'actions':'hierarchy-ui-actions.json','avatar_upload_method':'Real file input change with DataTransfer/File, followed by application FileReader and Image.decode; picker UI not used.'}
   for name in ['bot-controls.json','bot-hierarchy.json']:(OUT/name).write_text(json.dumps(result,indent=2)+'\n')
   (OUT/'hierarchy-ui-actions.json').write_text(json.dumps(b.actions,indent=2)+'\n')
  except Exception as e:
   print(b.tree(),flush=True);(OUT/'hierarchy-ui-failure.json').write_text(json.dumps({'status':'FAIL','checks':checks,'error':str(e),'actions':b.actions},indent=2)+'\n');shot('hierarchy-failure.png');raise
  finally:
   b.close()
   for server in [app,fixture]:server.shutdown();server.server_close()
   app.store.close()
 after=automation_pids();check('Owned Safari automation app exits after test',len(owned)==1 and not owned&after)
 for name in ['bot-controls.json','bot-hierarchy.json']:
  p=OUT/name;d=json.loads(p.read_text());d['checks']=checks;d['lifecycle']={'owned_automation_pids':sorted(owned),'owned_processes_exited':not bool(owned&after)};p.write_text(json.dumps(d,indent=2)+'\n')
 print('Verified',len(checks),'checks with one Safari automation session.',flush=True)
if __name__=='__main__':main()
