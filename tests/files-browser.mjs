import {chromium} from '@playwright/test';
import assert from 'node:assert/strict';
import {readFile,writeFile} from 'node:fs/promises';
import path from 'node:path';
import {fileURLToPath} from 'node:url';
const root=path.resolve(path.dirname(fileURLToPath(import.meta.url)),'..');
const url=process.env.FLOYDBOT_URL||'http://127.0.0.1:8815';
const browser=await chromium.launch({executablePath:'/Applications/Google Chrome.app/Contents/MacOS/Google Chrome',headless:true});
const context=await browser.newContext({viewport:{width:390,height:844},isMobile:true,hasTouch:true,acceptDownloads:true});
const page=await context.newPage();const results=[];const errors=[];page.on('pageerror',e=>errors.push(e.message));
try{
 await page.goto(url);await page.getByRole('button',{name:'Toggle sidebar'}).click();await page.getByRole('button',{name:/Files & drives/}).click();
 await page.getByRole('heading',{name:'Your Mac. All your drives.'}).waitFor();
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
}catch(e){await page.screenshot({path:root+'/evidence/screenshots/phone-files-failure.png',fullPage:true});throw e;}finally{await browser.close();}
