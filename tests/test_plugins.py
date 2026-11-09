import hashlib
import json
import socket
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch
from floydbot import plugins, mcp_connections
from floydbot.store import Store


class PluginsTest(unittest.TestCase):
    def test_bundle_actual_server_configuration_and_preserved_revision(self):
        with tempfile.TemporaryDirectory() as folder:
            store, secrets = Store(folder), {}
            archive = Path(folder) / 'dinner.mcpb'
            manifest = {'manifest_version':'0.3','name':'dinner-notes','version':'1.0',
                'server':{'type':'python','entry_point':'server.py',
                    'mcp_config':{'command':'python','args':['${__dirname}/server.py'], 'env':{'DINNER_FOLDER':'${user_config.notes}'}}},
                'user_config':{'notes':{'type':'directory','required':True}}}
            with zipfile.ZipFile(archive, 'w') as out:
                out.writestr('manifest.json', json.dumps(manifest))
                out.writestr('server.py', Path(__file__).with_name('mcp_fixture.py').read_text())
            package = {'registryType':'mcpb','identifier':str(archive),'fileSha256':hashlib.sha256(archive.read_bytes()).hexdigest()}
            prepared = plugins.prepare_bundle(store, package)
            config = plugins.bundle_config(prepared, {'notes':folder})
            self.assertEqual(config['env']['DINNER_FOLDER'],folder)
            self.assertEqual(config['command'],sys.executable)
            with patch.object(plugins.mcp_connections.providers,'secret_save',side_effect=lambda k,v:secrets.update({k:v})):
                record = plugins.connect(store, {'package':package,'server':{'name':'dinner'},'user_config':{'notes':folder},'prepared':prepared['directory']})
            self.assertEqual(record['tool_count'],1)
            self.assertEqual(record['protocol'],'2026-07-28')
            with self.assertRaisesRegex(ValueError,'checksum'):
                plugins.prepare_bundle(store,{**package,'fileSha256':'0'*64})
            self.assertTrue((Path(prepared['directory'])/'server.py').exists())
            store.db.close()

    def test_managed_http_and_legacy_sse_release_the_actual_process(self):
        for transport in ('http','sse'):
            with self.subTest(transport=transport):
                with socket.socket() as port_socket:
                    port_socket.bind(('127.0.0.1',0));port=port_socket.getsockname()[1]
                client=mcp_connections.Connection({'transport':transport,'url':f'http://127.0.0.1:{port}/'+('sse' if transport=='sse' else 'mcp'),
                    'managed_process':True,'command':sys.executable,'args':[str(Path(__file__).with_name('mcp_http_fixture.py')),'--port',str(port),'--transport','sse' if transport=='sse' else 'streamable-http']})
                try:
                    self.assertEqual(client.request('discover')['tools'][0]['name'],'dinner_menu')
                    result=client.request('tool',{'name':'dinner_menu'})
                    self.assertIn('Spaghetti',result['content'][0]['text'])
                    process=client.process
                finally: client.close()
                self.assertFalse(client.thread.is_alive())
                self.assertIsNotNone(process.returncode)
