import json
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch
from floydbot import mcp_connections as mcp, bots
from floydbot.store import Store


class MCPConnectionsTest(unittest.TestCase):
    def test_redaction_preserves_usable_workspace_paths(self):
        config = {'args': ['/Users/example/Dinner notes', '--api-key', 'private-value', '--token=another-secret']}
        result = mcp.redact('/Users/example/Dinner notes/list.md private-value another-secret', config)
        self.assertEqual(result, '/Users/example/Dinner notes/list.md [redacted] [redacted]')

    def test_current_protocol_resources_prompts_assignment_and_cleanup(self):
        with tempfile.TemporaryDirectory() as folder:
            store=Store(folder)
            secrets={}
            config={'name':'Dinner files','transport':'stdio','command':sys.executable,
                    'args':[str(Path(__file__).with_name('mcp_fixture.py'))]}
            with patch.object(mcp.providers,'secret_save',side_effect=lambda k,v:secrets.update({k:v})), patch.object(mcp.providers,'secret_get',side_effect=lambda r:secrets[r['id']]):
                try:
                    record=mcp.save(store,config)
                    self.assertEqual(record['protocol'],'2026-07-28')
                    self.assertEqual((record['tool_count'],record['resource_count'],record['prompt_count']),(1,1,1))
                    self.assertEqual(mcp.Runtime(store,store.get('bots','floyd'),threading.Event()).tools(),[])
                    bot=bots.save(store,{'id':'floyd','mcp_connection_ids':[record['id']]})
                    first,second=[mcp.Runtime(store,bot,threading.Event()) for _ in range(2)]
                    definitions=first.tools(); second.tools()
                    tool=next(t['function']['name'] for t in definitions if 'write_note' in t['function']['name'])
                    resource=next(t['function']['name'] for t in definitions if 'read_resource' in t['function']['name'])
                    prompt=next(t['function']['name'] for t in definitions if 'shopping' in t['function']['name'])
                    self.assertIn('Spaghetti',first.call(resource,{'uri':'notes://dinner'}))
                    self.assertIn('store section',first.call(prompt,{}))
                    self.assertTrue(json.loads(second.call(tool,{'text':'fail'}))['isError'])
                    client=first.clients[record['id']]['client']
                    self.assertIs(client,second.clients[record['id']]['client'])
                    first.close();self.assertTrue(client.thread.is_alive())
                    second.close();self.assertFalse(client.thread.is_alive())
                    mcp.toggle(store,record['id'],False)
                    with self.assertRaisesRegex(ValueError,'no longer assigned'): first.call(tool,{'text':'no'})
                finally:
                    mcp.shutdown();store.db.close()
