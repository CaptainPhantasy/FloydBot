import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from floydbot import local_models, providers, coding


class LocalModelsTest(unittest.TestCase):
    def test_selected_drive_tree_finds_weights_without_reading_large_files(self):
        with tempfile.TemporaryDirectory() as root:
            p=Path(root).resolve();(p/'a.gguf').write_bytes(b'GGUF')
            (p/'ordinary.txt').write_text('Not a model')
            (p/'safetensors').mkdir();(p/'safetensors/config.json').write_text('{}')
            (p/'safetensors/model.safetensors').touch()
            (p/'loop').symlink_to(p,target_is_directory=True)
            d=local_models.find(root)
            self.assertEqual({x['path'] for x in d['files']},{str(p/'a.gguf'),str(p/'safetensors')})
            self.assertEqual(d['errors'],[])

    def test_cloud_catalog_uses_local_aliases_and_never_local_credentials(self):
        seen=[]
        def source(p,timeout=20):
            seen.append(p)
            return [{'id':'local-a','remote':False}] if len(seen)==1 else [{'id':'cloud-a'},{'id':'tagged:120b'}]
        with patch.object(providers,'models',source):
            found,warning=providers.catalog({'kind':'ollama','base_url':'http://127.0.0.1:11434','has_key':True,'id':'private'})
        self.assertEqual([m['id'] for m in found],['local-a','cloud-a:cloud','tagged:120b-cloud'])
        self.assertEqual(seen[-1],{'kind':'ollama','base_url':'https://ollama.com'})
        self.assertEqual(warning,'')

    def test_cloud_failure_preserves_installed_local_models(self):
        with patch.object(providers,'models',side_effect=[[{'id':'local-a'}],ValueError('Cloud offline')]):
            found,warning=providers.catalog({'kind':'ollama','base_url':'http://127.0.0.1:11434'})
        self.assertEqual(found,[{'id':'local-a'}]);self.assertIn('Cloud offline',warning)

    def test_program_inventory_returns_executable_paths(self):
        with patch.object(coding.shutil,'which',side_effect=lambda name:'/chosen/bin/'+name if name else None):
            found=coding.inventory()
        self.assertEqual(found[0]['command'],'/chosen/bin/codex')
        self.assertTrue(found[0]['available'])


if __name__=='__main__':unittest.main()
