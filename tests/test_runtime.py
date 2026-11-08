import http.cookiejar
import json
import os
import sys
import tempfile
import threading
import time
import unittest
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from floydbot import providers, coding
from floydbot.agent import execute
from floydbot.server import make_server


class Fixture(BaseHTTPRequestHandler):
    requests = []
    def log_message(self,*a): pass
    def do_POST(self):
        body=json.loads(self.rfile.read(int(self.headers['Content-Length'])))
        self.requests.append((self.path,dict(self.headers),body))
        self.send_response(200);self.end_headers()
        if self.path=='/v1/messages':
            events=[{'type':'message_start','message':{'usage':{'input_tokens':7}}},
                    {'type':'content_block_delta','index':0,'delta':{'type':'text_delta','text':'Anthropic works'}},
                    {'type':'message_delta','usage':{'output_tokens':3}}]
        elif self.path=='/api/chat':
            self.wfile.write((json.dumps({'message':{'content':'Ollama works'},'done':True,'prompt_eval_count':4,'eval_count':2})+'\n').encode());return
        else:
            if body['messages'][-1]['role']=='tool':
                events=[{'choices':[{'delta':{'content':'The file is written.'}}]}]
            elif 'write a file' in body['messages'][-1]['content'].lower():
                events=[{'choices':[{'delta':{'tool_calls':[{'index':0,'id':'file1','function':{'name':'write_file','arguments':'{"path":"created.txt","content":"real tool output"}'}}]}}]}]
            else: events=[{'choices':[{'delta':{'content':'OpenAI works'}}],'usage':{'prompt_tokens':5,'completion_tokens':2}}]
        for event in events:self.wfile.write(('data: '+json.dumps(event)+'\n\n').encode())


class RuntimeTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temp=tempfile.TemporaryDirectory(prefix='floydbot-test-')
        cls.root=Path(cls.temp.name)
        cls.fixture=ThreadingHTTPServer(('127.0.0.1',0),Fixture)
        threading.Thread(target=cls.fixture.serve_forever,daemon=True).start()
        cls.server=make_server(0,cls.root/'data')
        threading.Thread(target=cls.server.serve_forever,daemon=True).start()
        cls.base=f'http://127.0.0.1:{cls.server.server_port}'
        cls.client=urllib.request.build_opener(urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()))
        cls.client.open(cls.base).read()

    @classmethod
    def tearDownClass(cls):
        cls.server.engine.shutdown.set()
        cls.server.shutdown();cls.fixture.shutdown()
        cls.server.server_close();cls.fixture.server_close()
        cls.server.store.db.close();cls.temp.cleanup()

    def call(self,path,data=None):
        req=urllib.request.Request(self.base+'/api/'+path,data=None if data is None else json.dumps(data).encode(),headers={'Content-Type':'application/json'})
        with self.client.open(req) as r:return json.load(r)

    def test_provider_wire_formats_and_keys(self):
        os.environ['FLOYDBOT_TEST_KEY']='test-only-provider-key'
        for kind,suffix in [('openai','/v1'),('anthropic','/v1'),('ollama','')]:
            p={'kind':kind,'base_url':f'http://127.0.0.1:{self.fixture.server_port}'+suffix,'model':'fixture','key_env':'FLOYDBOT_TEST_KEY'}
            output=[]
            message,usage=providers.stream(p,[{'role':'user','content':'hello'}],[],lambda k,d:output.append(d['text']),threading.Event())
            self.assertIn('works',message['content']);self.assertTrue(usage);self.assertTrue(output)
            path,headers,body=Fixture.requests[-1]
            headers={k.lower():v for k,v in headers.items()}
            self.assertEqual(body['model'],'fixture')
            self.assertEqual(headers.get('x-api-key') if kind=='anthropic' else headers.get('authorization'),'test-only-provider-key' if kind=='anthropic' else 'Bearer test-only-provider-key')
        del os.environ['FLOYDBOT_TEST_KEY']

    def test_real_local_tool_loop_and_persistence(self):
        p=self.call('providers',{'name':'Fixture','kind':'openai','base_url':f'http://127.0.0.1:{self.fixture.server_port}/v1','model':'fixture'})
        self.call('settings',{'workspace':str(self.root),'provider_id':p['id']})
        c=self.call('chats',{})
        run=self.call('run',{'chat_id':c['id'],'prompt':'Write a file please'})
        for _ in range(100):
            events=self.call('events/'+run['id'])
            if events['run']['status']!='running':break
            time.sleep(.02)
        self.assertEqual(events['run']['status'],'complete',events)
        self.assertEqual((self.root/'created.txt').read_text(),'real tool output')
        chat=self.call('chats/'+c['id'])
        self.assertEqual(chat['messages'][-1]['content'],'The file is written.')
        self.assertEqual(chat['messages'][2]['role'],'tool')
        self.assertNotIn('test-only-provider-key',json.dumps(self.call('state')))
        self.call('chat-update',{'id':c['id'],'archived':True})
        self.assertTrue(self.call('chats/'+c['id'])['chat']['archived'])

    def test_coding_process_receives_prompt_literally(self):
        p=self.root/'coding_fixture.py'
        p.write_text('import pathlib,sys\npathlib.Path("coding-result.txt").write_text(sys.argv[1])\nprint("Custom coding runner finished")\n')
        prompt='Literal $(touch BAD) `touch BAD2` ; punctuation'
        config={'id':'custom','command':sys.executable,'args':[str(p),'{prompt}'],'label':'Test runner'}
        text,result=coding.run(config,prompt,str(self.root),lambda *a:None,threading.Event())
        self.assertEqual(result['exit_code'],0)
        self.assertEqual((self.root/'coding-result.txt').read_text(),prompt)
        self.assertFalse((self.root/'BAD').exists());self.assertFalse((self.root/'BAD2').exists())

    def test_custom_coding_cancel_stops_process(self):
        config={'id':'custom','command':sys.executable,'args':['-u','-c','import time; print("started"); time.sleep(30)'],'label':'Test runner'}
        cancel=threading.Event();threading.Timer(.2,cancel.set).start()
        started=time.monotonic()
        _,result=coding.run(config,'',str(self.root),lambda *a:None,cancel)
        self.assertTrue(result['cancelled']);self.assertLess(time.monotonic()-started,5)

    def test_tool_write_preserves_previous_file(self):
        p=self.root/'preserved.txt';p.write_text('original')
        result=json.loads(execute('write_file',{'path':str(p),'content':'changed'},str(self.root),threading.Event()))
        self.assertEqual(Path(result['backup']).read_text(),'original');self.assertEqual(p.read_text(),'changed')

    def test_preferences_persist_without_a_coding_default(self):
        self.call('settings',{'coding':{}})
        self.assertEqual(self.call('state')['settings']['coding'],{})

    def test_scheduler_runs_and_finishes_one_shot(self):
        p=self.call('providers',{'name':'Fixture','kind':'openai','base_url':f'http://127.0.0.1:{self.fixture.server_port}/v1','model':'fixture'})
        self.call('settings',{'workspace':str(self.root),'provider_id':p['id']})
        job=self.call('schedules',{'name':'Scheduled test','prompt':'Hello','next_run':time.time()-1,'interval_minutes':0,'enabled':True})
        threading.Thread(target=self.server.engine.scheduler,daemon=True).start()
        for _ in range(80):
            j=self.server.store.get('schedules',job['id'])
            if j.get('last_run_id'):
                r=self.server.store.get('runs',j['last_run_id'])
                if r['status']=='complete':break
            time.sleep(.05)
        self.assertIn('last_run_id',j,j.get('last_error'))
        self.assertFalse(j['enabled']);self.assertEqual(r['status'],'complete')


if __name__=='__main__':unittest.main()
