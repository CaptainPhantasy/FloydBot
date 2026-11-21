/* Isolated regression: closing the file editor keeps unsaved text, and reopening restores it. */
import {chromium} from '@playwright/test';
import assert from 'node:assert/strict';
import {spawn} from 'node:child_process';
import {mkdtemp, rm} from 'node:fs/promises';
import net from 'node:net';
import {tmpdir} from 'node:os';
import path from 'node:path';
import {fileURLToPath} from 'node:url';

const repo = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..');
const sleep = ms => new Promise(r => setTimeout(r, ms));
const data = await mkdtemp(path.join(tmpdir(), 'floydbot-editor-'));
const port = await new Promise(resolve => {
  const probe = net.createServer();
  probe.listen(0, '127.0.0.1', () => { const value = probe.address().port; probe.close(() => resolve(value)); });
});
const python = path.join(repo, '.venv/bin/python');
let logs = '';
const server = spawn(python, ['-m', 'floydbot.server', '--port', String(port), '--data-dir', data],
  {cwd: repo, stdio: ['ignore', 'pipe', 'pipe']});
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
  await page.waitForFunction(() => typeof window.openFileEditor === 'function', null, {timeout: 15000});
  await page.evaluate(() => {
    const holder = document.createElement('div');
    holder.id = 'file-editor';
    document.body.append(holder);
  });

  const file = '/tmp/floydbot-editor-check.txt';
  const key = 'floydbot-file-draft:' + file;
  await page.evaluate(p => openFileEditor(p, 'original text'), file);
  await page.fill('#file-content', 'first draft');
  await page.waitForTimeout(400);
  assert.equal(await page.evaluate(k => localStorage.getItem(k), key), 'first draft', 'typing should persist a draft');

  await page.click('#close-file');
  await page.evaluate(p => openFileEditor(p, 'original text'), file);
  assert.equal(await page.inputValue('#file-content'), 'first draft', 'reopening should restore the draft');
  assert.match(await page.textContent('#file-save-status'), /Unsaved draft restored/);

  await page.click('#discard-file-draft');
  assert.equal(await page.inputValue('#file-content'), 'original text', 'discard should restore disk content');
  assert.equal(await page.evaluate(k => localStorage.getItem(k), key), null, 'discard should clear the stored draft');

  await page.fill('#file-content', 'second draft');
  await page.click('#close-file');
  assert.equal(await page.evaluate(k => localStorage.getItem(k), key), 'second draft', 'closing immediately after typing should keep the draft');
  await page.evaluate(p => openFileEditor(p, 'original text'), file);
  assert.equal(await page.inputValue('#file-content'), 'second draft', 'second reopen should restore the kept draft');
  assert.deepEqual(errors, [], 'no browser script errors');
  console.log('PASS: file editor draft retained across close and reopen');
} finally {
  if (browser) await browser.close();
  server.kill('SIGTERM');
  await rm(data, {recursive: true, force: true});
}
