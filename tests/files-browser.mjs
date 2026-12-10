/* Isolated file-workflow check: its own server and data directory, so a run never writes to the owner's instance. */
import {chromium} from '@playwright/test';
import assert from 'node:assert/strict';
import {readFile,writeFile,mkdtemp,rm} from 'node:fs/promises';
import {spawn, execFileSync} from 'node:child_process';
import net from 'node:net';
import {tmpdir} from 'node:os';
import path from 'node:path';
import {fileURLToPath} from 'node:url';
const root=path.resolve(path.dirname(fileURLToPath(import.meta.url)),'..');
const data=await mkdtemp(path.join(tmpdir(),'floydbot-files-'));
const port=await new Promise(resolve=>{const probe=net.createServer();probe.listen(0,'127.0.0.1',()=>{const value=probe.address().port;probe.close(()=>resolve(value));});});
execFileSync(path.join(root,'.venv/bin/python'), ['-m','floydbot.server','--data-dir',data,'--create-profile','owner/main'], {env:{...process.env, PYTHONPATH:path.join(root,'platform')}, stdio:'ignore'});
const server=spawn(path.join(root,'.venv/bin/python'),['-m','floydbot.server','--port',String(port),'--data-dir',data],{cwd:path.join(root,'platform'),stdio:['ignore','pipe','pipe']});
let logs='';server.stdout.on('data',chunk=>{logs+=chunk;});server.stderr.on('data',chunk=>{logs+=chunk;});
let ready=false;
for(let attempt=0;attempt<100&&!ready;attempt++){
 if(server.exitCode!==null)break;
 try{const response=await fetch(`http://127.0.0.1:${port}/api/health`);ready=response.ok&&(await response.json()).status==='running';}catch{}
 if(!ready)await new Promise(resolve=>setTimeout(resolve,100));
}
// Stop the isolated server and remove its data if setup fails before the main try/finally takes over.
const stopServer=async()=>{server.kill('SIGTERM');await rm(data,{recursive:true,force:true});};
if(!ready){await stopServer();assert.fail('isolated server should start\n'+logs);}
const url=`http://127.0.0.1:${port}`;
const browser=await chromium.launch({executablePath:'/Applications/Google Chrome.app/Contents/MacOS/Google Chrome',headless:true}).catch(async error=>{await stopServer();throw error;});
const context=await browser.newContext({viewport:{width:390,height:844},isMobile:true,hasTouch:true,acceptDownloads:true});
const page=await context.newPage();const results=[];const errors=[];page.on('pageerror',e=>errors.push(e.message));
try{
 await page.goto(url);await page.locator('#menu').click();await page.getByRole('button',{name:/Files & drives/}).click();
 await page.getByRole('textbox',{name:'Folder path',exact:true}).waitFor();
 for(const drive of ['/Volumes/Storage','/Volumes/SanDisk1Tb','/Volumes/applebottom']){
  await page.getByRole('textbox',{name:'Folder path',exact:true}).fill(drive);
  await page.getByRole('button',{name:'Open',exact:true}).click();
  await page.waitForFunction(p=>document.querySelector('.file-list')?.dataset.path===p,drive);
  await page.getByRole('button',{name:'New file'}).click();
  const path=drive+'/FLOYDBOT-verification/phone-editor-check.txt';
  await page.getByRole('textbox',{name:'File path',exact:true}).fill(path);
  await page.getByRole('textbox',{name:'File content',exact:true}).fill('Created through the phone layout over Tailscale.');
  await page.getByRole('button',{name:'Save file',exact:true}).click();
  await page.waitForFunction(p=>document.querySelector('#file-save-status')?.textContent.includes(p),path);
  assert.equal(await readFile(path,'utf8'),'Created through the phone layout over Tailscale.');
  await page.getByRole('textbox',{name:'File content',exact:true}).fill('Edited through the phone layout over Tailscale.');
  const response=page.waitForResponse(r=>r.url().endsWith('/api/file-save')&&r.request().method()==='POST');
  await page.getByRole('button',{name:'Save file',exact:true}).click();await response;
  const content=await readFile(path,'utf8');assert.equal(content,'Edited through the phone layout over Tailscale.');
  console.log('Download link',await page.getByRole('link',{name:'Download to this device ↓'}).getAttribute('href'));const [d]=await Promise.all([page.waitForEvent('download',{timeout:10000}),page.getByRole('link',{name:'Download to this device ↓'}).click()]);const received=await readFile(await d.path(),'utf8');assert.equal(received,content);
  results.push({drive,path,created:true,edited:true,downloaded:true,content});console.log('PASS phone-layout create/edit/download '+drive);
 }
 await page.screenshot({path:root+'/evidence/screenshots/phone-file-editor.png',fullPage:true});
 assert.equal(await page.evaluate(()=>document.documentElement.scrollWidth>innerWidth),false);
 await page.getByRole('button',{name:'Close editor'}).click();
 await page.locator('#drive-upload').setInputFiles({name:'phone-upload-check.txt',mimeType:'text/plain',buffer:Buffer.from('Uploaded from the mobile interface.')});
 await page.getByRole('button',{name:/phone-upload-check.txt/}).waitFor();
 assert.equal(await readFile('/Volumes/applebottom/phone-upload-check.txt','utf8'),'Uploaded from the mobile interface.');
 assert.deepEqual(errors,[]);
 await writeFile(root+'/evidence/file-workflows.json',JSON.stringify({status:'PASS',url,viewport:{width:390,height:844},physical_iphone_tested:false,results,upload_verified:true,script_errors:errors},null,2));
}catch(e){await page.screenshot({path:root+'/evidence/screenshots/phone-files-failure.png',fullPage:true});throw e;}finally{await browser.close();server.kill('SIGTERM');await rm(data,{recursive:true,force:true});}
