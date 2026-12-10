// Visual check of the two-sided chat thread in real Chrome at phone, tablet and desktop sizes.
// Run on the Mac: node tests/chat_thread.mjs   Screenshots land in evidence/chat-thread/.
import http from 'node:http';
import {spawn, execFileSync} from 'node:child_process';
import {mkdtemp, mkdir} from 'node:fs/promises';
import {existsSync} from 'node:fs';
import {tmpdir} from 'node:os';
import path from 'node:path';
import {fileURLToPath} from 'node:url';
import assert from 'node:assert/strict';
import {chromium} from '@playwright/test';

const repo = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..');
const evidence = path.join(repo, 'evidence/chat-thread');
await mkdir(evidence, {recursive:true});
const python = existsSync(path.join(repo, '.venv/bin/python')) ? path.join(repo, '.venv/bin/python') : 'python3';
const chrome = process.env.FLOYDBOT_CHROME || '/Applications/Google Chrome.app/Contents/MacOS/Google Chrome';
const checks = [], errors = [];
const check = (name, truth) => { assert.ok(truth, name); checks.push(name); console.log('PASS ' + name); };
// Screens slide in; wait for every animation to finish so a screenshot shows the settled layout.
const settle = page => page.waitForFunction(() => document.getAnimations().every(a => a.playState !== 'running'), null, {timeout:5000}).catch(() => {});
let current = null;

const chunk = t => ({choices:[{delta:{content:t}}]});
const end = {choices:[{delta:{},finish_reason:'stop'}],usage:{prompt_tokens:20,completion_tokens:5}};
const fixture = http.createServer(async (req, res) => {
  if (req.method === 'GET' && req.url.endsWith('/models')) { res.writeHead(200, {'Content-Type':'application/json'}); return res.end('{"data":[{"id":"fixture"}]}'); }
  let raw = ''; for await (const c of req) raw += c;
  const last = JSON.parse(raw || '{}').messages?.at(-1);
  const text = typeof last?.content === 'string' ? last.content : (last?.content || []).map(x => x.text || '').join(' ');
  const ask = (text.includes('Owner task:') ? text.split('Owner task:').pop() : text).trim();
  const reply = /long/i.test(ask)
    ? 'Here is a longer answer so the bubble wraps across several lines. It should stay on the left, next to the bot portrait, and never stretch the full width of the screen.\n\n- First point\n- Second point'
    : 'Got it: ' + ask.slice(0, 60);
  res.writeHead(200, {'Content-Type':'text/event-stream'});
  res.write('data: ' + JSON.stringify(chunk(reply)) + '\n\n'); res.write('data: ' + JSON.stringify(end) + '\n\ndata: [DONE]\n\n'); res.end();
});
await new Promise(r => fixture.listen(0, '127.0.0.1', r));
const dataDir = await mkdtemp(path.join(tmpdir(), 'floydbot-chat-data-'));
const workspace = await mkdtemp(path.join(tmpdir(), 'floydbot-chat-work-'));
execFileSync(python, ['-m','floydbot.server','--data-dir',dataDir,'--create-profile','owner/main'], {env:{...process.env, PYTHONPATH:path.join(repo,'platform')}, stdio:'ignore'});
const server = spawn(python, ['-m','floydbot.server','--port','0','--data-dir',dataDir], {cwd:path.join(repo,'platform'), stdio:['ignore','pipe','pipe']});
let base = '';
await new Promise((resolve, reject) => {
  const timer = setTimeout(() => reject(new Error('FloydBot did not start')), 15000);
  server.stdout.on('data', c => { const m = String(c).match(/http:\/\/127\.0\.0\.1:(\d+)/); if (m) { base = 'http://127.0.0.1:' + m[1]; clearTimeout(timer); resolve(); } });
});
const api = async (u, d) => { const r = await fetch(base + u, {method:d === undefined ? 'GET' : 'POST', headers:{'Content-Type':'application/json'}, body:d === undefined ? undefined : JSON.stringify(d)}); const j = await r.json(); if (!r.ok) throw new Error(j.error); return j; };
const provider = await api('/api/providers', {name:'Chat fixture', kind:'openai', base_url:'http://127.0.0.1:' + fixture.address().port + '/v1', model:'fixture'});
await api('/api/settings', {workspace, provider_id:provider.id});

const browser = await chromium.launch({executablePath:chrome, headless:true});
const layouts = [['phone',393,852,true],['tablet',820,1180,true],['desktop',1440,900,false]];
try {
  for (const [name, width, height, touch] of layouts) {
    const context = await browser.newContext({viewport:{width, height}, hasTouch:touch, isMobile:touch && width < 500, deviceScaleFactor:2});
    // Each size starts from a fresh conversation: put the earlier sizes' chats away first.
    for (const c of (await api('/api/chats?limit=500&archived=0')).chats || []) await api('/api/chat-update', {id:c.id, archived:true});
    const page = await context.newPage(); current = {page, name};
    page.on('pageerror', e => errors.push(name + ': ' + e.message));
    await page.goto(base + '/');
    await page.locator('#dashboard-view [data-staff-chat]').first().waitFor({timeout:15000});
    if (width <= 800 && await page.locator('#dashboard-view [data-staff-chat]').first().isHidden()) await page.goto(base + '/#/bots');
    await settle(page); await page.screenshot({path:path.join(evidence, name + '-staff-room.png')});
    await page.locator('[data-staff-chat]:visible').first().click();
    // The bot's chat is made on the first tap, so wait for its screen before checking it.
    await page.locator('#conversation .chat-intro').waitFor({timeout:10000});
    check(`${name}: the chat opens as its own screen`, await page.locator('#team-panel').isHidden() && await page.locator('#sidebar').isHidden());
    await settle(page); await page.screenshot({path:path.join(evidence, name + '-new-chat.png')});
    for (const ask of ['Hi there', 'Can you give me a long answer?', 'Thanks']) {
      await page.locator('#prompt').fill(ask);
      await page.locator('#send').click();
      await page.waitForFunction(n => document.querySelectorAll('#conversation > .message.assistant:not(.live-message)').length >= n, ['Hi there','Can you give me a long answer?','Thanks'].indexOf(ask) + 1, {timeout:15000});
      await page.waitForFunction(() => !document.querySelector('#conversation .live-message') && !document.querySelector('#send').disabled);
    }
    const geo = await page.evaluate(() => {
      const box = el => el.getBoundingClientRect();
      const conv = box(document.querySelector('#conversation'));
      const cs = getComputedStyle(document.querySelector('#conversation'));
      const pad = parseFloat(cs.paddingRight), padLeft = parseFloat(cs.paddingLeft);
      const you = [...document.querySelectorAll('#conversation > .message.user .bubble')].map(box);
      const bot = [...document.querySelectorAll('#conversation > .message.assistant .bubble')].map(box);
      return {conv:{left:conv.left, right:conv.right, width:conv.width}, pad, padLeft, you, bot,
        overflow:document.documentElement.scrollWidth > innerWidth + 1,
        send:box(document.querySelector('#send')),
        more:getComputedStyle(document.querySelector('#chat-more')).display,
        actions:getComputedStyle(document.querySelector('#chat-actions')).visibility};
    });
    check(`${name}: your bubbles sit against the right edge`, geo.you.every(b => geo.conv.right - geo.pad - b.right < 4));
    check(`${name}: bot bubbles sit on the left, past the portrait`, geo.bot.every(b => b.left - (geo.conv.left + geo.padLeft) < 90));
    check(`${name}: bubbles never span the full thread`, [...geo.you, ...geo.bot].every(b => b.width < geo.conv.width * 0.9));
    check(`${name}: turns alternate down the screen`, geo.you[0].top < geo.bot[0].top && geo.bot[0].top < geo.you[1].top);
    check(`${name}: no sideways scrolling`, !geo.overflow);
    check(`${name}: send button is a comfortable tap target`, geo.send.width >= 40 && geo.send.height >= 40);
    check(`${name}: conversation options ${width < 1100 ? 'fold into one menu' : 'show inline'}`, width < 1100 ? geo.more !== 'none' && geo.actions === 'hidden' : geo.more === 'none' && geo.actions === 'visible');
    await settle(page); await page.screenshot({path:path.join(evidence, name + '-thread.png')});
    await page.locator('#chat-history-toggle').click();
    check(`${name}: Chats lists this bot's conversations`, await page.locator('#chat-history [data-history-chat]').count() >= 1);
    await settle(page); await page.screenshot({path:path.join(evidence, name + '-chats.png')});
    await page.keyboard.press('Escape');
    await page.locator('#model-switch').click();
    check(`${name}: the model menu opens from the header`, await page.locator('#model-menu').isVisible());
    await settle(page); await page.screenshot({path:path.join(evidence, name + '-models.png')});
    await page.keyboard.press('Escape');
    await page.keyboard.press(process.platform === 'darwin' ? 'Meta+k' : 'Control+k');
    check(`${name}: the command palette opens`, await page.locator('#palette').isVisible());
    await settle(page); await page.screenshot({path:path.join(evidence, name + '-palette.png')});
    await page.keyboard.press('Escape');
    if (touch) {
      await page.locator('#conversation > .message.assistant .bubble').last().tap();
      check(`${name}: tapping a bot bubble shows Copy and Fork`, await page.locator('#conversation > .message.assistant.show-actions [data-copy-message]').isVisible());
      await settle(page); await page.screenshot({path:path.join(evidence, name + '-actions.png')});
    }
    await context.close();
  }
  check('No browser script errors', errors.length === 0);
  console.log(checks.length + ' checks passed. Screenshots: ' + evidence);
} catch (e) {
  console.error('CHAT THREAD CHECK FAILED', e.message, errors);
  if (current) await current.page.screenshot({path:path.join(evidence, current.name + '-failure.png')}).catch(() => {});
  process.exitCode = 1;
} finally {
  await browser.close(); server.kill(); fixture.closeAllConnections(); fixture.close();
}
