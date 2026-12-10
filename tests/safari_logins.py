"""Owner-selected logins through Safari UI, a local form and disposable Keychain data.
No personal profile, saved password or real website account is used.
"""
import json,os,secrets,subprocess,sys,tempfile,threading,time,urllib.parse
from pathlib import Path
from http.server import BaseHTTPRequestHandler,ThreadingHTTPServer
from unittest.mock import patch
sys.path.insert(0,str(Path(__file__).resolve().parents[1] / 'platform'))
from floydbot.server import make_server
from floydbot import logins
from safari_workflows import Browser,ROOT,OUT

CSP="default-src 'self'; script-src 'self'; style-src 'self'; connect-src 'self'; img-src 'self' data:; frame-ancestors 'none'"
HTML='<!doctype html><html><meta name="viewport" content="width=device-width"><title>Disposable login check</title><body><h1>Disposable login check</h1><form method="post"><label>Username<input name="username" autocomplete="username"></label><label>Password<input type="password" name="password" autocomplete="off"></label><button type="submit">Sign in locally</button></form></body></html>'
def automation_pids():
 lines=subprocess.check_output(['ps','-Ao','pid,args'],text=True).splitlines()
 return {int(l.strip().split(None,1)[0]) for l in lines if '/Safari.app/Contents/MacOS/Safari ' in l and l.rstrip().endswith('--automation')}

def main():
 secret=secrets.token_urlsafe(30);username='disposable-test-user';submissions=[];checks=[];created=[];b=Browser();before=automation_pids();owned=set();stages=[]
 def check(name,condition):assert condition,name;checks.append(name);print('PASS '+name,flush=True)
 class Handler(BaseHTTPRequestHandler):
  def log_message(self,*a):pass
  def do_GET(self):
   self.send_response(200);self.send_header('Content-Type','text/html');self.send_header('Content-Security-Policy',CSP);self.end_headers();self.wfile.write(HTML.encode())
  def do_POST(self):
   data=urllib.parse.parse_qs(self.rfile.read(int(self.headers['Content-Length'])).decode())
   valid=data.get('username')==[username] and data.get('password')==[secret]
   submissions.append({'valid':valid,'path':self.path})
   self.send_response(200);self.send_header('Content-Type','text/html');self.end_headers();self.wfile.write(b'<h1>Disposable login accepted</h1>' if valid else b'<h1>Login rejected</h1>')
 with tempfile.TemporaryDirectory(prefix='floydbot-logins-') as tmp:
  app=make_server(0,Path(tmp)/'data');app.store.put('settings',{**app.store.get('settings','main'),'workspace':tmp})
  fixture=ThreadingHTTPServer(('127.0.0.1',0),Handler)
  for s in [app,fixture]:threading.Thread(target=s.serve_forever,daemon=True).start()
  url=f'http://127.0.0.1:{fixture.server_port}';appurl=f'http://127.0.0.1:{app.server_port}/'
  result=None
  try:
   b.open(url);owned=automation_pids()-before
   stages.append({'stage':'static page before viewport change','messages':b.call('browser_console_messages',{'level_filter':['error']})})
   b.call('set_viewport_size',{'width':1440,'height':900});time.sleep(.3)
   stages.append({'stage':'static page after viewport change','messages':b.call('browser_console_messages',{'level_filter':['error']})})
   b.call('set_viewport_size',{'width':488,'height':1049});time.sleep(.3)
   stages.append({'stage':'static page after mobile viewport change','messages':b.call('browser_console_messages',{'level_filter':['error']})})
   b.call('set_viewport_size',{'width':1440,'height':900});time.sleep(.3)
   b.call('navigate_to_url',{'url':appurl});b.click('Settings & connections');b.click('Choose browser logins');b.click('Add login')
   b.fill([(r'\bname=name\b','Disposable login verification'),(r'\bname=origin\b',url),(r'\bname=username\b',username)])
   password_node=b.node(r'input .*\bname=password\b')
   # Do not retain the password in Browser.actions or any saved evidence.
   raw=json.loads(b.client.call('safari_page_interactions',{'interactions':[{'type':'type','node':password_node,'value':secret,'replaceAll':True,'purpose':'Enter disposable test credential','scrollToVisible':True}]}))
   assert not raw.get('isError'),'Native dummy credential entry failed'
   b.submit_dialog();records=app.store.all('browser_logins');created.extend(r['id'] for r in records);check('Login created through UI starts disabled',len(records)==1 and not records[0]['enabled'] and records[0]['has_password'])
   identity=records[0]['id'];check('Disabled login is not offered to bots',json.loads(logins.execute('safari_saved_logins',{},app.store,b.client))==[])
   with patch.object(logins,'get_secret',side_effect=AssertionError('Disabled login attempted credential access')):
    try:logins.execute('safari_use_login',{'login_id':identity},app.store,b.client);raise AssertionError('Disabled login was accepted')
    except ValueError as e:check('Disabled login is rejected before credential lookup','not enabled' in str(e))
   checkbox=b.node(r'input checkbox .*uid=');b.act({'type':'click','node':checkbox,'purpose':'Owner enables this disposable login','scrollToVisible':True})
   check('Owner can enable login through checkbox',app.store.get('browser_logins',identity)['enabled'])
   allowed=json.loads(logins.execute('safari_saved_logins',{},app.store,b.client));check('Only enabled login metadata is offered',[x['id'] for x in allowed]==[identity] and secret not in json.dumps(allowed))
   b.shot('safari-selected-logins.png')
   b.call('navigate_to_url',{'url':url+'/'})
   reply=logins.execute('safari_use_login',{'login_id':identity},app.store,b.client)
   for _ in range(30):
    if submissions:break
    time.sleep(.1)
   check('Enabled login submits correct credentials to the local website',submissions==[{'valid':True,'path':'/'}])
   check('Browser shows successful sign-in','Disposable login accepted' in b.tree())
   from urllib.request import urlopen
   with urlopen(appurl+'api/state') as response:state_text=response.read().decode()
   check('Password absent from API state and tool reply',secret not in state_text and secret not in reply and 'password' not in json.loads(reply))
   b.call('navigate_to_url',{'url':f'http://localhost:{fixture.server_port}/'})
   with patch.object(logins,'get_secret',side_effect=AssertionError('Wrong origin attempted credential access')):
    try:logins.execute('safari_use_login',{'login_id':identity},app.store,b.client);raise AssertionError('Wrong origin accepted')
    except ValueError as e:check('Different website rejected before credential lookup','only enabled for' in str(e))
   check('Wrong website receives no credential submission',len(submissions)==1)
   b.call('navigate_to_url',{'url':appurl});b.click('Settings & connections');b.click('Choose browser logins')
   checkbox=b.node(r'input checkbox .*uid=');b.act({'type':'click','node':checkbox,'purpose':'Owner withdraws access to this login','scrollToVisible':True})
   check('Owner can disable login again',not app.store.get('browser_logins',identity)['enabled'] and json.loads(logins.execute('safari_saved_logins',{},app.store,b.client))==[])
   with patch.object(logins,'get_secret',side_effect=AssertionError('Revoked login attempted credential access')):
    try:logins.execute('safari_use_login',{'login_id':identity},app.store,b.client);raise AssertionError('Revoked login accepted')
    except ValueError as e:check('Revoked login cannot be filled again','not enabled' in str(e))
   b.shot('safari-login-disabled.png')
   result={'status':'PASS','checked_at':time.time(),'checks':checks,'scope':'Isolated local app, native Safari automation and disposable generated Keychain password; no personal credentials or profiles accessed','submissions':submissions,'password_saved_in_evidence':False,'selection_after_test':'disabled','screenshots':['screenshots/safari-selected-logins.png','screenshots/safari-login-disabled.png'],'limits':['Disabling future filling does not sign out an already authenticated website.','This proves the dedicated login tool and app UI; unrestricted owner-account shell access is a separate boundary.']}
  finally:
   b.close()
   (OUT/'safari-console-diagnostic.json').write_text(json.dumps({'fixture_html':HTML,'fixture_csp':CSP,'application_script_count':0,'application_stylesheet_count':0,'stages':stages,'owned_automation_pids':sorted(owned),'owned_processes_exited':not bool(owned&automation_pids())},indent=2)+'\n')
   for s in [app,fixture]:s.shutdown();s.server_close()
   # Cleanup only records created in this isolated test store.
   created=list(set(created+[r['id'] for r in app.store.all('browser_logins')]))
   for identity in created:
    subprocess.run(['/usr/bin/security','delete-generic-password','-s',logins.SERVICE,'-a',identity],capture_output=True,check=True)
   app.store.close()
  for _ in range(30):
   after=automation_pids()
   if not owned&after:break
   time.sleep(.1)
  check('One owned automation app exits when the client closes',len(owned)==1 and not owned&after)
  check('Disposable Keychain record removed',all(subprocess.run(['/usr/bin/security','find-generic-password','-s',logins.SERVICE,'-a',i],capture_output=True).returncode!=0 for i in created))
  result['lifecycle']={'owned_automation_pids':sorted(owned),'owned_processes_exited':not bool(owned&after)}
  (OUT/'password-selection.json').write_text(json.dumps(result,indent=2)+'\n')
  diagnostic={'status':'PASS','checked_at':time.time(),'fixture_html':HTML,'fixture_csp':CSP,'application_script_count':0,'application_stylesheet_count':0,'stages':stages,'owned_automation_pids':sorted(owned),'owned_processes_exited':not bool(owned&after)}
  (OUT/'safari-console-diagnostic.json').write_text(json.dumps(diagnostic,indent=2)+'\n')
  print(json.dumps({'checks':len(checks),'owned_automation_pids':sorted(owned),'console_stages':stages},indent=2),flush=True)
if __name__=='__main__':main()
