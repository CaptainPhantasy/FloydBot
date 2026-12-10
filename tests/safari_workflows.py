"""Native Safari acceptance: model library, explicit bot assignments and UI routing.
Uses isolated data and local protocol fixtures; never changes the owner's connections.
Run: python3 tests/safari_workflows.py
"""
import json, math, os, re, sys, tempfile, threading, time, subprocess
from pathlib import Path
from urllib.request import urlopen
sys.path.insert(0,str(Path(__file__).resolve().parents[1] / 'platform'))
from floydbot.safari import Client
from floydbot.server import make_server
from test_model_library import ModelFixture
from http.server import ThreadingHTTPServer
ROOT=Path(__file__).resolve().parents[1]
OUT=ROOT/'evidence'; SHOTS=OUT/'screenshots';SHOTS.mkdir(parents=True,exist_ok=True)
DIMENSIONS='return {width:innerWidth,height:innerHeight,scrollWidth:document.documentElement.scrollWidth,layoutWidth:document.documentElement.getBoundingClientRect().width,outerWidth,outerHeight,devicePixelRatio,sidebarRight:document.querySelector("#sidebar").getBoundingClientRect().right};'

class Browser:
 def __init__(self):self.client=Client();self.handle=None;self.actions=[]
 def call(self,name,args=None):
  result=json.loads(self.client.call('safari_'+name,args or {}))
  if result.get('isError'):raise RuntimeError(str(result))
  blocks=[x['text'] for x in result.get('content',[]) if x.get('type')=='text']
  try:result=json.loads('\n'.join(blocks))
  except ValueError:result={'text':'\n'.join(blocks)}
  if isinstance(result,dict) and 'successful' in result:assert result['successful']==result['requested'],result
  self.actions.append({'tool':name,'arguments':args,'result':result})
  return result
 def open(self,url):self.handle=self.call('create_tab',{'url':url})['handle'];return self.tree()
 def tree(self):return self.call('get_page_content',{'region':'entire_page','includeSelectOptions':True,'nodeIds':'interactive'})['content']
 def node(self,pattern,tree=None):
  for line in (tree or self.tree()).splitlines():
   if re.search(pattern,line):
    m=re.search(r'uid=(\d+)',line)
    if m:return m[1]
  raise AssertionError('Missing UI control '+pattern+'\n'+(tree or self.tree()))
 def act(self,*actions):return self.call('page_interactions',{'interactions':list(actions),'fullText':True})
 def click(self,text):
  tree=self.tree();node=None
  for line in tree.splitlines():
   if 'button uid=' in line and re.search(r"'[^']*"+re.escape(text)+r"'",line):node=re.search(r'uid=(\d+)',line)[1];break
  return self.act({'type':'click',**({'node':node} if node else {'text':text}),'purpose':'Use '+text,'scrollToVisible':True})
 def submit_dialog(self):
  self.call('evaluate_javascript',{'expression':"document.querySelector('#editor-form button[type=submit]').click()"})
  deadline=time.monotonic()+10
  while time.monotonic()<deadline:
   if not self.call('evaluate_javascript',{'expression':'return !!document.querySelector("#editor")?.open'}):return
   time.sleep(.1)
  raise AssertionError('Dialog did not close after Save')
 def fill(self,values):
  tree=self.tree();actions=[]
  for pattern,value in values:
   actions.append({'type':'type','node':self.node(pattern,tree),'value':value,'replaceAll':True,'purpose':'Enter owner-selected field value','scrollToVisible':True})
  return self.act(*actions)
 def select_node(self,node,label):
  return self.call('evaluate_javascript',{'expression':f'const e=[...document.querySelectorAll("select")].filter(e=>e.getClientRects().length).find(e=>[...e.options].some(o=>o.textContent==={json.dumps(label)})); const o=[...e.options].find(o=>o.textContent==={json.dumps(label)}); if(!o) throw new Error("Option not found"); e.value=o.value; e.dispatchEvent(new Event("change",{{bubbles:true}})); return e.value;'})
 def select(self,pattern,label):return self.select_node(self.node(pattern),label)
 def shot(self,name):return self.call('screenshot',{'savePath':str(SHOTS/name),'full_page':True})
 def close(self):
  try:
   if self.handle:self.call('close_tab',{'handle':self.handle})
  finally:self.client.close()

def main():
 with tempfile.TemporaryDirectory(prefix='floydbot-safari-') as tmp:
  fixture=ThreadingHTTPServer(('127.0.0.1',0),ModelFixture);server=make_server(0,Path(tmp)/'data')
  server.store.put('settings',{**server.store.get('settings','main'),'workspace':tmp})
  ModelFixture.requests=[];os.environ['FLOYDBOT_FIXTURE_KEY']='local-fixture-not-a-real-key'
  for srv in [fixture,server]:threading.Thread(target=srv.serve_forever,daemon=True).start()
  base=f'http://127.0.0.1:{server.server_port}/';b=Browser();checks=[]
  def state():
   with urlopen(base+'api/state') as r:return json.load(r)
  def check(name,ok):assert ok,name;checks.append(name);print('PASS '+name,flush=True)
  try:
   b.open(base);b.call('set_viewport_size',{'width':1440,'height':900});b.click('Models & costs')
   for kind,label,pname,models in [('openai','OpenAI-compatible (OpenAI, xAI, OpenRouter, custom)','Writer connection',['writer-a','writer-b','unavailable-model']),('anthropic','Anthropic-compatible','Planner connection',['planner-a','manual-plan'])]:
    b.click('Add provider');b.select(r'\bselect uid=',label)
    b.fill([(r'\bname=name\b',pname),(r'\bname=base_url\b',f'http://127.0.0.1:{fixture.server_port}/{kind}/v1'),(r'\bname=model\b',models[0]),(r'textarea .*Saved models','\n'.join(models)),(r'\bname=key_env\b','FLOYDBOT_FIXTURE_KEY')]);b.submit_dialog()
   s=state();check('Two providers with multiple models created through Safari UI',len(s['providers'])==2 and all(len(p['models'])>=2 for p in s['providers']))
   check('Adding providers did not choose a default',not s['settings']['provider_id'])
   b.shot('safari-model-library.png')
   # Discover the first visible provider (latest saved is Planner); all pages must appear.
   before=state();b.click('Discover models');tree=b.tree();check('Paginated Anthropic model discovery appears in the UI','planner-a' in tree and 'planner-b' in tree and '2 models imported automatically' in tree)
   b.click('Save all discovered models');check('Discovery saves a newly found model alongside manual entries',any(p['name']=='Planner connection' and set(p['models'])=={'planner-a','manual-plan','planner-b'} for p in state()['providers']));check('Discovery and saving models did not change the default',state()['settings']==before['settings'])
   b.click('My bots')
   for name,pname,model in [('Writer bot','Writer connection','writer-b'),('Planner bot','Planner connection','planner-b'),('Unavailable model bot','Writer connection','unavailable-model')]:
    b.click('New bot');b.fill([(r'\bname=name\b',name)])
    b.select(r'\bselect uid=',pname)
    b.select_node(None,model);b.submit_dialog()
   s=state();bots={x['name']:x for x in s['bots']};check('Independent bot choices saved',bots['Writer bot']['model']=='writer-b' and bots['Planner bot']['model']=='planner-b' and bots['Writer bot']['provider_id']!=bots['Planner bot']['provider_id'])
   b.shot('safari-bot-assignments.png')
   # Use an explicit owner default; assigned bots retain their choices.
   b.click('Models & costs');b.click('Use as default');default=state()['settings'];check('Default is saved only after its button is clicked',bool(default['provider_id']) and bool(default['model']))
   b.call('navigate_to_url',{'url':base});b.click('My bots');check('Provider/model choices survive browser reload','writer-b' in b.tree() and 'planner-b' in b.tree())
   after=state();check('Changing owner default preserves assigned bots',after['bots']==s['bots'])
   for name,model in [('Writer bot','writer-b'),('Planner bot','planner-b'),('Unavailable model bot','unavailable-model')]:
    b.click('New conversation');b.select(r'select .*label=Bot',name);b.fill([(r'textarea .*label=Message','Say hello')]);b.click('Send message')
    deadline=time.monotonic()+30
    while time.monotonic()<deadline:
     runs=[r for r in state()['runs'] if r['model']==model]
     if runs and runs[0]['status']!='running':break
     time.sleep(.1)
    run=runs[0];check('UI run routed to '+model,run['provider_id']==bots[name]['provider_id'] and run['model']==model and run['selection_source']=='bot')
    if model!='unavailable-model':check('UI rendered '+model+' reply','Served '+model in b.tree() and run['status']=='complete')
    else:check('Unavailable model error is visible','503' in b.tree() and run['status']=='error')
   check('Failure caused exactly one request and no fallback',[r['model'] for r in ModelFixture.requests]==['writer-b','planner-b','unavailable-model'])
   check('Failure preserved owner and bot selections',state()['settings']==default and state()['bots']==s['bots'])
   b.shot('safari-model-error.png');b.click('Models & costs')
   # The native tool sizes Safari's outer window. Calibrate against actual
   # CSS width instead of claiming the requested size is the page viewport.
   b.call('set_viewport_size',{'width':390,'height':1055});time.sleep(.3)
   dims=b.call('evaluate_javascript',{'expression':DIMENSIONS})
   b.call('set_viewport_size',{'width':round(390*dims['outerWidth']/dims['width']),'height':1055});time.sleep(.3)
   dims=b.call('evaluate_javascript',{'expression':DIMENSIONS})
   check('Mobile library has an actual 390 CSS-pixel viewport',abs(dims['width']-390)<=1)
   check('Mobile library has no horizontal overflow',dims['scrollWidth']<=math.ceil(dims['layoutWidth']))
   check('Mobile sidebar is fully offscreen after its transition',dims['sidebarRight']<=0)
   print('VIEWPORT '+json.dumps(dims),flush=True)
   b.shot('safari-model-library-phone.png')
   b.call('evaluate_javascript',{'expression':"document.querySelector('#menu').click();return true;"});time.sleep(.3);b.click('My bots');b.click('New bot')
   b.fill([(r'\bname=name\b','Mobile form check')]);b.select(r'\bselect uid=','Writer connection');b.select(r'\bselect uid=','writer-b')
   dialog=b.call('evaluate_javascript',{'expression':'const r=document.querySelector("#editor").getBoundingClientRect();return {left:r.left,right:r.right,top:r.top,bottom:r.bottom,width:innerWidth,height:innerHeight,model:document.querySelector("#editor [name=model]").value};'})
   check('Bot provider and model can be selected in mobile form',dialog['model']=='writer-b')
   check('Mobile bot dialog fits the visible viewport',dialog['left']>=0 and dialog['right']<=dialog['width'] and dialog['top']>=0 and dialog['bottom']<=dialog['height'])
   b.shot('safari-bot-form-phone.png');b.click('Cancel')
   errors=b.call('browser_console_messages',{'level_filter':['error']});print('CONSOLE '+json.dumps(errors),flush=True)
   # Console diagnostics are retained separately; functional assertions above
   # establish these requested workflows without claiming a warning-free browser.
   result={'status':'PASS','checked_at':time.time(),'browser':'Safari native MCP','scope':'Isolated UI with local OpenAI-compatible and Anthropic-compatible fixtures, not live vendor accounts','checks':checks,'providers':state()['providers'],'bots':state()['bots'],'settings':state()['settings'],'requests':[{'path':r['path'],'model':r['model'],'credential_header_present':bool(r['headers'].get('authorization') or r['headers'].get('x-api-key'))} for r in ModelFixture.requests],'viewport':dims,'mobile_dialog':dialog,'console':errors,'console_warning_count':len(errors),'screenshots':['screenshots/safari-model-library.png','screenshots/safari-bot-assignments.png','screenshots/safari-model-error.png','screenshots/safari-model-library-phone.png','screenshots/safari-bot-form-phone.png']}
   for name in ['model-library.json','bot-model-routing.json','owner-model-selection.json']:(OUT/name).write_text(json.dumps(result,indent=2)+'\n')
   (OUT/'safari-ui-actions.json').write_text(json.dumps(b.actions,indent=2)+'\n')
  except Exception as error:
   failure={'status':'FAIL','checked_at':time.time(),'checks':checks,'error':str(error)}
   for name in ['model-library.json','bot-model-routing.json','owner-model-selection.json']:(OUT/name).write_text(json.dumps(failure,indent=2)+'\n')
   (OUT/'safari-ui-actions.json').write_text(json.dumps(b.actions,indent=2)+'\n')
   print(b.tree(),flush=True);b.shot('safari-library-failure.png');raise
  finally:
   b.close()
   for srv in [fixture,server]:srv.shutdown();srv.server_close()
   server.store.close();os.environ.pop('FLOYDBOT_FIXTURE_KEY',None)
if __name__=='__main__':main()
