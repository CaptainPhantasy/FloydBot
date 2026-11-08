"""Provider HTTP payloads, streamed accounting and concurrent owner budgets."""
import json
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from floydbot import cache, providers, spending
from floydbot.store import Store


class CachingTest(unittest.TestCase):
    def setUp(self):
        self.requests, self.events = [], []
        owner = self
        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args): pass
            def do_POST(self):
                owner.requests.append((self.path,json.loads(self.rfile.read(int(self.headers['Content-Length'])))))
                self.send_response(200); self.end_headers()
                for e in owner.events: self.wfile.write(('data: '+json.dumps(e)+'\n\n').encode())
        self.http = ThreadingHTTPServer(('127.0.0.1',0), Handler)
        self.thread = threading.Thread(target=self.http.serve_forever, daemon=True); self.thread.start()
        self.base = 'http://127.0.0.1:'+str(self.http.server_port)
        self.history = [{'role':'system','content':'Stable instructions'}, {'role':'user','content':'First task'}]

    def tearDown(self):
        self.http.shutdown(); self.http.server_close(); self.thread.join()

    def profile(self, kind, mode, ttl='auto'):
        return {'id':'owner','kind':kind,'base_url':self.base,'model':'owner-choice','model_options':{'owner-choice':{'cache_mode':mode,'cache_ttl':ttl}}}

    def stream(self, profile, history=None):
        return providers.stream(profile, history or self.history, [], lambda *args:None, threading.Event())

    def test_anthropic_breakpoints_and_separate_cache_accounting(self):
        p = self.profile('anthropic','anthropic','1h')
        self.events = [{'type':'message_start','message':{'usage':{'input_tokens':10,'cache_read_input_tokens':100,'cache_creation_input_tokens':40,'cache_creation':{'ephemeral_1h_input_tokens':40}}}}, {'type':'content_block_delta','delta':{'type':'text_delta','text':'Hello'}}, {'type':'message_delta','usage':{'output_tokens':5}}]
        msg, usage = self.stream(p)
        path, body = self.requests[0]
        self.assertEqual(path, '/messages'); self.assertEqual(msg['content'],'Hello')
        self.assertEqual(body['system'][0]['cache_control'], {'type':'ephemeral','ttl':'1h'})
        self.assertEqual(body['messages'][-1]['content'][-1]['cache_control']['ttl'], '1h')
        self.assertEqual((usage['input_tokens'], usage['cache_read_tokens'], usage['cache_write_long_tokens']), (150,100,40))
        p['model_options']['owner-choice']['prices'] = {'input':3,'output':15,'cached_input':.3,'cache_write':3.75,'cache_write_long':6}
        self.assertAlmostEqual(cache.price(p,usage)['usd'], (10*3+100*.3+40*6+5*15)/1e6)

    def test_openai_chat_key_is_stable_and_compatible_default_has_no_extra_fields(self):
        self.events = [{'choices':[{'delta':{'content':'Hi'}}]}, {'choices':[],'usage':{'prompt_tokens':200,'completion_tokens':8,'prompt_tokens_details':{'cached_tokens':128}}}]
        p = self.profile('openai','openai','24h')
        _, u = self.stream(p); self.stream(p,self.history+[{'role':'assistant','content':'Hi'},{'role':'user','content':'Next'}])
        self.assertEqual(self.requests[0][1]['prompt_cache_key'],self.requests[1][1]['prompt_cache_key'])
        self.assertEqual(self.requests[0][1]['prompt_cache_retention'],'24h')
        self.assertEqual(u['cache_read_tokens'],128)
        self.stream(self.profile('openai','auto'))
        self.assertNotIn('prompt_cache_key',self.requests[-1][1])
        self.assertEqual(self.requests[-1][1]['model'],'owner-choice')
        self.stream(p,self.history+[{'role':'assistant','content':'Earlier answer','response_items':[{'type':'reasoning','encrypted_content':'opaque'}]}])
        self.assertNotIn('response_items', self.requests[-1][1]['messages'][-1])

    def test_responses_preserves_tool_and_reasoning_items_and_cache_writes(self):
        p = self.profile('openai','openai-responses','12h')
        output = [{'type':'reasoning','id':'r','encrypted_content':'opaque','summary':[]},{'type':'function_call','id':'f','call_id':'c','name':'read_file','arguments':'{"path":"x"}'}]
        self.events = [{'type':'response.completed','response':{'output':output,'usage':{'input_tokens':1000,'output_tokens':30,'input_tokens_details':{'cached_tokens':500,'cache_write_tokens':200,'cache_write_tokens_details':{'ttl_12h_tokens':200}}}}}]
        msg, u = self.stream(p)
        self.assertEqual(msg['tool_calls'][0]['id'],'c')
        body = providers.response_body(p,self.history+[msg,{'role':'tool','tool_call_id':'c','content':'file contents'}],[])
        self.assertEqual(body['input'][2:4],output)
        self.assertEqual(body['input'][-1]['type'],'function_call_output')
        self.assertEqual(body['prompt_cache_options'],{'mode':'implicit','ttl':'12h'})
        self.assertEqual(body['input'][0]['content'][0]['prompt_cache_breakpoint'],{'mode':'explicit'})
        self.assertEqual(u['cache_write_long_tokens'],200)
        p['model_options']['owner-choice']['prices']={'input':2,'output':8,'cached_input':.2,'cache_write':2.5,'cache_write_long':5}
        self.assertAlmostEqual(cache.price(p,u)['usd'],(300*2+500*.2+200*5+30*8)/1e6)

    def test_unreported_ollama_cache_and_missing_prices_remain_unknown(self):
        u = cache.normalize('ollama',{'prompt_eval_count':20,'eval_count':3})
        self.assertNotIn('cache_read_tokens',u)
        self.assertIsNone(cache.price(self.profile('ollama','auto'),u))
        self.assertEqual(cache.normalize('openai',{'prompt_tokens':50,'prompt_cache_hit_tokens':30})['cache_read_tokens'],30)


class BudgetTest(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory(); self.store=Store(self.tmp.name)
        self.p={'id':'p','kind':'openai','base_url':'http://fixture.invalid','model':'m','model_options':{'m':{'prices':{'input':1,'output':1},'max_output_tokens':100}}}
        self.run={'id':'root','bot_id':'b'}; self.store.put('runs',self.run)

    def tearDown(self): self.store.db.close(); self.tmp.cleanup()

    def cap(self, amount, period='all'):
        self.store.put('settings',{**self.store.get('settings','main'),'budget':spending.validate_budget({'amount':amount,'period':period})})

    def test_parallel_requests_share_reservation_and_unknown_usage_is_not_free(self):
        self.cap(.002)
        barrier=threading.Barrier(3); results=[]
        def request():
            barrier.wait()
            try: results.append(spending.reserve(self.store,self.run,dict(self.p),[],[]))
            except ValueError as e: results.append(str(e))
        threads=[threading.Thread(target=request) for _ in range(2)]
        for t in threads:t.start()
        barrier.wait()
        for t in threads:t.join()
        records=[x for x in results if isinstance(x,dict)]
        self.assertEqual(len(records),1); self.assertIn('cap',next(x for x in results if isinstance(x,str)))
        spending.settle(self.store,records[0],self.p,error='connection ended without usage')
        self.assertGreater(spending.summary(self.store)['reserved_usd'],0)
        self.assertIsNone(self.store.all('usage_records')[0]['cost_usd'])

    def test_unlimited_owner_cap_and_team_task_grouping(self):
        self.cap(None)
        unknown={**self.p,'model_options':{}}
        r=spending.reserve(self.store,self.run,unknown,[],[])
        self.assertEqual(r['reserved_usd'],0)
        self.cap(12.34,'run')
        child={'id':'child','bot_id':'b','parent_run_id':'root'}; self.store.put('runs',child)
        r=spending.reserve(self.store,child,self.p,[],[])
        self.assertEqual(r['task_id'],'root'); self.assertEqual(self.p['_output_limit'],100)
        spending.settle(self.store,r,self.p,cache.normalize('openai',{'prompt_tokens':10,'completion_tokens':2}))
        self.assertAlmostEqual(spending.summary(self.store)['recorded_cost_usd'],.000012)
        self.cap(None); spending.reserve(self.store,self.run,self.p,[],[])
        self.assertNotIn('_output_limit',self.p)


if __name__=='__main__': unittest.main()
