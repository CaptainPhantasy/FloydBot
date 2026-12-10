/* Isolated regression: interrupted runs expose Resume and the owner can stop all work. */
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
const data = await mkdtemp(path.join(tmpdir(), 'floydbot-run-controls-'));
execFileSync(path.join(repo, '.venv/bin/python'), ['-c', `
import sys, time
sys.path.insert(0, ${JSON.stringify(repo)})
from pathlib import Path
from floydbot.store import Store
s = Store(Path(sys.argv[1]))
s.put('chats', {'id': 'paused', 'title': 'Paused work', 'bot_id': 'floyd', 'created': 1, 'updated': 2})
s.put('chats', {'id': 'busy', 'title': 'Busy work', 'bot_id': 'floyd', 'created': 1, 'updated': 1})
s.put('runs', {'id': 'paused-run', 'chat_id': 'paused', 'bot_id': 'floyd', 'status': 'interrupted',
               'resumable': True, 'started': time.time() - 60, 'finished': time.time() - 50, 'prompt': 'work'})
s.put('runs', {'id': 'busy-run', 'chat_id': 'busy', 'bot_id': 'floyd', 'status': 'waiting',
               'started': time.time(), 'prompt': 'work'})
s.close()
`, data]);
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
  await page.evaluate(() => refresh());

  let resumes = 0, stops = 0;
  await page.route('**/api/resume', route => {
    resumes++;
    return route.fulfill({status: 200, contentType: 'application/json',
      body: JSON.stringify({id: 'paused-run', chat_id: 'paused', status: 'running'})});
  });
  await page.route('**/api/stop-all', route => {
    stops++;
    return route.fulfill({status: 200, contentType: 'application/json', body: JSON.stringify({stopped: ['busy-run']})});
  });
  await page.locator('#chat-list button[data-chat]').filter({hasText: 'Paused work'}).click();
  await page.waitForSelector('#resume-run', {timeout: 10000});
  await page.click('#resume-run');
  await page.waitForFunction(() => document.querySelector('#toast').textContent.includes('Resuming interrupted work'), null, {timeout: 10000});
  assert.equal(resumes, 1, 'Resume must dispatch exactly one resume request');

  await page.click('nav button[data-view="activity"]');
  await page.waitForSelector('#stop-all-runs', {timeout: 10000});
  await page.click('#stop-all-runs');
  await page.waitForSelector('#editor[open]');
  await page.click('#editor-form [type=submit]');
  await page.waitForFunction(() => document.querySelector('#toast').textContent.includes('Active work stopped'), null, {timeout: 10000});
  assert.equal(stops, 1, 'Stop all must dispatch exactly one request');
  assert.deepEqual(errors, [], 'no browser script errors');
  console.log('PASS: interrupted runs resume and global stop cancels active work');
} finally {
  if (browser) await browser.close();
  server.kill('SIGTERM');
  await rm(data, {recursive: true, force: true});
}
