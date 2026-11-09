import json
import os
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from floydbot.server import make_server
from floydbot.store import Store


class ModelFixture(BaseHTTPRequestHandler):
    requests = []
    def log_message(self, *args): pass
    def do_GET(self):
        self.send_response(200); self.end_headers()
        if self.path.startswith('/anthropic/'):
            second='after_id=' in self.path
            result={'data':[{'id':'planner-b' if second else 'planner-a'}], 'has_more':not second, 'last_id':'planner-b' if second else 'planner-a'}
        elif self.path.startswith('/ollama/'):
            result={'models':[{'name':'local-a'},{'name':'local-b'}]}
        else: result={'data':[{'id':'writer-a'},{'id':'writer-b'},{'id':'unavailable-model'}]}
        self.wfile.write(json.dumps(result).encode())
    def do_POST(self):
        body=json.loads(self.rfile.read(int(self.headers['Content-Length'])))
        entry={'path':self.path,'model':body.get('model'),'headers':{k.lower():v for k,v in self.headers.items()},'body':body}
        self.requests.append(entry)
        if body['model']=='unavailable-model':
            self.send_response(503);self.end_headers();self.wfile.write(b'{"error":"Selected model unavailable in verification fixture"}');return
        self.send_response(200);self.end_headers()
        reply='Served '+body['model']
        if self.path.endswith('/messages'):
            events=[{'type':'content_block_delta','index':0,'delta':{'type':'text_delta','text':reply}}]
        elif self.path.endswith('/api/chat'):
            self.wfile.write((json.dumps({'message':{'content':reply},'done':True,'eval_count':2})+'\n').encode());return
        else:events=[{'choices':[{'delta':{'content':reply}}]}]
        for event in events:self.wfile.write(('data: '+json.dumps(event)+'\n\n').encode())


class LibraryTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.fixture=ThreadingHTTPServer(('127.0.0.1',0),ModelFixture)
        threading.Thread(target=cls.fixture.serve_forever,daemon=True).start()
    @classmethod
    def tearDownClass(cls):
        cls.fixture.shutdown();cls.fixture.server_close()
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory(prefix='floydbot-library-')
        self.root=Path(self.temp.name)
        self.server=make_server(0,self.root/'data')
        threading.Thread(target=self.server.serve_forever,daemon=True).start()
        self.base=f'http://127.0.0.1:{self.server.server_port}/api/'
        self.call('settings',{'workspace':str(self.root)})
        os.environ['FLOYDBOT_FIXTURE_KEY']='local-fixture-not-a-real-key'
        ModelFixture.requests=[]
    def tearDown(self):
        self.server.shutdown();self.server.server_close();self.server.store.db.close()
        self.temp.cleanup();os.environ.pop('FLOYDBOT_FIXTURE_KEY',None)
    def call(self,path,data=None):
        req=urllib.request.Request(self.base+path,data=None if data is None else json.dumps(data).encode(),headers={'Content-Type':'application/json'})
        with urllib.request.urlopen(req) as r:return json.load(r)
    def provider(self,kind='openai'):
        names={'openai':['writer-a','writer-b','unavailable-model'],'anthropic':['planner-a','planner-b'],'ollama':['local-a','local-b']}[kind]
        return self.call('providers',{'name':kind.title(),'kind':kind,'base_url':f'http://127.0.0.1:{self.fixture.server_port}/'+kind+('' if kind=='ollama' else '/v1'),'model':names[0],'models':names,'key_env':'FLOYDBOT_FIXTURE_KEY'})
    def bot(self,p,model):
        return self.call('bots',{'name':'Bot '+model,'provider_id':p['id'],'model':model})
    def run_bot(self,b):
        c=self.call('chats',{'bot_id':b['id']})
        r=self.call('run',{'chat_id':c['id'],'prompt':'Say hello'})
        for _ in range(150):
            r=self.call('events/'+r['id'])['run']
            if r['status']!='running':return r
            time.sleep(.02)
        self.fail('Model response did not finish during test observation')
    def test_library_persists_without_picking_a_default(self):
        p=self.provider()
        self.assertEqual(self.call('state')['settings']['provider_id'],'')
        self.call('providers',{'id':p['id'],'models':'writer-b\nmanual/custom-model\nwriter-b'})
        saved=self.call('state')['providers'][0]
        self.assertEqual(saved['models'],['writer-a','writer-b','manual/custom-model'])
        self.assertEqual(saved['base_url'],p['base_url'])
        other=Store(self.root/'data')
        try:self.assertEqual(other.get('providers',p['id'])['models'],saved['models'])
        finally:other.db.close()
    def test_new_connections_import_catalog_and_refresh_preserves_choices(self):
        for kind in ('openai','anthropic','ollama'):
            prefix='/'+kind+('' if kind=='ollama' else '/v1')
            p=self.call('providers',{'name':kind,'kind':kind,'base_url':f'http://127.0.0.1:{self.fixture.server_port}'+prefix})
            self.assertGreaterEqual(len(p['models']),2)
            self.assertFalse(p['catalog_error'])
            self.assertEqual(self.call('state')['settings']['provider_id'],'')
            bot=self.bot(p,p['models'][-1]);before=self.call('state')
            synced=self.call('provider-sync',{'id':p['id'],'force':True})['providers'][0]
            self.assertEqual(synced['models'],p['models'])
            after=self.call('state')
            self.assertEqual(before['settings'],after['settings'])
            self.assertEqual(before['bots'],after['bots'])
    def test_catalog_failure_keeps_models_and_allows_manual_connection(self):
        p=self.call('providers',{'name':'Offline','kind':'openai','base_url':'http://127.0.0.1:1/v1','models':['owner-custom']})
        self.assertEqual(p['models'],['owner-custom'])
        self.assertTrue(p['catalog_error'])
        self.assertEqual(self.call('state')['settings']['provider_id'],'')
    def test_independent_bots_use_exact_provider_model_and_key(self):
        for kind,model in [('openai','writer-b'),('anthropic','planner-b'),('ollama','local-b')]:
            p=self.provider(kind);b=self.bot(p,model);r=self.run_bot(b)
            self.assertEqual((r['status'],r['provider_id'],r['model'],r['selection_source']),('complete',p['id'],model,'bot'))
            req=ModelFixture.requests[-1]
            self.assertEqual(req['model'],model)
            key=req['headers'].get('x-api-key') if kind=='anthropic' else req['headers'].get('authorization')
            self.assertEqual(key,'local-fixture-not-a-real-key' if kind=='anthropic' else 'Bearer local-fixture-not-a-real-key')
    def test_discovery_gets_all_pages_without_changing_choices(self):
        p=self.provider('anthropic');b=self.bot(p,'planner-b')
        before=self.call('state')
        self.assertEqual(self.call('models',{'id':p['id']})['models'],[{'id':'planner-a'},{'id':'planner-b'}])
        after=self.call('state')
        self.assertEqual(before['settings'],after['settings']);self.assertEqual(before['bots'],after['bots']);self.assertEqual(before['providers'],after['providers'])
    def test_user_default_does_not_override_assigned_bot(self):
        a=self.provider();b=self.provider('anthropic');bot=self.bot(a,'writer-b')
        self.call('default-model',{'provider_id':b['id'],'model':'planner-a'})
        self.assertEqual(self.run_bot(bot)['model'],'writer-b')
        inherited=self.call('bots',{'name':'Use my default'})
        self.assertEqual(self.run_bot(inherited)['model'],'planner-a')
    def test_failed_model_is_not_replaced(self):
        p=self.provider();backup=self.provider('anthropic')
        self.call('default-model',{'provider_id':backup['id'],'model':'planner-a'})
        bot=self.bot(p,'unavailable-model');before=self.call('state')
        r=self.run_bot(bot)
        self.assertEqual(r['status'],'error');self.assertIn('503',r['error'])
        self.assertEqual([x['model'] for x in ModelFixture.requests],['unavailable-model'])
        after=self.call('state');self.assertEqual(before['bots'],after['bots']);self.assertEqual(before['settings'],after['settings'])
    def test_missing_owner_selection_never_chooses_first_model(self):
        p=self.provider()
        with self.assertRaises(urllib.error.HTTPError):self.call('bots',{'name':'Missing selection','provider_id':p['id'],'model':''})
        c=self.call('chats',{})
        with self.assertRaises(urllib.error.HTTPError):self.call('run',{'chat_id':c['id'],'prompt':'Hello'})
        self.assertEqual(ModelFixture.requests,[])


if __name__=='__main__':unittest.main()
