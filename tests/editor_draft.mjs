/* Isolated regression: closing the file editor keeps unsaved text, and reopening restores it. */
import {chromium} from '@playwright/test';
import assert from 'node:assert/strict';
import {spawn, execFileSync} from 'node:child_process';
import {mkdtemp, readFile, realpath, rm, writeFile} from 'node:fs/promises';
import net from 'node:net';
import {tmpdir} from 'node:os';
import path from 'node:path';
import {fileURLToPath} from 'node:url';

const repo = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..');
const sleep = ms => new Promise(r => setTimeout(r, ms));
const data = await mkdtemp(path.join(tmpdir(), 'floydbot-editor-'));
const saveDir = await realpath(await mkdtemp(path.join(tmpdir(), 'floydbot-save-')));
const port = await new Promise(resolve => {
  const probe = net.createServer();
  probe.listen(0, '127.0.0.1', () => { const value = probe.address().port; probe.close(() => resolve(value)); });
});
const python = path.join(repo, '.venv/bin/python');
let logs = '';
execFileSync(python, ['-m','floydbot.server','--data-dir',data,'--create-profile','owner/main'], {env:{...process.env, PYTHONPATH:path.join(repo,'platform')}, stdio:'ignore'});
const server = spawn(python, ['-m', 'floydbot.server', '--port', String(port), '--data-dir', data],
  {cwd: path.join(repo, 'platform'), stdio: ['ignore', 'pipe', 'pipe']});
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

  const original = path.join(saveDir, 'original.txt');
  const renamed = path.join(saveDir, 'renamed.txt');
  await writeFile(original, 'original text', 'utf8');
  await page.evaluate(([p, c]) => openFileEditor(p, c), [original, 'original text']);
  await page.fill('#save-file [name=path]', renamed);
  await page.fill('#file-content', 'saved under a new name');
  await page.click('#save-file button[type=submit]');
  await page.waitForFunction(() => document.querySelector('#file-save-status')?.textContent.startsWith('Saved'));
  assert.equal(await readFile(renamed, 'utf8'), 'saved under a new name', 'save should write the renamed file');
  await page.fill('#file-content', 'draft after rename');
  await page.click('#close-file');
  assert.equal(await page.evaluate(k => localStorage.getItem(k), 'floydbot-file-draft:' + renamed), 'draft after rename', 'draft should follow the saved path');
  assert.equal(await page.evaluate(k => localStorage.getItem(k), 'floydbot-file-draft:' + original), null, 'original path draft should be cleared');
  await page.evaluate(([p, c]) => openFileEditor(p, c), [renamed, 'saved under a new name']);
  assert.equal(await page.inputValue('#file-content'), 'draft after rename', 'reopening the saved path should restore its draft');
  await page.click('#discard-file-draft');
  await page.click('#close-file');

  const pending = path.join(saveDir, 'pending.txt');
  await writeFile(pending, 'pending original', 'utf8');
  await page.route('**/api/file-save', async route => { await sleep(350); await route.continue(); });
  await page.evaluate(([p, c]) => openFileEditor(p, c), [pending, 'pending original']);
  await page.fill('#file-content', 'first save');
  await page.click('#save-file button[type=submit]');
  await page.fill('#file-content', 'typed during save');
  await page.waitForFunction(() => document.querySelector('#file-save-status')?.textContent.startsWith('Saved'));
  assert.equal(await page.evaluate(k => localStorage.getItem(k), 'floydbot-file-draft:' + pending), 'typed during save', 'edits made during a save should be kept');
  await page.click('#close-file');
  assert.equal(await page.evaluate(k => localStorage.getItem(k), 'floydbot-file-draft:' + pending), 'typed during save', 'closing after the save should keep the newer edits');
  await page.evaluate(([p, c]) => openFileEditor(p, c), [pending, 'first save']);
  assert.equal(await page.inputValue('#file-content'), 'typed during save', 'reopening should restore the edits made during the save');
  await page.unroute('**/api/file-save');
  await page.click('#discard-file-draft');
  await page.click('#close-file');

  const fileA = path.join(saveDir, 'file-a.txt');
  const fileB = path.join(saveDir, 'file-b.txt');
  await writeFile(fileA, 'A original', 'utf8');
  await writeFile(fileB, 'B original', 'utf8');
  let releaseSave;
  await page.route('**/api/file-save', async route => {
    await new Promise(resolve => { releaseSave = resolve; });
    await route.continue();
  });
  await page.evaluate(([p, c]) => openFileEditor(p, c), [fileA, 'A original']);
  await page.fill('#file-content', 'A saved');
  await page.click('#save-file button[type=submit]');
  await page.evaluate(([p, c]) => openFileEditor(p, c), [fileB, 'B original']);
  await page.fill('#file-content', 'B draft');
  await page.evaluate(() => { const t = document.querySelector('#toast'); t.hidden = true; t.textContent = ''; });
  for (let i = 0; i < 50 && !releaseSave; i++) await sleep(10);
  assert.ok(releaseSave, 'save request should be intercepted');
  releaseSave();
  await page.waitForFunction(() => document.querySelector('#toast')?.textContent.includes('File saved on your Mac'), null, {timeout: 5000});
  await page.click('#close-file');
  assert.equal(await page.evaluate(k => localStorage.getItem(k), 'floydbot-file-draft:' + fileB), 'B draft', 'a pending save for another file must not clear this editor draft');
  await page.evaluate(([p, c]) => openFileEditor(p, c), [fileB, 'B original']);
  assert.equal(await page.inputValue('#file-content'), 'B draft', 'reopening B should restore its draft');
  await page.unroute('**/api/file-save');
  await page.click('#discard-file-draft');
  await page.click('#close-file');

  const fileC = path.join(saveDir, 'file-c.txt');
  await writeFile(fileC, 'C original', 'utf8');
  let releaseStale;
  await page.route('**/api/file-save', async route => {
    await new Promise(resolve => { releaseStale = resolve; });
    await route.continue();
  });
  await page.evaluate(([p, c]) => openFileEditor(p, c), [fileC, 'C original']);
  await page.fill('#file-content', 'C saved');
  await page.click('#save-file button[type=submit]');
  await page.click('#close-file');
  await page.evaluate(([p, c]) => openFileEditor(p, c), [fileC, 'C original']);
  await page.fill('#file-content', 'C newer draft');
  await page.click('#close-file');
  await page.evaluate(() => { const t = document.querySelector('#toast'); t.hidden = true; t.textContent = ''; });
  for (let i = 0; i < 50 && !releaseStale; i++) await sleep(10);
  assert.ok(releaseStale, 'stale save request should be intercepted');
  releaseStale();
  await page.waitForFunction(() => document.querySelector('#toast')?.textContent.includes('File saved on your Mac'), null, {timeout: 5000});
  assert.equal(await page.evaluate(k => localStorage.getItem(k), 'floydbot-file-draft:' + fileC), 'C newer draft', 'a stale same-file save must not clear a newer draft');
  await page.evaluate(([p, c]) => openFileEditor(p, c), [fileC, 'C saved']);
  assert.equal(await page.inputValue('#file-content'), 'C newer draft', 'reopening should restore the newer draft');
  await page.unroute('**/api/file-save');
  await page.click('#discard-file-draft');
  await page.click('#close-file');

  const fileD = path.join(saveDir, 'file-d.txt');
  await writeFile(fileD, 'D original', 'utf8');
  await page.evaluate(([p, c]) => openFileEditor(p, c), [fileD, 'D original']);
  await page.fill('#file-content', 'D older draft');
  await page.waitForTimeout(400);
  assert.equal(await page.evaluate(k => localStorage.getItem(k), 'floydbot-file-draft:' + fileD), 'D older draft', 'older draft should persist');
  await page.fill('#file-content', 'D saved');
  await page.click('#save-file button[type=submit]');
  await page.waitForFunction(() => document.querySelector('#file-save-status')?.textContent.startsWith('Saved'));
  assert.equal(await page.evaluate(k => localStorage.getItem(k), 'floydbot-file-draft:' + fileD), null, 'a successful save should clear the older draft');
  assert.equal(await readFile(fileD, 'utf8'), 'D saved', 'save should write the submitted content');
  await page.evaluate(([p, c]) => openFileEditor(p, c), [fileD, 'D saved']);
  assert.equal(await page.inputValue('#file-content'), 'D saved', 'reopening should not restore the obsolete draft');
  await page.click('#close-file');

  const fileE = path.join(saveDir, 'file-e.txt');
  await writeFile(fileE, 'E original', 'utf8');
  await page.evaluate(([p, c]) => openFileEditor(p, c), [fileE, 'E original']);
  await page.fill('#file-content', 'E draft');
  await page.waitForTimeout(400);
  await page.click('#close-file');
  await page.evaluate(([p, c]) => openFileEditor(p, c), [fileE, 'E original']);
  assert.equal(await page.inputValue('#file-content'), 'E draft', 'reopening should restore the inherited draft');
  await page.fill('#file-content', 'E saved');
  await page.click('#save-file button[type=submit]');
  await page.waitForFunction(() => document.querySelector('#file-save-status')?.textContent.startsWith('Saved'));
  assert.equal(await page.evaluate(k => localStorage.getItem(k), 'floydbot-file-draft:' + fileE), null, 'a reopened editor should clear the inherited draft after saving');
  await page.evaluate(([p, c]) => openFileEditor(p, c), [fileE, 'E saved']);
  assert.equal(await page.inputValue('#file-content'), 'E saved', 'reopening should not restore the inherited draft');
  await page.click('#close-file');

  assert.deepEqual(errors, [], 'no browser script errors');
  console.log('PASS: file editor drafts survive close, rename and in-flight saves');
} finally {
  if (browser) await browser.close();
  server.kill('SIGTERM');
  await rm(data, {recursive: true, force: true});
  await rm(saveDir, {recursive: true, force: true});
}
