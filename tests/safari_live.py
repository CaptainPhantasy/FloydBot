"""Live acceptance using the owner's explicitly approved Ollama connection.
Creates one named verification bot/chat and a local-only browser form fixture.
"""
import json,os,sys,subprocess,threading,time,urllib.parse,urllib.request,tempfile
from pathlib import Path
from http.server import BaseHTTPRequestHandler,ThreadingHTTPServer
sys.path.insert(0,str(Path(__file__).resolve().parents[1] / 'platform'))
from safari_workflows import Browser,ROOT,OUT
BASE='http://127.0.0.1:'+(os.environ.get('FLOYDBOT_PORT') or '8815')+'/'
TEXT='FLOYDBOT Safari form control verified'
received=[]
class Form(BaseHTTPRequestHandler):
 def log_message(self,*a):pass
 def do_GET(self):
  html='''<!doctype html><html><meta name="viewport" content="width=device-width"><title>FLOYDBOT browser check</title><style>body{font:20px system-ui;padding:40px;background:#101716;color:#eff6e8}input,button{font:inherit;padding:12px;margin:12px}</style><h1>Local browser verification</h1><form method="post"><label>Message <input name="message"></label><button>Save message</button></form></html>'''
  self.send_response(200);self.send_header('Content-Type','text/html');self.end_headers();self.wfile.write(html.encode())
 def do_POST(self):
  data=urllib.parse.parse_qs(self.rfile.read(int(self.headers['Content-Length'])).decode());received.append(data)
  text=data.get('message',[''])[0];(ROOT/'workspace/safari-form-check.txt').write_text(text)
  self.send_response(200);self.send_header('Content-Type','text/html');self.end_headers();self.wfile.write(('<html><title>Browser check saved</title><h1>Saved successfully</h1><p>'+text+'</p></html>').encode())
def state():
 with urllib.request.urlopen(BASE+'api/state') as r:return json.load(r)
def main():
 (ROOT/'workspace').mkdir(parents=True,exist_ok=True)
 initial=state();assert not any(r['status']=='running' for r in initial['runs']),'Wait for current owner runs before restarting service'
 subprocess.run(['launchctl','kickstart','-k',f'gui/{os.getuid()}/com.floyd.floydbot'],check=True)
 for _ in range(50):
  try:s=state();break
  except OSError:time.sleep(.1)
 provider=next(p for p in s['providers'] if p['kind']=='ollama' and p.get('model')=='deepseek-v4.1-flash:cloud')
 fixture=ThreadingHTTPServer(('127.0.0.1',0),Form);threading.Thread(target=fixture.serve_forever,daemon=True).start()
 build=tempfile.TemporaryDirectory(prefix='floydbot-focus-');observer=Path(build.name)/'observer'
 subprocess.run(['/usr/bin/swiftc',str(ROOT/'tests/focus_observer.swift'),'-o',str(observer)],check=True)
 b=Browser();monitor=None;focusfile=None
 try:
  b.open(BASE);b.call('set_viewport_size',{'width':1440,'height':900});b.click('My bots');b.click('New bot')
  b.fill([(r'\bname=name\b','Safari verification bot')]);b.select(r'\bselect uid=',provider['name']);b.select(r'\bselect uid=',provider['model']);b.submit_dialog()
  b.click('New conversation');b.select(r'select .*label=Bot','Safari verification bot')
  shot=OUT/'screenshots/safari-agent-result.png'
  prompt=f'Use only your Safari browser tools for this browser check. Open http://127.0.0.1:{fixture.server_port}/ in a new Safari tab, read the page, enter exactly "{TEXT}" in the Message field, click Save message, and read the resulting confirmation. Take a screenshot of the result and save it to {shot}. Report the observed confirmation. Do not use run_command, fetch_url or file tools for this check.'
  b.fill([(r'textarea .*label=Message',prompt)])
  # Establish another foreground app before any tested browser action. The
  # observer samples the physical pointer and foreground app without injecting input.
  subprocess.run(['/usr/bin/osascript','-e','tell application "Google Chrome" to activate'],check=True)
  focusfile=(OUT/'safari-focus-samples.jsonl').open('w');monitor=subprocess.Popen([str(observer)],stdout=focusfile)
  time.sleep(.3);started=time.time();b.click('Send message');ids={r['id'] for r in s['runs']}
  deadline=time.monotonic()+180;run=None
  while time.monotonic()<deadline:
   candidates=[r for r in state()['runs'] if r['id'] not in ids]
   run=next((r for r in candidates if r['model']==provider['model']),None)
   if run and run['status']!='running':break
   time.sleep(.5)
  assert run and run['status']=='complete',run
  finished=time.time();monitor.terminate();monitor.wait();focusfile.close()
  with urllib.request.urlopen(BASE+'api/chats/'+run['chat_id']) as r:chat=json.load(r)
  tools=[t['function']['name'] for m in chat['messages'] for t in m.get('tool_calls',[])]
  assert received and received[-1]['message']==[TEXT],received
  assert 'safari_page_interactions' in tools and 'safari_screenshot' in tools,tools
  assert not any(n in tools for n in ['run_command','fetch_url','write_file']),tools
  assert shot.read_bytes()[:8]==b'\x89PNG\r\n\x1a\n'
  samples=[json.loads(x) for x in (OUT/'safari-focus-samples.jsonl').read_text().splitlines()]
  during=[x for x in samples if started<=x['time']<=finished]
  apps=sorted({x['app'] for x in during});positions={(x['x'],x['y']) for x in during}
  result={'status':'PASS','checked_at':time.time(),'driver':'/usr/bin/safaridriver --mcp','version':subprocess.check_output(['/usr/bin/safaridriver','--version'],text=True).strip(),'native_tools':17,'run':run,'tools_used':tools,'submitted_form':received,'file_content':(ROOT/'workspace/safari-form-check.txt').read_text(),'focus':{'sample_count':len(during),'foreground_apps':apps,'pointer_positions':len(positions),'chrome_remained_foreground':apps==['com.google.Chrome'],'pointer_unchanged':len(positions)==1,'scope':'Controlled observed run; human movement or app switching would affect samples. No system mouse or keyboard events were injected by FLOYDBOT.'},'screenshots':['screenshots/safari-agent-result.png'],'notes':['Apple native selectMenuItem text lookup and documented $uid helper failed on this installed build; standard page JavaScript handles select options.','Safari writes screenshots to its native temporary directory; FLOYDBOT copies bytes to requested Mac/external-drive paths.','Safari web control does not provide arbitrary native Mac app control or image understanding.']}
  assert result['focus']['chrome_remained_foreground'],result['focus']
  # Pointer movement can be the owner using Chrome; do not require the owner
  # to stop working. Foreground-app sampling is the direct focus assertion.
  b.shot('safari-live-chat.png');result['screenshots'].append('screenshots/safari-live-chat.png')
  end=state();assert end['settings']==initial['settings'],'Owner settings changed'
  result['owner_settings_preserved']=True
  (OUT/'safari-browser.json').write_text(json.dumps(result,indent=2)+'\n')
  (OUT/'safari-live-chat.json').write_text(json.dumps(chat,indent=2)+'\n')
  print(json.dumps(result,indent=2),flush=True)
 finally:
  if monitor and monitor.poll() is None:monitor.terminate();monitor.wait()
  if focusfile and not focusfile.closed:focusfile.close()
  b.close();fixture.shutdown();fixture.server_close();build.cleanup()
if __name__=='__main__':main()
