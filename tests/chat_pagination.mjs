/* Isolated regression: the sidebar can page beyond the first 500 conversations. */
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
const data = await mkdtemp(path.join(tmpdir(), 'floydbot-pagination-'));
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
  await page.evaluate(async () => {
    for (let index = 0; index < 501; index++) {
      await fetch('/api/chats', {method: 'POST', headers: {'Content-Type': 'application/json'},
        body: JSON.stringify({bot_id: 'floyd', title: 'Chat ' + String(index).padStart(3, '0')})});
    }
    await refresh();
  });
  const initial = await page.locator('#chat-list button[data-chat]').count();
  assert.equal(initial, 500, 'the first state page holds 500 conversations');
  assert.equal(await page.locator('#chat-list button', {hasText: 'Chat 000'}).count(), 0, 'the oldest chat starts unloaded');
  assert.ok(await page.locator('#load-older-chats').isVisible(), 'Load older must be offered');
  assert.equal((await page.locator('.chat-list-more small').textContent()).trim(), '500 of 501');
  await page.click('#load-older-chats');
  await page.waitForFunction(() => [...document.querySelectorAll('#chat-list button[data-chat]')]
    .some(button => button.textContent.includes('Chat 000')), null, {timeout: 10000});
  assert.equal(await page.locator('#chat-list button[data-chat]').count(), 501, 'the older page appends to the list');
  assert.equal(await page.locator('#load-older-chats').count(), 0, 'Load older disappears when everything is loaded');
  assert.equal((await page.locator('.chat-list-more small').textContent()).trim(), '501 of 501');
  assert.deepEqual(errors, [], 'no browser script errors');
  console.log('PASS: sidebar loads conversations beyond the first 500');
} finally {
  if (browser) await browser.close();
  server.kill('SIGTERM');
  await rm(data, {recursive: true, force: true});
}
