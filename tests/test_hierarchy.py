"""Exercise real engine threads, files, reporting and cancellation with deterministic models."""
import base64
import json
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import patch
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'platform'))
from floydbot import bots
from floydbot.agent import Engine
from floydbot.store import Store, uid

ROOT = Path(__file__).resolve().parents[1]
TRACE = []


def call(name, args):
    return {'role': 'assistant', 'content': '', 'tool_calls': [{'id': uid(), 'type': 'function', 'function': {'name': name, 'arguments': json.dumps(args)}}]}


def reply(text):
    return {'role': 'assistant', 'content': text}


class HierarchyTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix='floydbot-hierarchy-')
        self.root = Path(self.temp.name)
        self.store = Store(self.root/'data')
        self.store.put('settings', {**self.store.get('settings','main'), 'workspace': str(self.root)})
        self.engine = Engine(self.store)
        for identity in ['planner', 'writer', 'checker']:
            self.store.put('providers', {'id':identity, 'name':identity, 'kind':'openai', 'base_url':'http://fixture.invalid', 'model':identity+'-chosen', 'models':[identity+'-chosen']})
        self.manager = self.bot('Lead', 'planner', is_orchestrator=True)
        self.other = self.bot('Other lead', 'planner', is_orchestrator=True)
        self.a = self.bot('Writer', 'writer', orchestrator_id=self.manager['id'], report_only_to_orchestrator=True, instructions='Write the first artifact.')
        self.b = self.bot('Checker', 'checker', orchestrator_id=self.manager['id'], report_only_to_orchestrator=True, instructions='Write the second artifact.')

    def tearDown(self):
        for identity in list(self.engine.active): self.engine.stop(identity)
        deadline=time.monotonic()+5
        while self.engine.active and time.monotonic()<deadline: time.sleep(.02)
        self.store.close()
        self.temp.cleanup()

    def bot(self, name, provider, **extras):
        return bots.save(self.store, {'name':name, 'provider_id':provider, 'model':provider+'-chosen', **extras})

    def start(self, bot, prompt='Complete the work'):
        chat={'id':uid(), 'title':'New chat', 'bot_id':bot['id'], 'workspace':str(self.root), 'provider_id':'', 'model':''}
        self.store.put('chats',chat)
        return self.engine.start(chat['id'],prompt)

    def wait(self, run):
        deadline=time.monotonic()+10
        while time.monotonic()<deadline:
            current=self.store.get('runs',run['id'])
            if current['status']!='running': return current
            time.sleep(.01)
        self.fail('Engine did not finish during the observation window')

    def test_owner_identity_hierarchy_and_persistence(self):
        png='data:image/png;base64,'+base64.b64encode(b'\x89PNG\r\n\x1a\nfixture').decode()
        changed=bots.save(self.store,{'id':self.a['id'],'name':'Renamed specialist','avatar':png,'is_orchestrator':True})
        nested=bots.save(self.store,{'id':self.b['id'],'orchestrator_id':changed['id'], 'is_orchestrator':True})
        self.assertEqual(changed['instructions'],'Write the first artifact.')
        self.assertEqual(changed['model'],'writer-chosen')
        with self.assertRaisesRegex(ValueError,'cannot report to itself'):
            bots.save(self.store,{'id':self.manager['id'],'orchestrator_id':nested['id'], 'is_orchestrator':True})
        with self.assertRaisesRegex(ValueError,'designated orchestrators'):
            bots.save(self.store,{'id':self.a['id'],'orchestrator_id':'unknown'})
        with self.assertRaisesRegex(ValueError,'PNG or JPEG'):
            bots.save(self.store,{'id':self.a['id'],'avatar':'data:image/svg+xml;base64,PHN2Zz4='})
        reopened=Store(self.root/'data')
        try:self.assertEqual(reopened.get('bots',changed['id']),changed)
        finally:reopened.close()
        bots.save(self.store,{'id':changed['id'],'is_orchestrator':False})
        child=self.store.get('bots',self.b['id'])
        self.assertEqual(child['orchestrator_id'],'')
        self.assertFalse(child['report_only_to_orchestrator'])
        self.assertEqual(child['provider_id'],'checker')

    def test_parallel_delegation_verification_and_repair(self):
        barrier=threading.Barrier(2)
        trace=[]
        counters={}
        lock=threading.Lock()
        def stream(provider, history, tools, emit, cancel):
            model=provider['model'];system=history[0]['content']
            with lock:
                trace.append({'model':model, 'provider_id':provider['id'], 'time':time.time()})
            tool_messages=[m for m in history if m['role']=='tool']
            if model=='planner-chosen':
                names=[m['name'] for m in tool_messages]
                if not names: msg=call('list_team',{})
                elif names[-1]=='list_team':
                    team=json.loads(tool_messages[-1]['content'])['team']
                    self.assertEqual({x['instructions'] for x in team},{'Write the first artifact.','Write the second artifact.'})
                    msg=call('delegate_tasks',{'tasks':[{'bot_id':self.a['id'],'task':'Create a.txt containing A'},{'bot_id':self.b['id'],'task':'Create b.txt containing B'}]})
                elif names[-1]=='delegate_tasks': msg=call('read_file',{'path':'a.txt'})
                elif names[-1]=='read_file' and json.loads(history[-2]['tool_calls'][0]['function']['arguments'])['path']=='a.txt':
                    msg=call('read_file',{'path':'b.txt'})
                elif names[-1]=='read_file':
                    msg=call('run_command',{'command':'''python3 -c 'from pathlib import Path; a=Path("a.txt").read_text(); b=Path("b.txt").read_text(); assert a == "A" and b == "B", "Incorrect worker artifact"; Path("deliverable.txt").write_text(a+b); print("VERIFIED AB")' '''})
                elif names[-1]=='run_command' and json.loads(tool_messages[-1]['content'])['exit_code']!=0:
                    msg=call('delegate_tasks',{'tasks':[{'bot_id':self.b['id'],'task':'Repair b.txt: it must contain B exactly'}]})
                else:
                    self.assertIn('VERIFIED AB',tool_messages[-1]['content'])
                    msg=reply('Verified the files and completed deliverable.txt: AB.')
                self.assertIn('responsible for the entire requested deliverable',system)
            else:
                path='a.txt' if model=='writer-chosen' else 'b.txt'
                if not tool_messages:
                    prompt=history[-1]['content']
                    repair='Repair' in prompt
                    if not repair:barrier.wait(timeout=5)
                    with lock:counters[path]=counters.get(path,0)+1
                    msg=call('write_file',{'path':path,'content':'A' if path=='a.txt' else 'B' if repair else 'WRONG'})
                else:msg=reply('Artifact finished: '+path)
                self.assertNotIn('delegate_tasks',[t['function']['name'] for t in tools])
                self.assertIn('Write the '+('first' if path=='a.txt' else 'second')+' artifact.',system)
            return msg,{'input_tokens':1,'output_tokens':1}
        with patch('floydbot.agent.providers.stream',stream):
            result=self.wait(self.start(self.manager))
        self.assertEqual(result['status'],'complete',result)
        self.assertEqual((self.root/'deliverable.txt').read_text(),'AB')
        workers=[r for r in self.store.all('runs') if r.get('parent_run_id')==result['id']]
        self.assertEqual(len(workers),3)
        initial=sorted(workers,key=lambda r:r['started'])[:2]
        self.assertLess(max(r['started'] for r in initial),min(r['finished'] for r in initial))
        self.assertEqual(counters,{'a.txt':1,'b.txt':2})
        reports=self.store.all('reports')
        self.assertEqual(len(reports),3)
        self.assertTrue(all(r['orchestrator_id']==self.manager['id'] for r in reports))
        self.assertEqual({r['model'] for r in workers},{'writer-chosen','checker-chosen'})
        messages=self.store.messages(result['chat_id'])
        commands=[json.loads(m['content']) for m in messages if m.get('name')=='run_command']
        self.assertNotEqual(commands[0]['exit_code'],0)
        self.assertEqual(commands[-1]['exit_code'],0)
        TRACE.append({'scenario':'Parallel specialists, failed verification, correction, successful independent verification',
                      'status':'PASS','run':result,'workers':workers,'reports':reports,'model_requests':trace,
                      'overlap_seconds':min(r['finished'] for r in initial)-max(r['started'] for r in initial),
                      'verification_commands':commands,'deliverable':'AB','events':self.store.events(result['id'])})

    def test_direct_worker_reports_only_to_selected_manager_and_reassigns(self):
        def stream(provider, history, tools, emit, cancel):return reply('DIRECT WORK COMPLETE'),{}
        with patch('floydbot.agent.providers.stream',stream):
            first=self.wait(self.start(self.a))
            self.assertEqual(self.store.get('reports',first['id'])['orchestrator_id'],self.manager['id'])
            bots.save(self.store,{'id':self.a['id'],'orchestrator_id':self.other['id']})
            second=self.wait(self.start(self.a))
            self.assertEqual(self.store.get('reports',second['id'])['orchestrator_id'],self.other['id'])
            bots.save(self.store,{'id':self.a['id'],'orchestrator_id':''})
            third=self.wait(self.start(self.a))
            self.assertIsNone(self.store.get('reports',third['id']))
        self.assertEqual(len(self.store.messages(first['chat_id'])),2)
        self.assertTrue(all(self.store.get('runs',r['id'])['status']=='complete' for r in [first,second,third]))
        TRACE.append({'scenario':'Direct owner access, exclusive report recipient, reassignment, independent use', 'status':'PASS', 'runs':[first,second,third], 'reports':self.store.all('reports')})

    def test_wrong_orchestrator_cannot_receive_exclusive_report(self):
        from floydbot import orchestration
        with self.assertRaisesRegex(ValueError,'reports only'):
            orchestration.execute(self.engine,{'id':'parent','workspace':str(self.root)},self.other,'delegate_tasks',{'tasks':[{'bot_id':self.a['id'],'task':'Wrong recipient'}]},threading.Event())
        self.assertEqual(self.store.all('runs'),[])

    def test_failed_worker_report_is_delivered_without_model_fallback(self):
        requests=[]
        def stream(provider, history, tools, emit, cancel):
            requests.append(provider['model']);raise RuntimeError('Chosen model connection unavailable')
        with patch('floydbot.agent.providers.stream',stream):result=self.wait(self.start(self.a))
        report=self.store.get('reports',result['id'])
        self.assertEqual(report['status'],'error');self.assertIn('connection unavailable',report['error'])
        self.assertEqual(requests,['writer-chosen'])
        TRACE.append({'scenario':'Failed chosen model reports its error to selected orchestrator without fallback','status':'PASS','report':report})

    def test_stopping_orchestrator_stops_parallel_workers(self):
        started=threading.Event();counter=[]
        def stream(provider, history, tools, emit, cancel):
            if provider['model']=='planner-chosen':
                return call('delegate_tasks',{'tasks':[{'bot_id':b['id'],'task':'Wait for owner cancellation'} for b in [self.a,self.b]]}),{}
            counter.append(provider['model'])
            if len(counter)==2:started.set()
            cancel.wait(8)
            return reply('Stopped'),{}
        with patch('floydbot.agent.providers.stream',stream):
            parent=self.start(self.manager);self.assertTrue(started.wait(5))
            self.engine.stop(parent['id']);result=self.wait(parent)
        self.assertEqual(result['status'],'cancelled')
        self.assertEqual(len(counter),2)
        children=[r for r in self.store.all('runs') if r.get('parent_run_id')==parent['id']]
        self.assertTrue(all(r['status']=='cancelled' for r in children))
        TRACE.append({'scenario':'Owner Stop reaches both parallel specialists','status':'PASS','parent':result,'children':children})


if __name__=='__main__':
    suite=unittest.defaultTestLoader.loadTestsFromTestCase(HierarchyTest)
    result=unittest.TextTestRunner(verbosity=2).run(suite)
    if result.wasSuccessful():
        proof={'status':'PASS','checked_at':time.time(),'scope':'Real engine threads and filesystem with deterministic provider responses; live model proof recorded separately','test_count':result.testsRun,'scenarios':TRACE}
        for name in ['hierarchy-execution.json','parallel-orchestration.json']:
            (ROOT/'evidence'/name).write_text(json.dumps(proof,indent=2)+'\n')
    sys.exit(not result.wasSuccessful())
