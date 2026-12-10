import http from 'node:http';
import {spawn, execFileSync} from 'node:child_process';
import {mkdtemp, readFile, mkdir, rm} from 'node:fs/promises';
import {tmpdir} from 'node:os';
import path from 'node:path';
import {fileURLToPath} from 'node:url';
import assert from 'node:assert/strict';
import {chromium} from '@playwright/test';

const repo = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..');
const evidence = path.join(repo, 'evidence/e2e-preview');
await mkdir(evidence, {recursive:true});
const checks = [];
const errors = [];
const check = (name, truth) => { assert.ok(truth, name); checks.push(name); console.log('PASS ' + name); };
const sleep = ms => new Promise(r => setTimeout(r, ms));

function textChunk(text) { return {choices:[{delta:{content:text}}]}; }
function usage() { return {choices:[{delta:{},finish_reason:'stop'}],usage:{prompt_tokens:20,completion_tokens:5}}; }
function toolChunk(name, args) {
  return {choices:[{delta:{tool_calls:[{index:0,id:'call_e2e',function:{name,arguments:JSON.stringify(args)}}]}}]};
}
function lastText(body) {
  const last = body.messages?.[body.messages.length-1];
  if (!last) return '';
  if (typeof last.content === 'string') return last.content;
  if (Array.isArray(last.content)) return last.content.map(x => x.text || '').join(' ');
  return '';
}
function stream(res, events, delay=0) {
  res.writeHead(200, {'Content-Type':'text/event-stream','Cache-Control':'no-cache','Connection':'keep-alive'});
  for (const event of events) res.write('data: ' + JSON.stringify(event) + '\n\n');
  res.write('data: [DONE]\n\n');
  res.end();
}
const fixture = http.createServer(async (req,res) => {
  if (req.method === 'GET' && req.url.endsWith('/models')) {
    res.writeHead(200, {'Content-Type':'application/json'});
    return res.end(JSON.stringify({data:[{id:'fixture'}]}));
  }
  let raw = ''; for await (const chunk of req) raw += chunk;
  const body = JSON.parse(raw || '{}');
  const text = lastText(body);
  const intent = text.includes('Owner task:') ? text.split('Owner task:').pop() : text;
  const last = body.messages?.[body.messages.length-1];
  if (last?.role === 'tool') return stream(res, [textChunk('The file is written. E2E-TOOL-COMPLETE.'), usage()]);
  if (/answer to your question/i.test(text)) return stream(res, [textChunk('Answer received.'), usage()]);
  if (/ask the owner|pick a direction/i.test(intent)) return stream(res, [toolChunk('ask_owner', {question:'Pick a direction', options:['A','B']}), usage()]);
  if (/use the tool/i.test(intent)) return stream(res, [toolChunk('write_file', {path:'e2e-created.txt', content:'E2E FILE'}), usage()]);
  if (/slow/i.test(intent)) {
    res.writeHead(200, {'Content-Type':'text/event-stream','Cache-Control':'no-cache','Connection':'keep-alive'});
    for (const piece of ['E2E-SLOW ', 'still ', 'working ', 'now ', 'done']) { res.write('data: ' + JSON.stringify(textChunk(piece)) + '\n\n'); await sleep(250); }
    res.write('data: ' + JSON.stringify(textChunk('E2E-SLOW-DONE')) + '\n\n');
    res.write('data: ' + JSON.stringify(usage()) + '\n\n'); res.write('data: [DONE]\n\n'); res.end(); return;
  }
  return stream(res, [textChunk('FIXTURE: ' + intent.slice(0,80)), usage()]);
});
await new Promise(r => fixture.listen(0, '127.0.0.1', r));
const fixturePort = fixture.address().port;
const dataDir = await mkdtemp(path.join(tmpdir(), 'floydbot-e2e-data-'));
const workspace = await mkdtemp(path.join(tmpdir(), 'floydbot-e2e-work-'));
execFileSync(path.join(repo, '.venv/bin/python'), ['-m','floydbot.server','--data-dir',dataDir,'--create-profile','owner/main'], {env:{...process.env, PYTHONPATH:path.join(repo,'platform')}, stdio:'ignore'});
const server = spawn(path.join(repo, '.venv/bin/python'), ['-m','floydbot.server','--port','0','--data-dir',dataDir], {cwd:path.join(repo,'platform'), stdio:['ignore','pipe','pipe']});
let base = '';
await new Promise((resolve, reject) => {
  const timer = setTimeout(() => reject(new Error('FloydBot did not start')), 15000);
  server.stdout.on('data', chunk => {
    const match = String(chunk).match(/http:\/\/127\.0\.0\.1:(\d+)/);
    if (match) { base = 'http://127.0.0.1:' + match[1]; clearTimeout(timer); resolve(); }
  });
  server.stderr.on('data', chunk => { if (!errors.includes(String(chunk))) errors.push(String(chunk)); });
  server.on('exit', code => reject(new Error('FloydBot exited ' + code)));
});
const api = async (url, data) => {
  const response = await fetch(base + url, {method:data === undefined ? 'GET' : 'POST', headers:{'Content-Type':'application/json'}, body:data === undefined ? undefined : JSON.stringify(data)});
  const result = await response.json();
  if (!response.ok) throw new Error(result.error || 'API ' + response.status);
  return result;
};
const provider = await api('/api/providers', {name:'E2E fixture', kind:'openai', base_url:'http://127.0.0.1:' + fixturePort + '/v1', model:'fixture'});
await api('/api/settings', {workspace, provider_id:provider.id, run_limits:{max_steps:20, max_seconds:120}});
await api('/api/memories', {bot_id:'floyd', text:'The owner prefers local-first tools.', scope:'bot', status:'accepted'});
await api('/api/tasks', {title:'E2E durable task', instructions:'Check the fixture', assignee_id:'floyd'});
const browser = await chromium.launch({executablePath:'/Applications/Google Chrome.app/Contents/MacOS/Google Chrome', headless:true});
const context = await browser.newContext({viewport:{width:1440,height:900}, acceptDownloads:true});
const page = await context.newPage();
page.on('pageerror', error => errors.push('pageerror: ' + error.message + '\n' + error.stack));
page.on('console', message => { if (message.type() === 'error' && !message.text().includes('favicon')) errors.push('console: ' + message.text()); });
try {
  await page.goto(base + '/');
  await page.locator('.welcome h1, #dashboard-view').first().waitFor({timeout:10000});
  check('Application boots', await page.locator('#sidebar').isVisible());
  check('Conversation is not a live region', (await page.locator('#conversation').getAttribute('aria-live')) === null);
  check('Dedicated live region exists', await page.locator('#live-announcer').count() === 1);
  check('PWA manifest linked', (await page.locator('link[rel="manifest"]').getAttribute('href')) === '/manifest.webmanifest');

  await page.locator('#new-chat').click();
  await page.locator('#prompt').fill('Use the tool to create a file');
  await page.locator('#send').click();
  await page.getByText('E2E-TOOL-COMPLETE', {exact:false}).waitFor({timeout:15000});
  check('Fixture tool run completes in the UI', true);
  check('Tool result rendered as a card', await page.locator('.tool-card').count() > 0);
  check('Tool created the real file', (await readFile(path.join(workspace, 'e2e-created.txt'), 'utf8')) === 'E2E FILE');
  const chatUrl = page.url();
  check('Conversation has a deep link', /#\/chat\/[0-9a-f]+/.test(chatUrl));
  await page.screenshot({path:path.join(evidence, 'chat-desktop.png'), fullPage:true});

  await page.reload();
  await page.getByText('E2E-TOOL-COMPLETE', {exact:false}).waitFor({timeout:10000});
  check('Reload restores the same conversation route', /#\/chat\/[0-9a-f]+/.test(page.url()));

  await page.locator('#prompt').fill('Unsaved draft survives reload');
  await sleep(600);
  await page.reload();
  await page.locator('#prompt').waitFor({timeout:10000});
  check('Draft survives reload', (await page.locator('#prompt').inputValue()) === 'Unsaved draft survives reload');
  await page.locator('#prompt').fill(''); await sleep(500);

  await page.locator('#new-chat').click();
  await page.locator('#prompt').fill('slow background job');
  await page.locator('#send').click();
  await sleep(500);
  await page.getByRole('button', {name:/Files & drives/}).click();
  await page.getByRole('heading', {name:'Files & drives'}).waitFor();
  await page.locator('#notification-bell .notification-badge:not([hidden])').waitFor({timeout:15000});
  check('Background completion produced an unread notification', await page.locator('#notification-bell .notification-badge:not([hidden])').isVisible());
  check('Run completion did not steal navigation', await page.getByRole('heading', {name:'Files & drives'}).isVisible());
  const slowChat = await page.evaluate(async () => (await (await fetch('/api/chats?limit=1')).json()).chats[0]);
  await page.locator(`[data-chat="${slowChat.id}"]`).click();
  await page.getByText('E2E-SLOW-DONE', {exact:false}).waitFor({timeout:15000});
  check('Background reply still lands in its conversation', true);

  const fork = page.locator('.message.assistant [data-fork-message]').last();
  await fork.click({force:true});
  await page.waitForFunction(() => location.hash.startsWith('#/chat/'));
  check('Fork opens a new conversation route', /#\/chat\//.test(page.url()));

  await page.evaluate(() => { location.hash = '#/library'; });
  await page.getByRole('heading', {name:'Library'}).waitFor({timeout:10000});
  check('Library lists the tool artifact', (await page.locator('.library-card').count()) > 0);
  await page.evaluate(() => { location.hash = '#/tasks'; });
  await page.getByRole('heading', {name:'Tasks'}).waitFor({timeout:10000});
  check('Tasks view lists durable work', (await page.locator('.task-card').count()) > 0);
  await page.evaluate(() => { location.hash = '#/capabilities'; });
  await page.getByRole('heading', {name:'Capabilities & permissions'}).waitFor({timeout:10000});
  check('Capabilities page reports native tools', (await page.locator('#capabilities-view').innerText()).includes('macOS permissions'));
  await page.evaluate(() => { location.hash = '#/bots/floyd/memory'; });
  await page.getByText('Memories', {exact:true}).waitFor({timeout:10000});
  check('Memory review surface renders accepted memory', (await page.locator('#profile-content').innerText()).includes('local-first tools'));

  await page.locator('#search').fill('E2E-SLOW-DONE');
  await page.locator('[data-search-chat]').first().waitFor({timeout:10000});
  check('Full-text conversation search returns a result', true);
  await page.locator('#search').fill('');

  await page.setViewportSize({width:390, height:844});
  await page.evaluate(() => { location.hash = '#/chat'; });
  await page.waitForTimeout(300);
  check('No horizontal overflow on phone', await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth + 1));
  check('Provider control remains visible on phone', await page.locator('#connection-pill').isVisible());
  const sendBox = await page.locator('#send').boundingBox();
  check('Touch send target is at least 40px', !!sendBox && sendBox.width >= 40 && sendBox.height >= 40);
  await page.locator('#menu').click();
  check('Tasks navigation is reachable on phone', await page.locator('[data-view="tasks"]').isVisible());
  await page.locator('[data-view="tasks"]').click();
  await page.getByRole('heading', {name:'Tasks'}).waitFor();
  await page.screenshot({path:path.join(evidence, 'tasks-phone.png'), fullPage:true});
  const sw = await page.evaluate(async () => { try { const reg = await navigator.serviceWorker.ready; return !!reg.active || !!reg.installing || !!reg.waiting; } catch { return false; } });
  check('Service worker is registered', sw);
  check('No browser script errors', errors.length === 0);
  await page.screenshot({path:path.join(evidence, 'phone-tasks.png'), fullPage:true});
} catch (error) {
  await page.screenshot({path:path.join(evidence, 'failure.png'), fullPage:true}).catch(() => {});
  await page.evaluate(() => {}).catch(() => {});
  console.error('E2E FAILED', error);
  console.error('Errors:', errors);
  process.exitCode = 1;
} finally {
  const result = {status:process.exitCode ? 'FAIL' : 'PASS', checks, errors, base, workspace, dataDir};
  await import('node:fs/promises').then(fs => fs.writeFile(path.join(evidence, 'results.json'), JSON.stringify(result, null, 2)));
  await browser.close(); fixture.close(); server.kill('SIGTERM');
  await sleep(500);
}
