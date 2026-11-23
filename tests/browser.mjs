import { chromium } from '@playwright/test';
import { mkdir, writeFile, readFile } from 'node:fs/promises';
import assert from 'node:assert/strict';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

const root=path.resolve(path.dirname(fileURLToPath(import.meta.url)),'..');
const port=process.env.FLOYDBOT_PORT||'8815';
await mkdir(root+'/workspace',{recursive:true});
await mkdir(root+'/evidence/screenshots',{recursive:true});
const browser=await chromium.launch({executablePath:'/Applications/Google Chrome.app/Contents/MacOS/Google Chrome',headless:true});
const context=await browser.newContext({viewport:{width:1440,height:900},acceptDownloads:true});
const page=await context.newPage();
const errors=[];page.on('pageerror',e=>errors.push(e.message));
const checks=[];
function check(name,truth){assert.ok(truth,name);checks.push(name);console.log('PASS '+name);}
async function state(){return page.evaluate(async()=>await(await fetch('/api/state')).json());}
try {
  await page.goto(`http://127.0.0.1:${port}/`);
  await page.getByRole('heading',{name:'Your next idea. Already in motion.'}).waitFor();
  await page.screenshot({animations:'disabled',path:root+'/evidence/screenshots/desktop-home.png',fullPage:true});
  await page.getByRole('button',{name:'Settings & connections'}).click();
  let s=await state();
  if(!s.providers.some(p=>p.name==='Ollama · DeepSeek cloud')) {
    await page.getByRole('button',{name:'Add provider'}).click();
    await page.getByLabel('API format').selectOption('ollama');
    await page.getByLabel('Connection name').fill('Ollama · DeepSeek cloud');
    await page.getByLabel('Model name',{exact:true}).fill('deepseek-v4.1-flash:cloud');
    await page.getByRole('button',{name:'Save',exact:true}).click();
    await page.getByRole('dialog').waitFor({state:'hidden'});
  }
  await page.getByRole('button',{name:'Find models'}).first().click();
  await page.getByLabel('Available models').selectOption('deepseek-v4.1-flash:cloud');
  await page.getByLabel('Default working directory').fill(root+'/workspace');
  await page.getByRole('button',{name:'Save preferences'}).click();
  await page.getByText('Preferences saved.',{exact:true}).waitFor();
  s=await state();check('Provider saved through setup and real model list retrieved',s.providers.some(p=>p.model==='deepseek-v4.1-flash:cloud'));
  check('Coding default remains the user’s choice',!s.settings.coding.id);
  await page.screenshot({animations:'disabled',path:root+'/evidence/screenshots/settings.png',fullPage:true});
  await page.getByRole('button',{name:'New conversation'}).click();
  s=await state();
  let live=s.runs.find(r=>r.status==='complete'&&r.mode==='chat'&&r.model==='deepseek-v4.1-flash:cloud');
  if(!live) {
    await page.getByRole('textbox',{name:'Message',exact:true}).fill('Use write_file to create floydbot-live-check.txt containing "FLOYDBOT live tool test passed". Then read it back with read_file and report the contents.');
    await page.getByRole('button',{name:'Send message',exact:true}).click();
    await page.waitForFunction(async()=>{const s=await(await fetch('/api/state')).json();return s.runs.some(r=>r.status==='complete'&&r.mode==='chat'&&r.model==='deepseek-v4.1-flash:cloud');},{},{timeout:240000});
    s=await state();live=s.runs.find(r=>r.status==='complete'&&r.mode==='chat'&&r.model==='deepseek-v4.1-flash:cloud');
  }
  await page.locator(`[data-chat="${live.chat_id}"]`).click();
  const chat=await page.evaluate(async id=>await(await fetch('/api/chats/'+id)).json(),live.chat_id);
  const writeCall=chat.messages.flatMap(m=>m.tool_calls||[]).find(t=>t.function.name==='write_file');
  const expected=JSON.parse(writeCall.function.arguments).content;
  check('Live model wrote exactly the bytes passed to the real workspace tool',(await readFile(root+'/workspace/floydbot-live-check.txt','utf8'))===expected&&expected.includes('FLOYDBOT live tool test passed'));
  check('Live model read its output back',chat.messages.some(m=>m.role==='tool'&&m.name==='read_file'&&m.content===expected));
  await page.screenshot({animations:'disabled',path:root+'/evidence/screenshots/live-tool-result.png',fullPage:true});
  await page.reload();
  await page.locator(`[data-chat="${live.chat_id}"]`).click();
  await page.waitForFunction(()=>document.querySelector('#conversation').innerText.includes('FLOYDBOT live tool test passed'));
  check('Conversation survived reload',(await page.locator('#conversation').innerText()).includes('FLOYDBOT live tool test passed'));
  const downloadPromise=page.waitForEvent('download');await page.getByRole('button',{name:'Export',exact:true}).click();const download=await downloadPromise;await download.saveAs(root+'/evidence/live-conversation.md');check('Conversation exports to a real Markdown file',(await readFile(root+'/evidence/live-conversation.md','utf8')).includes('write_file'));
  // Exercise the selected program route without spending another provider call.
  await writeFile(root+'/workspace/coding-check.py','import pathlib,sys\npathlib.Path("coding-platform-check.txt").write_text(sys.argv[1])\nprint("Coding platform executed successfully")\n');
  await page.getByRole('button',{name:'Settings & connections'}).click();
  await page.getByLabel('Default coding platform').selectOption('custom');
  await page.getByLabel('Command or full executable path').fill('/opt/homebrew/bin/python3');
  await page.getByLabel('Arguments (JSON array)').fill(JSON.stringify([root+'/workspace/coding-check.py','{prompt}']));
  await page.getByRole('button',{name:'Save preferences'}).click();
  await page.getByText('Preferences saved.',{exact:true}).waitFor();
  await page.getByRole('button',{name:'New conversation'}).click();
  await page.getByLabel('Work mode').selectOption('code');
  await page.getByRole('textbox',{name:'Message',exact:true}).fill('FLOYDBOT selected coding program check');
  await page.getByRole('button',{name:'Send message',exact:true}).click();
  await page.getByText('Coding platform executed successfully',{exact:true}).waitFor({timeout:15000});
  check('Coding mode ran the selected custom program',(await readFile(root+'/workspace/coding-platform-check.txt','utf8')).includes('FLOYDBOT selected coding program check'));
  await page.getByRole('button',{name:'Settings & connections'}).click();
  await page.getByLabel('Default coding platform').selectOption('');
  await page.getByRole('button',{name:'Save preferences'}).click();
  await page.getByText('Preferences saved.',{exact:true}).waitFor();
  await page.getByRole('button',{name:/My bots/}).click();
  await page.getByRole('button',{name:'New bot'}).click();
  await page.getByLabel('Name',{exact:true}).fill('Project partner');
  await page.getByLabel('Instructions',{exact:true}).fill('Help finish projects. Explain results plainly.');
  await page.getByLabel('Knowledge & reference material').fill('FLOYDBOT is local. The owner chooses the model and coding platform.');
  await page.getByRole('button',{name:'Save',exact:true}).click();
  await page.getByRole('dialog').waitFor({state:'hidden'});
  check('Custom bot and knowledge persist',(await state()).bots.some(b=>b.name==='Project partner'&&b.knowledge.includes('owner')));
  await page.getByRole('button',{name:'New conversation'}).click();
  await page.getByLabel('Work mode').selectOption('chat');
  for(const size of [{width:1440,height:900},{width:390,height:844}]) {
    await page.setViewportSize(size);
    await page.waitForFunction(()=>!document.body.classList.contains('menu-open'));
    await page.getByRole('heading',{name:'Your next idea. Already in motion.'}).waitFor();
    await page.screenshot({animations:'disabled',path:root+`/evidence/screenshots/home-${size.width}.png`,fullPage:true});
    check('No horizontal overflow at '+size.width,await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth));
    if(size.width===390)await page.getByRole('button',{name:'Toggle sidebar'}).click();
    await page.getByRole('button',{name:'Settings & connections'}).click();
    await page.getByRole('heading',{name:'Make it yours.'}).waitFor();
    await page.waitForFunction(()=>!document.body.classList.contains('menu-open'));
    check('Settings fit at '+size.width,await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth));
    await page.screenshot({animations:'disabled',path:root+`/evidence/screenshots/settings-${size.width}.png`,fullPage:true});
    if(size.width===390)await page.getByRole('button',{name:'Toggle sidebar'}).click();
    await page.getByRole('button',{name:'New conversation'}).click();
  }
  check('No browser script errors',errors.length===0);
  await writeFile(root+'/evidence/browser-results.json',JSON.stringify({status:'PASS',checks,errors,live_run:live},null,2));
} catch(error) {
  await page.screenshot({animations:'disabled',path:root+'/evidence/screenshots/browser-failure.png',fullPage:true});
  await writeFile(root+'/evidence/browser-results.json',JSON.stringify({status:'FAIL',checks,errors,error:String(error)},null,2));
  throw error;
} finally {await browser.close();}
