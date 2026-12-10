/* Isolated regression: drafts stay with the chat where they were typed. */
import {chromium} from '@playwright/test';
import assert from 'node:assert/strict';
import {spawn, execFileSync} from 'node:child_process';
import {mkdtemp, rm} from 'node:fs/promises';
import net from 'node:net';
import {tmpdir} from 'node:os';
import path from 'node:path';
import {fileURLToPath} from 'node:url';

const repo = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..');
const sleep = ms => new Promise(r => setTimeout(r, ms));
const data = await mkdtemp(path.join(tmpdir(), 'floydbot-drafts-'));
const port = await new Promise(resolve => {
  const probe = net.createServer();
  probe.listen(0, '127.0.0.1', () => { const value = probe.address().port; probe.close(() => resolve(value)); });
});
execFileSync(path.join(repo, '.venv/bin/python'), ['-m','floydbot.server','--data-dir',data,'--create-profile','owner/main'], {env:{...process.env, PYTHONPATH:path.join(repo,'platform')}, stdio:'ignore'});
const server = spawn(path.join(repo, '.venv/bin/python'), ['-m', 'floydbot.server', '--port', String(port), '--data-dir', data],
  {cwd: path.join(repo, 'platform'), stdio: ['ignore', 'pipe', 'pipe']});
let logs = '';
server.stdout.on('data', chunk => { logs += chunk; });
server.stderr.on('data', chunk => { logs += chunk; });
let browser;
try {
  let ready = false;
  for (let attempt = 0; attempt < 100 && !ready; attempt++) {
    if (server.exitCode !== null) break;
    try {
      const response = await fetch(`http://127.0.0.1:${port}/api/health`);
      ready = response.ok && (await response.json()).status === 'running';
    } catch {}
    if (!ready) await sleep(100);
  }
  assert.ok(ready, 'isolated server should start\n' + logs);

  browser = await chromium.launch({executablePath: '/Applications/Google Chrome.app/Contents/MacOS/Google Chrome', headless: true});
  const page = await browser.newPage();
  const errors = [];
  page.on('pageerror', error => errors.push(error.message));
  await page.goto(`http://127.0.0.1:${port}/`);
  await page.waitForFunction(() => typeof window.refresh === 'function', null, {timeout: 15000});
  const chats = await page.evaluate(async () => {
    const create = async title => {
      const response = await fetch('/api/chats', {method: 'POST', headers: {'Content-Type': 'application/json'},
        body: JSON.stringify({bot_id: 'floyd', title})});
      return response.json();
    };
    const a = await create('Draft A'), b = await create('Draft B');
    await refresh();
    return {a, b};
  });

  await page.locator('#chat-list button').filter({hasText: 'Draft A'}).first().click();
  await page.waitForFunction(() => document.querySelector('#prompt'));
  await page.fill('#prompt', 'draft for A');
  await page.locator('#chat-list button').filter({hasText: 'Draft B'}).first().click();
  await page.waitForFunction(id => {
    const draft = localStorage.getItem('floydbot-draft:' + id);
    return draft && JSON.parse(draft).body === 'draft for A';
  }, chats.a.id, {timeout: 10000});
  assert.equal(await page.inputValue('#prompt'), '', 'switching chats must clear the composer');

  await page.fill('#prompt', 'draft for B');
  await page.locator('#chat-list button').filter({hasText: 'Draft A'}).first().click();
  await page.waitForFunction(() => document.querySelector('#prompt')?.value === 'draft for A', null, {timeout: 10000});
  await page.waitForFunction(id => {
    const draft = localStorage.getItem('floydbot-draft:' + id);
    return draft && JSON.parse(draft).body === 'draft for B';
  }, chats.b.id, {timeout: 10000});
  await page.fill('#prompt', 'send me once');
  let runRequests = 0;
  await page.route('**/api/run', route => {
    runRequests++;
    return route.fulfill({status: 200, contentType: 'application/json',
      body: JSON.stringify({id: 'fake-run', chat_id: chats.a.id})});
  });
  await page.route('**/api/events/fake-run*', route => route.fulfill({status: 200, contentType: 'application/json',
    body: JSON.stringify({run: {id: 'fake-run', chat_id: chats.a.id, status: 'complete'}, events: []})}));
  await page.click('#send');
  await page.keyboard.press('Enter');
  await page.waitForFunction(() => document.querySelector('#prompt')?.value === '', null, {timeout: 10000});
  assert.equal(runRequests, 1, 'the send button and Enter must dispatch exactly one run');
  const sentDraft = await page.evaluate(id => {
    const raw = localStorage.getItem('floydbot-draft:' + id);
    return raw ? JSON.parse(raw) : null;
  }, chats.a.id);
  assert.ok(!sentDraft || !sentDraft.body, 'a sent draft must be cleared');

  await page.click('#new-chat');
  await page.fill('#prompt', 'welcome draft');
  await page.waitForFunction(() => {
    const draft = JSON.parse(localStorage.getItem('floydbot-draft:new') || 'null');
    return draft && draft.body === 'welcome draft';
  }, null, {timeout: 10000});
  await page.click('#send');
  await page.waitForFunction(() => document.querySelector('#prompt')?.value === '', null, {timeout: 10000});
  await sleep(600);
  const welcomeDraft = await page.evaluate(() => JSON.parse(localStorage.getItem('floydbot-draft:new') || 'null'));
  assert.ok(!welcomeDraft || !welcomeDraft.body, 'sending from the welcome screen must not resurrect its draft');
  assert.deepEqual(errors, [], 'no browser script errors');
  console.log('PASS: per-chat drafts save on switch, restore correctly, and send once');
} finally {
  if (browser) await browser.close();
  server.kill('SIGTERM');
  await rm(data, {recursive: true, force: true});
}
