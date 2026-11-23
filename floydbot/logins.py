"""Owner-selected browser logins. Personal Safari/Passwords data is never imported."""
import json
import subprocess
from . import redact
import urllib.parse
from .store import uid

SERVICE = 'FLOYDBOT Browser Logins'
TOOLS = [
 {'type':'function','function':{'name':'safari_saved_logins','description':'List only the website logins the owner explicitly enabled for Safari automation. Does not return passwords. Do not add, enable or change logins yourself.','parameters':{'type':'object','properties':{}}}},
 {'type':'function','function':{'name':'safari_use_login','description':'Fill and submit an owner-enabled login on its exact saved website. Navigate to the login page first. The password is filled privately by the local application and is not returned. Never choose or enable unapproved credentials.','parameters':{'type':'object','properties':{'login_id':{'type':'string'}},'required':['login_id']}}}
]

def save_secret(identity,value):
    def quote(s):return '"'+s.replace('\\','\\\\').replace('"','\\"').replace('\n','')+'"'
    command='add-generic-password -U -s '+quote(SERVICE)+' -a '+quote(identity)+' -w '+quote(value)+'\n'
    subprocess.run(['/usr/bin/security','-i'],input=command,capture_output=True,text=True)
    if get_secret(identity)!=value:raise ValueError('The login password was not saved in macOS Keychain.')

def get_secret(identity):
    p=subprocess.run(['/usr/bin/security','find-generic-password','-s',SERVICE,'-a',identity,'-w'],capture_output=True,text=True)
    if p.returncode:raise ValueError('This login has no readable saved password. Edit it in Browser logins.')
    value = p.stdout.rstrip('\n')
    redact.register(value)
    return value

def delete_secret(identity):
    # 44 is the documented "item not found" status.
    p=subprocess.run(['/usr/bin/security','delete-generic-password','-s',SERVICE,'-a',identity],capture_output=True,text=True)
    if p.returncode not in (0,44):raise ValueError('The saved login password could not be removed from macOS Keychain.')

def delete(store,identity,confirm=False):
    record=store.get('browser_logins',identity)
    if not record:raise ValueError('Login not found.')
    plan={'confirm':bool(confirm),'login':{'id':identity,'name':record.get('name',''),'origin':record.get('origin',''),'password_stored':bool(record.get('has_password'))}}
    if not confirm:return plan
    if record.get('has_password'):delete_secret(identity)
    store.delete_document('browser_logins',identity)
    store.audit('browser-login-delete',identity,detail={'origin':record.get('origin','')})
    return {**plan,'deleted':identity}

def save(store,data):
    identity=data.get('id') or uid();old=store.get('browser_logins',identity) or {}
    record={**old,**{k:data[k] for k in ('name','origin','username','username_selector','password_selector','submit_selector','enabled') if k in data}}
    url=urllib.parse.urlsplit(record.get('origin','').strip())
    if url.scheme not in ('http','https') or not url.hostname or url.username or url.password:raise ValueError('Enter the website address, such as https://example.com.')
    record['origin']=url.scheme+'://'+url.netloc.lower()
    if old.get('origin') and record['origin']!=old['origin'] and old.get('has_password') and not data.get('password'):
        raise ValueError('The website address changed. Enter the password again so it is saved for the new address.')
    record.update(id=identity,enabled=data.get('enabled',old.get('enabled',False)) is True,has_password=old.get('has_password',False))
    if data.get('password'):
        save_secret(identity,data['password']);record['has_password']=True
    if record['enabled'] and not record['has_password']:raise ValueError('Add this login’s password before enabling it.')
    return store.put('browser_logins',record)

def unpack(raw):
    result=json.loads(raw)
    if result.get('isError'):raise ValueError('Safari could not complete the login operation.')
    text='\n'.join(x.get('text','') for x in result.get('content',[]))
    try:value=json.loads(text)
    except ValueError:return text
    # Safari wraps JS return values in {result: ...} on some releases.
    if isinstance(value,dict) and 'result' in value:value=value['result']
    if isinstance(value,str):
        try:return json.loads(value)
        except ValueError:pass
    return value

def execute(name,args,store,browser):
    allowed=[x for x in store.all('browser_logins') if x.get('enabled') and x.get('has_password')]
    if name=='safari_saved_logins':return json.dumps([{'id':x['id'],'name':x.get('name',''),'website':x['origin']} for x in allowed])
    identity=args.get('login_id');record=next((x for x in allowed if x['id']==identity),None)
    if not record:raise ValueError('The owner has not enabled this login. Choose from the enabled login list.')
    origin=unpack(browser.call('safari_evaluate_javascript',{'expression':'return location.origin;'}))
    if origin!=record['origin']:raise ValueError('This login is only enabled for '+record['origin']+'. Open that website’s login page first.')
    selectors={
      'username':record.get('username_selector') or 'input[autocomplete="username"], input[type="email"], input[name="username"], input[name="login"]',
      'password':record.get('password_selector') or 'input[type="password"]',
      'submit':record.get('submit_selector') or 'button[type="submit"], input[type="submit"]'}
    password=get_secret(identity)
    # Recheck the exact origin in the same page execution that fills credentials.
    payload={'origin':record['origin'],'selectors':selectors,'username':record.get('username',''),'password':password}
    script='const entry='+json.dumps(payload)+';'+'''const expected=entry.origin, selectors=entry.selectors;
if(location.origin!==expected) return {ok:false,error:"Website changed before login"};
const u=document.querySelector(selectors.username),p=document.querySelector(selectors.password),s=document.querySelector(selectors.submit);
if(!u||!p||!s) return {ok:false,error:"Login fields or submit button not found; edit this login's field selectors"};
const setter=Object.getOwnPropertyDescriptor(HTMLInputElement.prototype,"value").set;
for(const [el,value] of [[u,entry.username],[p,entry.password]]) {setter.call(el,value);el.dispatchEvent(new Event("input",{bubbles:true}));el.dispatchEvent(new Event("change",{bubbles:true}));}
s.click();return {ok:true,submitted:true,origin:expected};'''
    try:
        result=unpack(browser.call('safari_evaluate_javascript',{'expression':script}))
        if not isinstance(result,dict) or not result.get('ok'):raise ValueError(str(result))
        return json.dumps({'submitted':True,'website':record['origin'],'login_name':record.get('name',''),'note':'Read the page to confirm sign-in or identify any additional step.'})
    except Exception as e:
        raise ValueError(str(e).replace(password,'[redacted]')) from None
