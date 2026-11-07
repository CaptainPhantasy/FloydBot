import json,tempfile,unittest
from pathlib import Path
from unittest.mock import patch
from floydbot.store import Store
from floydbot import logins

class Browser:
 def __init__(self,origin):self.origin=origin;self.calls=[]
 def call(self,name,args):
  self.calls.append((name,args))
  value=self.origin if args['expression']=='return location.origin;' else {'ok':True}
  return json.dumps({'content':[{'type':'text','text':json.dumps(value)}]})
class LoginTest(unittest.TestCase):
 def setUp(self):
  self.tmp=tempfile.TemporaryDirectory();self.store=Store(Path(self.tmp.name));self.secrets={}
  self.savepatch=patch.object(logins,'save_secret',side_effect=lambda i,v:self.secrets.update({i:v}));self.getpatch=patch.object(logins,'get_secret',side_effect=lambda i:self.secrets[i]);self.savepatch.start();self.getmock=self.getpatch.start()
 def tearDown(self):
  self.savepatch.stop();self.getpatch.stop();self.store.db.close();self.tmp.cleanup()
 def add(self,enabled=False):return logins.save(self.store,{'name':'Test login','origin':'https://example.com/login','username':'tester','password':'verification-secret','enabled':enabled})
 def test_owner_must_enable_and_password_stays_out_of_metadata(self):
  r=self.add();self.assertFalse(r['enabled']);self.assertNotIn('verification-secret',json.dumps(self.store.all('browser_logins')))
  self.assertEqual(logins.execute('safari_saved_logins',{},self.store,None),'[]')
  with self.assertRaisesRegex(ValueError,'not enabled'):logins.execute('safari_use_login',{'login_id':r['id']},self.store,Browser('https://example.com'))
  self.assertEqual(self.getmock.call_count,0)
 def test_site_must_match_before_keychain_is_read(self):
  r=self.add(True)
  for origin in ['https://evil.example','http://example.com','https://example.com:444','https://sub.example.com']:
   with self.assertRaisesRegex(ValueError,'only enabled'):logins.execute('safari_use_login',{'login_id':r['id']},self.store,Browser(origin))
  self.assertEqual(self.getmock.call_count,0)
 def test_login_result_never_returns_password_and_disable_preserves_secret(self):
  r=self.add(True);b=Browser('https://example.com')
  output=logins.execute('safari_use_login',{'login_id':r['id']},self.store,b)
  self.assertTrue(json.loads(output)['submitted']);self.assertNotIn('verification-secret',output)
  self.assertIn('location.origin!==expected',b.calls[-1][1]['expression'])
  logins.save(self.store,{'id':r['id'],'enabled':False});self.assertEqual(self.secrets[r['id']],'verification-secret')
  self.assertEqual(logins.execute('safari_saved_logins',{},self.store,b),'[]')
 def test_password_error_is_redacted(self):
  r=self.add(True);b=Browser('https://example.com');original=b.call
  def failing(name,args):
   if args['expression']=='return location.origin;':return original(name,args)
   raise RuntimeError('Browser echoed verification-secret')
  b.call=failing
  with self.assertRaisesRegex(ValueError,r'Browser echoed \[redacted\]'):logins.execute('safari_use_login',{'login_id':r['id']},self.store,b)
if __name__=='__main__':unittest.main()
