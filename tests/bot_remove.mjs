/* Isolated regression: a bot can be deleted from its card in two clicks; the built-in Floyd bot cannot. */
import {chromium} from '@playwright/test';
import assert from 'node:assert/strict';
import {spawn, execFileSync} from 'node:child_process';
import {mkdtemp, mkdir, rm, writeFile} from 'node:fs/promises';
import net from 'node:net';
import {tmpdir} from 'node:os';
import path from 'node:path';
import {fileURLToPath} from 'node:url';

const repo = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..');
const evidence = path.join(repo, 'evidence/bot-remove');
await mkdir(evidence, {recursive:true});
const sleep = ms => new Promise(r => setTimeout(r, ms));
const data = await mkdtemp(path.join(tmpdir(), 'floydbot-bot-remove-'));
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
const checks = [];
const check = (name, truth) => { assert.ok(truth, name); checks.push(name); console.log('PASS ' + name); };
const base = `http://127.0.0.1:${port}`;
const state = async () => (await fetch(base + '/api/state')).json();
let browser;
try {
  let ready = false;
  for (let attempt = 0; attempt < 100 && !ready; attempt++) {
    if (server.exitCode !== null) break;
    try {
      const response = await fetch(base + '/api/health');
      ready = response.ok && (await response.json()).status === 'running';
    } catch {}
    if (!ready) await sleep(100);
  }
  assert.ok(ready, 'isolated server should start\n' + logs);
  const spare = async name => {
    const response = await fetch(base + '/api/bots', {method:'POST', headers:{'Content-Type':'application/json'},
      body: JSON.stringify({name, instructions:'A throwaway bot for the delete check.'})});
    assert.ok(response.ok, 'create ' + name + ' ' + response.status);
    return (await state()).bots.find(b => b.name === name).id;
  };
  browser = await chromium.launch({executablePath:'/Applications/Google Chrome.app/Contents/MacOS/Google Chrome', headless:true});
  for (const [label, width, height] of [['desktop', 1440, 900], ['tablet', 820, 1180], ['phone', 393, 852]]) {
    for (const mode of ['visual', 'text']) {
      const tag = `${label} ${mode}`;
      const name = `Spare ${label} ${mode}`;
      const id = await spare(name);
      const context = await browser.newContext({viewport:{width, height}, ...(label === 'phone' ? {isMobile:true, hasTouch:true} : {})});
      const page = await context.newPage();
      const errors = [];
      page.on('pageerror', error => errors.push(error.message));
      await page.goto(base + '/');
      // The app is ready once its "Opening FloydBot" notice is gone; taps before then are undone by the first render.
      await page.locator('.startup-status').waitFor({state:'detached'});
      await page.locator(`header button[data-interface="${mode}"]`).click();
      if (label === 'tablet' && mode === 'visual') {
        // At 820px the Team panel starts hidden, so the first tap on Team must open it.
        const toggle = page.locator('#panel-toggle');
        check('tablet visual: Team starts closed and says so', !(await page.locator('#team-panel').isVisible()) && await toggle.getAttribute('aria-expanded') === 'false');
        await toggle.click();
        await page.locator('#team-panel').waitFor({state:'visible', timeout:3000});
        check('tablet visual: the first tap on Team opens it', await toggle.getAttribute('aria-expanded') === 'true');
        await page.locator('#panel-close').click();
        await page.locator('#team-panel').waitFor({state:'hidden', timeout:3000});
      }
      // Wait for the slide-out menu to finish opening, as a person would, before tapping inside it.
      if (label === 'phone') { await page.locator('#menu').click(); await page.waitForFunction(() => document.querySelector('#sidebar').getBoundingClientRect().left >= 0); }
      await page.locator('#sidebar nav [data-view="bots"]').click();
      if (label === 'phone') await page.waitForFunction(() => document.querySelector('#sidebar').getBoundingClientRect().right <= 0);
      const card = page.locator(`#bots-view [data-bot-card="${id}"]`);
      const del = card.locator('[data-delete-bot]');
      await del.scrollIntoViewIfNeeded();
      check(`${tag}: the card offers Delete`, await del.count() === 1 && await del.isVisible());
      check(`${tag}: the built-in Floyd card offers no Delete`, await page.locator('[data-bot-card="floyd"] [data-delete-bot]').count() === 0);
      check(`${tag}: no horizontal overflow`, await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth));
      const hit = await del.evaluate(el => {
        const r = el.getBoundingClientRect();
        return {reaches: document.elementFromPoint(r.left + r.width / 2, r.top - 5) === el && document.elementFromPoint(r.left + r.width / 2, r.bottom + 5) === el, height: r.height};
      });
      check(`${tag}: touch area reaches 44 px`, hit.reaches && hit.height + 12 >= 44);
      if (label === 'desktop' && mode === 'visual') {
        const rest = await del.evaluate(el => { const s = getComputedStyle(el); return {color: s.color, property: s.transitionProperty, duration: s.transitionDuration, easing: s.transitionTimingFunction}; });
        await del.hover();
        await page.waitForTimeout(260);
        const hovered = await del.evaluate(el => getComputedStyle(el).color);
        await page.emulateMedia({reducedMotion:'reduce'});
        const reduced = await del.evaluate(el => getComputedStyle(el).transitionDuration);
        await page.emulateMedia({reducedMotion:'no-preference'});
        await page.mouse.move(0, 0);
        check('Delete emphasis: color 180ms ease-out on hover, and none under reduced motion',
          rest.property === 'color' && rest.duration === '0.18s' && rest.easing === 'ease-out' && hovered !== rest.color && reduced === '0s');
      }
      await card.screenshot({path: path.join(evidence, `${label}-${mode}-card.png`)});
      if (label !== 'phone') {
        await del.focus();
        await page.keyboard.press('Enter');
        await page.locator('#editor[open]').waitFor();
        await page.keyboard.press('Escape');
        await page.locator('#editor').waitFor({state:'hidden'});
        check(`${tag}: keyboard opens the confirmation and Escape keeps the bot`, (await state()).bots.some(b => b.id === id));
      }
      let clicks = 0;
      await del.click(); clicks++;
      await page.locator('#editor[open] h2').waitFor();
      check(`${tag}: first click opens the existing confirmation`, await page.locator('#editor h2').innerText() === `Delete ${name}?`);
      check(`${tag}: confirmation names the permanent action`, await page.locator('#editor-form [type=submit]').innerText() === 'Delete permanently');
      await page.screenshot({path: path.join(evidence, `${label}-${mode}-confirm.png`)});
      await page.locator('#editor-form [type=submit]').click(); clicks++;
      await card.waitFor({state:'detached'});
      await page.locator('#editor').waitFor({state:'hidden'});
      check(`${tag}: bot deleted in two clicks`, clicks === 2 && !(await state()).bots.some(b => b.id === id));
      if (label === 'desktop' && mode === 'visual') {
        await page.locator('#add-bot').click();
        await page.locator('#editor[open]').waitFor();
        check('a later dialog does not inherit the destructive Save style',
          await page.locator('#editor-form [type=submit]').evaluate(b => b.textContent === 'Save' && !b.classList.contains('danger-fill')));
        await page.locator('#close-editor').click();
      }
      // Wait for the slide-out menu to finish opening, as a person would, before tapping inside it.
      if (label === 'phone') { await page.locator('#menu').click(); await page.waitForFunction(() => document.querySelector('#sidebar').getBoundingClientRect().left >= 0); }
      await page.locator('#sidebar nav [data-view="dashboard"]').click();
      if (label === 'phone') await page.waitForFunction(() => document.querySelector('#sidebar').getBoundingClientRect().right <= 0);
      await page.locator('#dashboard-view:not([hidden])').waitFor();
      check(`${tag}: gone from the cards on both screens, the staff rail and the bot selector`,
        await page.locator(`[data-bot-card="${id}"]`).count() === 0 &&
        await page.locator(`#staff-rail [data-staff-chat="${id}"]`).count() === 0 &&
        await page.locator(`#bot-select option[value="${id}"]`).count() === 0);
      check(`${tag}: no browser script errors`, errors.length === 0);
      await context.close();
    }
  }
  await writeFile(path.join(evidence, 'results.json'), JSON.stringify({status:'PASS', checks}, null, 2));
} catch (error) {
  await writeFile(path.join(evidence, 'results.json'), JSON.stringify({status:'FAIL', checks, error:String(error)}, null, 2));
  throw error;
} finally {
  if (browser) await browser.close();
  server.kill('SIGTERM');
  await rm(data, {recursive: true, force: true});
}
