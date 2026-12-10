/* Setup, users, profiles, sharing and phone access, end to end in a real browser at three screen sizes.

   Every size gets its own real platform server on its own temporary data root, so nothing here touches a real
   instance. Tailscale is a fake program (tests/fake_tailscale.py): this never runs the real one. A small local
   server stands in for a model provider. Screenshots of the wizard and of the account menu go to
   /tmp/floydbot-stage3-shots/. */
import { chromium, expect } from '@playwright/test';
import { mkdir, writeFile, readFile, mkdtemp, rm, chmod } from 'node:fs/promises';
import { spawn } from 'node:child_process';
import http from 'node:http';
import net from 'node:net';
import { tmpdir } from 'node:os';
import assert from 'node:assert/strict';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

const root = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..');
const python = path.join(root, '.venv/bin/python');
const SHOTS = '/tmp/floydbot-stage3-shots';
const VIEWPORTS = [
  { name: 'phone', width: 393, height: 852, mobile: true },
  { name: 'tablet', width: 820, height: 1180, mobile: false },
  { name: 'desktop', width: 1440, height: 900, mobile: false }
];
const DNS = 'floyd-laptop.tail1234.ts.net';
const PASSCODE = 'ada-passcode';

const freePort = () => new Promise(resolve => { const probe = net.createServer(); probe.listen(0, '127.0.0.1', () => { const port = probe.address().port; probe.close(() => resolve(port)); }); });
let passed = 0;
function check(name, truth) { assert.ok(truth, name); passed++; console.log('PASS ' + name); }

/* A model provider that lists one model, which is all the setup step needs. */
const provider = http.createServer((request, response) => {
  response.setHeader('Content-Type', 'application/json');
  response.end(request.url.startsWith('/v1/models') ? JSON.stringify({ data: [{ id: 'fixture-model' }] }) : '{}');
});
await new Promise(resolve => provider.listen(0, '127.0.0.1', resolve));
const providerUrl = `http://127.0.0.1:${provider.address().port}/v1`;

async function startInstance(label) {
  const dir = await mkdtemp(path.join(tmpdir(), `floydbot-onboarding-${label}-`));
  const wrapper = path.join(dir, 'tailscale');
  await writeFile(wrapper, `#!/bin/sh\nexec ${JSON.stringify(python)} ${JSON.stringify(path.join(root, 'tests/fake_tailscale.py'))} "$@"\n`);
  await chmod(wrapper, 0o755);
  const stateFile = path.join(dir, 'tailscale.json');
  await writeFile(stateFile, JSON.stringify({ backend: 'Running', dns: DNS + '.', certs: true, config: {} }));
  const port = await freePort();
  const server = spawn(python, ['-m', 'floydbot.server', '--port', String(port), '--data-dir', path.join(dir, 'data')], {
    cwd: path.join(root, 'platform'), stdio: ['ignore', 'pipe', 'pipe'],
    env: { ...process.env, PYTHONPATH: path.join(root, 'platform'), FLOYDBOT_TAILSCALE_CLI: wrapper, FAKE_TAILSCALE_STATE: stateFile }
  });
  let logs = '';
  server.stdout.on('data', chunk => { logs += chunk; });
  server.stderr.on('data', chunk => { logs += chunk; });
  let ready = false;
  for (let attempt = 0; attempt < 100 && !ready; attempt++) {
    if (server.exitCode !== null) break;
    try { ready = (await fetch(`http://127.0.0.1:${port}/api/health`)).ok; } catch { /* not listening yet */ }
    if (!ready) await new Promise(resolve => setTimeout(resolve, 100));
  }
  const stop = async () => { server.kill('SIGTERM'); await rm(dir, { recursive: true, force: true }); };
  if (!ready) { await stop(); assert.fail('the platform server should start\n' + logs); }
  const calls = async () => (JSON.parse(await readFile(stateFile, 'utf8')).calls || []);
  return { port, base: `http://127.0.0.1:${port}`, stop, calls, logs: () => logs };
}

/* ------------------------------------------------------------ page helpers */
const heading = page => page.locator('#onb-title');
const next = page => page.locator('.onb-actions .onb-btn.primary');
const error = page => page.locator('.onb .onb-error:visible');
const trigger = (page, vp) => page.locator(vp.width <= 800 ? '#account-chip' : '#account-button');
const api = (page, url, body) => page.evaluate(async ([target, data]) => {
  const response = await fetch(target, { method: data === undefined ? 'GET' : 'POST', headers: { 'Content-Type': 'application/json' }, body: data === undefined ? undefined : JSON.stringify(data) });
  return response.json();
}, [url, body]);
/* The status of a request that names a given Host, the way a phone on the tailnet would. */
const hostStatus = (port, host) => new Promise((resolve, reject) => {
  const request = http.request({ host: '127.0.0.1', port, path: '/api/health', headers: { Host: host } }, response => { response.resume(); resolve(response.statusCode); });
  request.on('error', reject);
  request.end();
});
const botNames = async page =>(await api(page, '/api/state')).bots.map(bot => bot.name);

async function signedInAs(page, user, profile) {
  await expect(page.locator('#account-user')).toHaveText(user);
  await expect(page.locator('#account-profile')).toHaveText(profile + ' profile');
  await expect(page.locator('.onb')).toHaveCount(0);
}
async function openMenu(page, vp) {
  await trigger(page, vp).click();
  const menu = page.getByRole('menu', { name: 'Account' });
  await expect(menu).toBeVisible();
  await menu.evaluate(node => Promise.all(node.getAnimations().map(animation => animation.finished)));   // let it finish sliding in
}
async function chooseFromMenu(page, vp, item) {
  await openMenu(page, vp);
  await page.getByRole('menuitem', { name: item }).click();
  await expect(page.getByRole('menu', { name: 'Account' })).toBeHidden();
}
async function openView(page, vp, view) {
  if (vp.width <= 800) await page.locator('#menu').click();
  await page.locator(`[data-view=${view}]`).click();
}
async function noSideScroll(page, label) {
  const sizes = await page.evaluate(() => ({ page: document.documentElement.scrollWidth, view: innerWidth, wizard: document.querySelector('.onb')?.scrollWidth ?? 0, wizardView: document.querySelector('.onb')?.clientWidth ?? 0 }));
  check(`${label}: nothing scrolls sideways`, sizes.page <= sizes.view && sizes.wizard <= sizes.wizardView);
}
async function inside(page, locator, vp, label) {
  const box = await locator.boundingBox();
  check(`${label} is on screen`, box && box.x >= 0 && box.y >= 0 && box.x + box.width <= vp.width && box.y + box.height <= vp.height);
}

/* The wizard's first screen, then the user, the profile, a model connection and phone access. */
async function createUserThrough(page, { name, passcode, profile, connection }) {
  await expect(heading(page)).toHaveText('Create your user.');
  await page.getByLabel('Your name').fill('');
  await next(page).click();
  await expect(error(page)).toContainText('Enter your name');
  await page.getByLabel('Your name').fill(name);
  if (passcode) {
    await page.getByLabel('Passcode (optional)').fill(passcode);
    await page.getByLabel('Type the passcode again').fill('something else');
    await next(page).click();
    await expect(error(page)).toContainText('do not match');
    await page.getByLabel('Type the passcode again').fill(passcode);
  }
  await next(page).click();
  await expect(heading(page)).toHaveText('Name your first profile.');
  await page.getByLabel('Profile name').fill(profile);
  await next(page).click();
  await expect(heading(page)).toHaveText('Connect a model.');
  if (connection) {
    await page.getByLabel('Connection name').fill(connection);
    await page.getByLabel('API base address').fill(providerUrl);
    // No key: keys go to the operating system's keychain, which a test must not touch, and the fixture needs none.
    await expect(next(page)).toHaveText('Save connection and continue');
  } else {
    await page.getByRole('radio', { name: /Skip for now|Keep what I have/ }).check();   // a connection shared with the new user is kept
    await expect(next(page)).toHaveText('Continue');
  }
  await next(page).click();
  await expect(heading(page)).toHaveText('Open FloydBot on your phone.');
}

async function openApp(page, user, profile) {
  await expect(heading(page)).toHaveText(/set up\.|added\./);
  await next(page).click();
  await signedInAs(page, user, profile);
}

async function run(vp, browser) {
  const tag = `[${vp.name} ${vp.width}x${vp.height}] `;
  const instance = await startInstance(vp.name);
  const context = await browser.newContext({ viewport: { width: vp.width, height: vp.height }, hasTouch: vp.mobile, isMobile: vp.mobile, acceptDownloads: false });
  const page = await context.newPage();
  page.setDefaultTimeout(15000);
  const problems = [], refusals = [];
  page.on('pageerror', e => problems.push('page error: ' + e.message));
  page.on('console', m => {
    if (m.type() !== 'error') return;
    const refused = /status of (\d+)/.exec(m.text());   // the browser logs every refused request; some below are refused on purpose
    if (refused) refusals.push(refused[1]); else problems.push('console: ' + m.text());
  });
  try {
    /* ------------------------------------------------ 1. first run */
    await page.goto(instance.base);
    await expect(heading(page)).toHaveText('Welcome to FloydBot.');
    check(tag + 'a first run opens the setup wizard before the app', await page.locator('.onb[role=dialog]').count() === 1 && await page.locator('#account-user').textContent() === '');
    check(tag + 'focus lands on the step heading', await page.evaluate(() => document.activeElement?.id === 'onb-title'));
    await noSideScroll(page, tag + 'welcome');
    // motion: a step slides in over a fraction of a second, and not at all when the person asks for less motion
    await page.emulateMedia({ reducedMotion: 'reduce' });
    check(tag + 'reduced motion removes the step animation', await page.locator('.onb-panel').evaluate(node => getComputedStyle(node).animationName === 'none'));
    await page.emulateMedia({ reducedMotion: 'no-preference' });
    const motion = await page.locator('.onb-panel').evaluate(node => { const s = getComputedStyle(node); return [s.animationName, parseFloat(s.animationDuration) * 1000]; });
    check(tag + 'a step moves in between 180 and 320 ms', motion[0] !== 'none' && motion[1] >= 180 && motion[1] <= 320);
    await next(page).click();
    await createUserThrough(page, { name: 'Ada', passcode: PASSCODE, profile: 'Home', connection: 'Fixture API' });
    const users = (await api(page, '/api/instance/state')).users;
    check(tag + 'the first user and profile exist, with a passcode', users.length === 1 && users[0].name === 'Ada' && users[0].has_passcode && users[0].profiles[0].name === 'Home');
    const afterConnection = await api(page, '/api/state');
    check(tag + 'the connection was saved and made the default', afterConnection.providers.some(p => p.name === 'Fixture API') && afterConnection.settings.model === 'fixture-model');

    /* ------------------------------------------------ phone access */
    await expect(page.locator('[data-task=install]')).toHaveAttribute('data-state', 'done');
    await expect(page.locator('[data-task=signin]')).toHaveAttribute('data-state', 'done');
    await expect(page.locator('[data-task=enable]')).toHaveAttribute('data-state', 'current');
    check(tag + 'nothing was turned on before the button was pressed', (await instance.calls()).every(call => call[0] !== 'serve' || call[1] === 'status'));
    await page.getByRole('button', { name: 'Check again' }).click();
    await expect(page.getByText(/Checked\. Tailscale is signed in\. Phone access is off\./)).toBeAttached();
    await page.getByRole('button', { name: 'Turn on phone access' }).click();
    const code = page.locator('svg.onb-qr-code');
    await expect(code).toBeVisible();
    const address = `https://${DNS}:${instance.port}/`;
    check(tag + 'the QR code and the address appear', (await code.getAttribute('aria-label')).includes(address) && await page.locator('.onb-address').textContent() === address);
    check(tag + 'the QR code is drawn', await code.locator('path').evaluate(node => node.getAttribute('d').length > 200));
    const serves = (await instance.calls()).filter(call => call[0] === 'serve' && call[1] === '--bg');
    check(tag + 'one serve command ran, private and pointed at this FloydBot', serves.length === 1 && JSON.stringify(serves[0]) === JSON.stringify(['serve', '--bg', `--https=${instance.port}`, `http://127.0.0.1:${instance.port}`]));
    check(tag + 'Funnel was never used', (await instance.calls()).every(call => !call.includes('funnel') && !call.some(arg => String(arg).includes('funnel'))));
    check(tag + 'the server reports the same address', (await api(page, '/api/instance/tailscale')).address === address);
    check(tag + 'the server answers the phone address and refuses others', await hostStatus(instance.port, `${DNS}:${instance.port}`) === 200 && await hostStatus(instance.port, `elsewhere.example:${instance.port}`) === 403);
    await expect(page.locator('[data-task=enable]')).toHaveAttribute('data-state', 'done');
    await expect(next(page)).toHaveText('Continue');
    await noSideScroll(page, tag + 'phone step');
    if (vp.width < 1100) await page.locator('.onb-qr').evaluate(node => node.scrollIntoView({ block: 'center' }));   // one column: frame the whole code. On a desktop it sits beside the steps already
    await page.screenshot({ path: `${SHOTS}/${vp.name}-wizard.png`, animations: 'disabled' });
    await next(page).click();
    await expect(heading(page)).toHaveText('You’re set up.');
    const summary = await page.locator('.onb-summary').textContent();
    check(tag + 'the summary names the user, profile, connection and phone address', ['Ada · Home', 'Fixture API', address].every(part => summary.includes(part)));
    await openApp(page, 'Ada', 'Home');
    check(tag + 'the app opens signed in as the new user', (await page.locator('#account-user').textContent()) === 'Ada');
    await inside(page, trigger(page, vp), vp, tag + 'the account control');
    await noSideScroll(page, tag + 'the app');
    await openMenu(page, vp);
    const menuItems = await page.getByRole('menuitem').allTextContents();
    check(tag + 'the account menu offers every way to switch, add and re-run setup', ['Switch profile', 'Add a profile for an existing user', 'Add a new user', 'Run setup again', 'Sign out'].every(label => menuItems.some(item => item.startsWith(label))));
    await inside(page, page.getByRole('menu', { name: 'Account' }), vp, tag + 'the account menu');
    await page.screenshot({ path: `${SHOTS}/${vp.name}-account-menu.png`, animations: 'disabled' });
    await page.keyboard.press('Escape');
    await expect(page.getByRole('menu', { name: 'Account' })).toBeHidden();
    check(tag + 'closing the menu returns focus to its button', await page.evaluate(id => document.activeElement?.id === id, vp.width <= 800 ? 'account-chip' : 'account-button'));

    /* ------------------------------------------------ 2. a bot lives in one profile */
    await api(page, '/api/bots', { name: 'Home Bot' });
    check(tag + 'a bot made in Ada · Home exists there', (await botNames(page)).includes('Home Bot'));

    /* ------------------------------------------------ 3. add a second user from the account control */
    await chooseFromMenu(page, vp, 'Add a new user');
    await expect(heading(page)).toHaveText('Add a new user.');
    check(tag + 'adding a user is a closable overlay on the running app', await page.locator('.onb-close').count() === 1);
    await next(page).click();
    await page.getByLabel('Your name').fill('ada');
    await next(page).click();
    await expect(error(page)).toContainText('already exists');
    await createUserThrough(page, { name: 'Grace', passcode: '', profile: 'Main', connection: '' });
    await expect(page.locator('.onb-qr svg.onb-qr-code')).toBeVisible();
    check(tag + 'the phone step reuses the mapping that exists and runs nothing', (await instance.calls()).filter(call => call[0] === 'serve' && call[1] === '--bg').length === 1);
    await next(page).click();
    await openApp(page, 'Grace', 'Main');
    check(tag + 'a second user exists and the app is theirs', (await api(page, '/api/instance/state')).users.length === 2);
    check(tag + 'the second user does not see the first user’s bot', !(await botNames(page)).includes('Home Bot'));

    /* ------------------------------------------------ 4. add a profile for an existing user */
    await chooseFromMenu(page, vp, 'Add a profile for an existing user');
    await expect(heading(page)).toHaveText('Which user is this profile for?');
    await page.locator('.onb-choice', { hasText: 'Ada' }).click();
    await expect(page.locator('#onb-who-passcode')).toBeVisible();
    await next(page).click();
    await expect(error(page)).toContainText('passcode');
    await page.locator('#onb-who-passcode').fill('not the passcode');
    await next(page).click();
    await expect(heading(page)).toHaveText('Name the new profile.');
    await page.getByLabel('Profile name').fill('Work');
    await next(page).click();
    await expect(heading(page)).toHaveText('Which user is this profile for?');
    await expect(error(page)).toBeVisible();
    check(tag + 'a wrong passcode is refused and nothing is added', (await api(page, '/api/instance/state')).users.find(u => u.name === 'Ada').profiles.length === 1);
    await page.locator('#onb-who-passcode').fill(PASSCODE);
    await next(page).click();
    await expect(heading(page)).toHaveText('Name the new profile.');
    await next(page).click();
    await expect(heading(page)).toHaveText('The profile is added.');
    await openApp(page, 'Ada', 'Work');
    check(tag + 'Ada now has two profiles', (await api(page, '/api/instance/state')).users.find(u => u.name === 'Ada').profiles.map(p => p.name).sort().join() === 'Home,Work');

    /* ------------------------------------------------ 5. a bot made in one profile is absent in the other */
    check(tag + 'Ada · Work does not see the bot from Ada · Home', !(await botNames(page)).includes('Home Bot'));
    await api(page, '/api/bots', { name: 'Work Bot' });
    check(tag + 'a bot made in Ada · Work exists there', (await botNames(page)).includes('Work Bot'));
    check(tag + 'Ada’s connection is available in both of her profiles', (await api(page, '/api/state')).providers.some(p => p.name === 'Fixture API' && p.mine));

    /* ------------------------------------------------ 6. sharing a connection */
    await openView(page, vp, 'models');
    await expect(page.locator('#share-all')).toBeAttached();
    check(tag + 'the owner sees a Share control and the share-all switch', await page.locator('[data-share-provider]').count() === 1 && await page.locator('label.switch').textContent().then(t => t.includes('Share all my connections, including ones I add later')));
    await expect(page.locator('.share-line')).toHaveText('Private to you.');
    await page.locator('[data-share-provider]').click();
    await page.getByLabel('Grace').check();
    await page.getByRole('button', { name: 'Save sharing' }).click();
    await expect(page.locator('.share-line')).toHaveText('Shared with Grace.');
    const shared = await api(page, '/api/instance/sharing');
    check(tag + 'sharing one connection with chosen users is saved', shared.connections[0].shared_with.length === 1 && shared.share_all === false);
    await page.locator('label.switch').click();
    await expect(page.locator('.share-line')).toHaveText(/everyone here/);
    check(tag + 'share-all is on', (await api(page, '/api/instance/sharing')).share_all === true);
    await noSideScroll(page, tag + 'the models view');
    await openView(page, vp, 'models');   // leave the drawer closed on a phone

    /* ------------------------------------------------ 7. switch profiles */
    await chooseFromMenu(page, vp, 'Switch profile');
    await expect(heading(page)).toHaveText(/Who.s using FloydBot\?/);
    check(tag + 'the picker lists both users and both ways to add', await page.locator('.onb-person').count() === 2 && await page.getByRole('button', { name: 'Add a new user' }).count() === 1 && await page.getByRole('button', { name: 'Add a profile for an existing user' }).count() === 1);
    await page.locator('.onb-person', { hasText: 'Ada' }).click();
    await expect(heading(page)).toHaveText('Which profile, Ada?');
    await page.locator('.onb-person', { hasText: 'Home' }).click();   // already signed in as Ada, so no passcode
    await signedInAs(page, 'Ada', 'Home');
    check(tag + 'back in Ada · Home the first bot is there and the other profile’s is not', await botNames(page).then(names => names.includes('Home Bot') && !names.includes('Work Bot')));

    /* ------------------------------------------------ 7b. a second tab follows the first one's profile */
    const other = await context.newPage();   // not watched for console errors: the refusals provoked below land here
    other.setDefaultTimeout(15000);
    await other.goto(instance.base);
    await signedInAs(other, 'Ada', 'Home');
    const switchTo = async (user, profileName) => {
      await chooseFromMenu(page, vp, 'Switch profile');
      await page.locator('.onb-person', { hasText: user }).click();
      await page.locator('.onb-person', { hasText: profileName }).click();
      await signedInAs(page, user, profileName);
    };
    await switchTo('Ada', 'Work');
    await signedInAs(other, 'Ada', 'Work');
    check(tag + 'a tab left open on another profile reloads onto the new one, and says so', /another tab/i.test(await other.locator('#toast').textContent()));
    await switchTo('Ada', 'Home');
    await signedInAs(other, 'Ada', 'Home');
    await other.evaluate(() => { window.notReloaded = true; });
    await switchTo('Ada', 'Home');   // the profile it is already on: nothing changed for the other tab
    await page.waitForTimeout(700);
    check(tag + 'choosing the profile you are already on does not reload the other tab', await other.evaluate(() => window.notReloaded === true));

    // A change the page was never told about (no broadcast): the server must still refuse what the stale page asks.
    // The watched page steps aside, so that only the second tab can be caught out (its refusal is not one the test counts).
    await page.goto('about:blank');
    const moveSession = profileId => context.request.post(`${instance.base}/api/instance/session`, { headers: { Origin: instance.base }, data: { user_id: 'ada', profile_id: profileId } });
    const theme = async target => (await api(target, '/api/state')).settings.theme;
    await moveSession('work');
    const themeBefore = await theme(other);   // Work's own setting, as the cookie now points there
    const stale = await other.evaluate(() => api('settings', { theme: 'light' }).then(() => 'saved', e => e.message)).catch(() => 'reloaded mid-call');
    check(tag + 'a page that is still on the old profile cannot save into the new one', stale !== 'saved');
    await signedInAs(other, 'Ada', 'Work');   // it reloaded itself onto the current profile
    check(tag + 'the stale page was told, and the new profile’s settings did not change', /another tab/i.test(await other.locator('#toast').textContent()) && await theme(other) === themeBefore);
    await moveSession('home');
    await other.close();
    await page.goto(instance.base);
    await signedInAs(page, 'Ada', 'Home');

    /* ------------------------------------------------ 8. run setup again */
    await chooseFromMenu(page, vp, 'Run setup again');
    await expect(heading(page)).toHaveText('Set up again for Ada.');
    check(tag + 'setup again skips creating a user', await page.locator('.onb-count').textContent() === 'Step 1 of 4');
    await next(page).click();
    await expect(heading(page)).toHaveText('Connect a model.');
    check(tag + 'setup again shows the connection already there', (await page.locator('.onb-known').textContent()).includes('Fixture API'));
    await next(page).click();
    await expect(heading(page)).toHaveText('Open FloydBot on your phone.');
    await expect(page.locator('svg.onb-qr-code')).toBeAttached();
    await page.getByRole('button', { name: 'Check again' }).click();
    await expect(page.locator('[data-task=enable]')).toHaveAttribute('data-state', 'done');
    await next(page).click();
    await expect(heading(page)).toHaveText('Setup is up to date.');
    await page.getByRole('button', { name: 'Back to FloydBot' }).click();
    await signedInAs(page, 'Ada', 'Home');
    check(tag + 'running setup again never changed the Tailscale mapping', (await instance.calls()).filter(call => call[0] === 'serve' && call[1] === '--bg').length === 1);
    await openView(page, vp, 'settings');
    await page.locator('#rerun-setup').click();
    await expect(heading(page)).toHaveText('Set up again for Ada.');
    await page.keyboard.press('Escape');
    await expect(page.locator('.onb')).toHaveCount(0);
    check(tag + 'Settings has Run setup again, and closing it returns focus there', await page.evaluate(() => document.activeElement?.id === 'rerun-setup'));
    await page.locator('#phone-setup').click();
    await expect(heading(page)).toHaveText('Open FloydBot on your phone.');
    await page.getByRole('button', { name: 'Close', exact: true }).click();   // not "Close sidebar", which is still sliding away on a phone
    await expect(page.locator('.onb')).toHaveCount(0);

    /* ------------------------------------------------ 9. sign out, and back in through the picker */
    await chooseFromMenu(page, vp, 'Sign out');
    await expect(heading(page)).toHaveText(/Who.s using FloydBot\?/);
    check(tag + 'signing out shows the picker, and the app behind it is not reachable', await page.locator('.onb-close').count() === 0 && (await page.evaluate(() => fetch('/api/state').then(r => r.status))) === 401);
    await page.locator('.onb-person', { hasText: 'Ada' }).click();
    await expect(heading(page)).toHaveText('Which profile, Ada?');
    await page.locator('.onb-person', { hasText: 'Work' }).click();
    await expect(heading(page)).toHaveText('Enter Ada’s passcode.');
    await page.locator('#onb-signin-passcode').fill('wrong');
    await next(page).click();
    await expect(error(page)).toBeVisible();
    await page.locator('#onb-signin-passcode').fill(PASSCODE);
    await next(page).click();
    await signedInAs(page, 'Ada', 'Work');
    check(tag + 'the picker signed Ada back in on the profile she chose', (await botNames(page)).includes('Work Bot'));

    /* ------------------------------------------------ 9b. adding a user needs someone who is signed in */
    await chooseFromMenu(page, vp, 'Sign out');
    await expect(heading(page)).toHaveText(/Who.s using FloydBot\?/);
    const usersBefore = (await api(page, '/api/instance/state')).users.length;
    const signedOutAdd = await page.evaluate(() => fetch('/api/instance/users', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ name: 'Mallory', passcode: 'mine' }) }).then(r => r.status));
    check(tag + 'with nobody signed in, the server refuses to add a user', signedOutAdd === 401 && (await api(page, '/api/instance/state')).users.length === usersBefore);
    await page.getByRole('button', { name: 'Add a new user' }).click();
    await expect(heading(page)).toHaveText('Sign in to add a user.');
    check(tag + '“Add a new user” on the signed-out picker asks someone to sign in first and shows no form yet', await page.getByLabel('Your name').count() === 0 && await page.getByRole('button', { name: /^Add a/ }).count() === 0 && await page.locator('.onb-person').count() === usersBefore);
    await page.locator('.onb-person', { hasText: 'Ada' }).click();
    await expect(heading(page)).toHaveText('Which profile, Ada?');
    await page.locator('.onb-person', { hasText: 'Home' }).click();
    await expect(heading(page)).toHaveText('Enter Ada’s passcode.');
    await page.locator('#onb-signin-passcode').fill('wrong');
    await next(page).click();
    await expect(error(page)).toBeVisible();
    check(tag + 'a wrong passcode does not open the add-user form', await heading(page).textContent() === 'Enter Ada’s passcode.' && (await api(page, '/api/instance/state')).session === null);
    await page.locator('#onb-signin-passcode').fill(PASSCODE);
    await next(page).click();
    await expect(heading(page)).toHaveText('Add a new user.');
    check(tag + 'after signing in the add-user form follows, as Ada, and can be closed', (await api(page, '/api/instance/state')).session?.user_id === 'ada' && await page.locator('.onb-close').count() === 1);
    await noSideScroll(page, tag + 'the sign-in-first screen and the add-user form');
    await next(page).click();
    await createUserThrough(page, { name: 'Linus', passcode: '', profile: 'Main', connection: '' });
    await next(page).click();
    await openApp(page, 'Linus', 'Main');
    check(tag + 'the new user exists and the app is theirs', (await api(page, '/api/instance/state')).users.length === usersBefore + 1 && !(await botNames(page)).includes('Work Bot'));

    /* ------------------------------------------------ 10. what Grace sees of a shared connection */
    await chooseFromMenu(page, vp, 'Sign out');
    await page.locator('.onb-person', { hasText: 'Grace' }).click();   // no passcode, one profile: straight in
    await signedInAs(page, 'Grace', 'Main');
    await openView(page, vp, 'models');
    const card = page.locator('.card', { hasText: 'Fixture API' }).last();
    await expect(card.locator('.share-badge')).toHaveText('Shared by Ada');
    check(tag + 'a shared connection is labelled with its owner and has no edit or delete', await card.getByRole('button', { name: /Edit|Delete/ }).count() === 0 && await page.locator('[data-share-provider]').count() === 0);
    await openView(page, vp, 'models');

    /* Only an owner refreshes a connection's model list, so a shared one that looks old must not make Models ask again and again. */
    let syncs = 0;
    const countSync = request => { if (request.url().endsWith('/api/provider-sync')) syncs++; };
    page.on('request', countSync);
    await page.route('**/api/state', async route => {
      const response = await route.fetch(), body = await response.json();
      body.providers = body.providers.map(p => p.mine === false ? { ...p, catalog_checked: 0 } : p);
      await route.fulfill({ response, json: body });
    });
    await page.evaluate(() => refresh());
    check(tag + 'the test made the shared connection look stale', await page.evaluate(() => state.providers.some(p => p.mine === false && !p.catalog_checked)));
    await openView(page, vp, 'models');
    await page.waitForTimeout(2000);
    check(tag + 'Models does not keep refreshing a shared connection it cannot refresh', syncs === 0);
    page.off('request', countSync);
    await page.unroute('**/api/state');
    await openView(page, vp, 'models');   // leave the drawer closed on a phone

    await chooseFromMenu(page, vp, 'Run setup again');
    await next(page).click();
    await expect(heading(page)).toHaveText('Connect a model.');
    await page.getByRole('radio', { name: /Use one shared with me/ }).check();
    await page.getByRole('button', { name: 'Use Fixture API' }).click();
    await expect(page.locator('.onb-notice')).toContainText('Fixture API is now your default model.');
    check(tag + 'a shared connection can be chosen as the model in setup', (await api(page, '/api/state')).settings.provider_id !== '');
    await page.getByRole('button', { name: 'Close', exact: true }).click();

    check(tag + 'no page errors or console errors', problems.length === 0 && (console.log(problems.join('\n')) || true));
    // exactly the requests this test refuses on purpose: a wrong passcode to add a profile, a request with no session, a wrong passcode to sign in,
    // adding a user with no session, and a wrong passcode when signing in to add a user
    check(tag + 'the only refused requests were the ones the test provoked', JSON.stringify(refusals) === JSON.stringify(['403', '401', '403', '401', '403']));
  } catch (failure) {
    await page.screenshot({ path: `${SHOTS}/${vp.name}-failure.png`, animations: 'disabled' }).catch(() => {});
    console.log(tag + 'FAILED on ' + page.url() + '\n' + problems.join('\n') + '\n--- server log ---\n' + instance.logs().slice(-2000));
    throw failure;
  } finally {
    await context.close();
    await instance.stop();
  }
}

await mkdir(SHOTS, { recursive: true });
const browser = await chromium.launch({ headless: true });
try {
  for (const vp of VIEWPORTS) await run(vp, browser);
  console.log(`\n${passed} checks passed at ${VIEWPORTS.length} screen sizes. Screenshots: ${SHOTS}`);
} finally {
  await browser.close();
  provider.close();
}
