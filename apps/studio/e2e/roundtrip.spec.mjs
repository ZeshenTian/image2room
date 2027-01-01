/** Real user controls and real downloads, with a separate Three.js reader. */
import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import { DIST_DIR, launchBrowser, startStaticServer, startStudio } from './servers.mjs';
import { checkDownloads } from './readback.mjs';

const workspace = path.resolve(process.argv[2] || 'artifacts/studio-rooms');
const output = path.resolve(process.argv[3] || 'artifacts/e2e/roundtrip');
const plan = [
  ['first-room', 'reading_chair', -0.75],
  ['modern-living', 'armchair_shell', -0.04],
  ['cozy-bedroom', 'side_table', -0.62],
  ['hotel-suite', 'coffee_table', 4.1],
];
const report = { pass: false, rooms: {} };
const receipt = path.join(output, 'roundtrip.json');
fs.mkdirSync(output, { recursive: true });
const save = () => fs.writeFileSync(receipt, JSON.stringify(report, null, 2) + '\n');
const shot = (page, id, step) => page.screenshot({ path: path.join(output, id + '-' + step + '.png') });

async function download(page, button, expectedName) {
  const [file] = await Promise.all([page.waitForEvent('download', { timeout: 60000 }), page.click(button)]);
  assert.equal(file.suggestedFilename(), expectedName);
  const dest = path.join(output, expectedName);
  await file.saveAs(dest);
  assert(fs.statSync(dest).size > 0);
  return dest;
}

async function checkRoom(browser, origin, [id, targetId, newX]) {
  const local = id === 'first-room';
  const source = local ? 'local' : 'demo';
  const base = (local ? '/local-rooms/' : '/demos/') + id;
  const dir = local ? path.join(workspace, id) : path.join(DIST_DIR, 'demos', id);
  const specPath = path.join(dir, 'scene_spec.json');
  const original = fs.readFileSync(specPath, 'utf8');
  const expected = JSON.parse(original);
  const target = expected.furniture.find(f => f.id === targetId);
  const [x, y, z] = target.position_world_m;
  const entry = report.rooms[id] = { source, targetId, before: [x, y, z], yaw: target.yaw_deg,
    requests: [], errors: [], pass: false };
  const page = await browser.newPage({ viewport: { width: 1280, height: 800 }, acceptDownloads: true });
  page.setDefaultTimeout(45000);
  let listed;
  const pose = async () => {
    const { position, hasCollision } = await page.evaluate(item => ({
      position: window.__STUDIO_DEBUG__.getSpec().furniture.find(f => f.id === item).position_world_m,
      hasCollision: window.__STUDIO_DEBUG__.getState().hasCollision,
    }), targetId);
    assert.equal(hasCollision, false, id + ': overlap detected at ' + position);
    assert.equal(await page.locator('#collision-pill').isVisible(), false);
    return position;
  };
  const stats = () => page.evaluate(() => window.__STUDIO_DEBUG__.getStats());
  try {
    await page.route('**/*', route => {
      const req = route.request();
      const url = new URL(req.url());
      if (url.origin !== origin || req.method() !== 'GET') {
        entry.errors.push('Blocked non-local or mutating request');
        return route.abort();
      }
      entry.requests.push(url.pathname);
      return route.continue();
    });
    page.on('pageerror', error => entry.errors.push(error.message));
    page.on('console', msg => {
      if (msg.type() !== 'error') return;
      if (!local && msg.location().url.split('?')[0] === origin + '/api/health' && msg.text().includes('404')) return;
      entry.errors.push(msg.text());
    });
    page.on('response', r => {
      const pathname = new URL(r.url()).pathname;
      if (pathname === '/api/rooms') listed = r;
      if (!r.ok() && !(!local && pathname === '/api/health' && r.status() === 404)) {
        entry.errors.push(pathname + ' HTTP ' + r.status());
      }
    });
    await page.goto(origin, { waitUntil: 'domcontentloaded' });
    await page.waitForFunction(() => window.__STUDIO_DEBUG__?.getSpec() && !window.__STUDIO_DEBUG__.getState().loading);
    if (local) {
      assert(listed, 'The Local Studio room list was not requested');
      const room = (await listed.json()).rooms.find(r => r.id === id);
      assert.equal(room?.source, 'local');
      assert.equal(room.baseUrl, base);
      entry.localManifest = room;
    }
    await page.click('#btn-rooms');
    const roomButton = page.locator('[data-room-id="' + id + '"]');
    if (local) assert.match(await roomButton.innerText(), /Local/);
    // Re-selecting the boot room can reuse already decoded image elements.
    const start = await roomButton.evaluate(b => b.classList.contains('is-active')) ? 0 : entry.requests.length;
    await roomButton.click();
    await page.waitForFunction(slug => {
      const s = window.__STUDIO_DEBUG__.getState();
      return !s.loading && s.activeRoomId === slug;
    }, id);
    const state = await page.evaluate(() => window.__STUDIO_DEBUG__.getState());
    assert.equal(state.backendMode, local ? 'local-studio' : 'static');
    const selectedRequests = entry.requests.slice(start);
    for (const file of ['room.glb', 'camera.json', 'scene_spec.json', 'lightmap_day.webp', 'lightmap_evening.webp']) {
      assert(selectedRequests.includes(base + '/' + file), 'Missing load of ' + base + '/' + file);
    }
    if (local) assert(!entry.requests.some(p => p.startsWith('/demos/')), 'Static fallback');
    assert.deepEqual(await pose(), [x, y, z]);
    await page.waitForFunction(() => window.__STUDIO_DEBUG__.getStats().triangles > 0);
    await shot(page, id, 'day');
    const before = await stats();
    assert(!before.isSoftware && before.calls > 0 && before.calls <= 150);
    entry.renderer = before.renderer;
    entry.calls = before.calls;
    await page.keyboard.down('w');
    await page.waitForTimeout(320);
    await page.keyboard.up('w');
    const after = await stats();
    entry.walkM = Math.hypot(after.cameraPos[0] - before.cameraPos[0], after.cameraPos[2] - before.cameraPos[2]);
    assert(entry.walkM > 0.2, 'No forward movement');
    await shot(page, id, 'walk');
    await page.click('#btn-lighting');
    await page.waitForFunction(() => window.__STUDIO_DEBUG__.getState().eveningMix === 1);
    await shot(page, id, 'evening');
    await page.click('#btn-lighting');
    // Tilt down in walk mode so the floor contact and the entire edit are visible.
    await page.mouse.move(540, 340);
    await page.mouse.down();
    await page.mouse.move(540, 460, { steps: 8 });
    await page.mouse.up();
    await page.click('#btn-mode-edit');
    await page.selectOption('#selected-item', targetId);
    await shot(page, id, 'before');
    await page.fill('#position-x', String(newX));
    await page.press('#position-x', 'Enter');
    entry.moved = await pose();
    assert.deepEqual(entry.moved, [newX, y, z]);
    await shot(page, id, 'moved');
    await page.click('#btn-undo');
    entry.undone = await pose();
    assert.deepEqual(entry.undone, [x, y, z]);
    await shot(page, id, 'undo');
    await page.click('#btn-redo');
    entry.redone = await pose();
    assert.deepEqual(entry.redone, entry.moved);
    await shot(page, id, 'redo');
    const jsonPath = await download(page, '#btn-export-spec', id + '_scene_spec.json');
    const glbPath = await download(page, '#btn-export-glb', id + '_edited.glb');
    target.position_world_m = [newX, y, z];
    entry.readback = await checkDownloads(browser, jsonPath, glbPath, path.join(dir, 'room.glb'),
      JSON.parse(JSON.stringify(expected)), targetId, newX - x);
    assert.equal(fs.readFileSync(specPath, 'utf8'), original);
    assert.deepEqual(entry.errors, []);
    entry.pass = true;
    console.log(id, 'export and readback passed', entry.readback.poses.length, 'objects');
  } catch (error) {
    await shot(page, id, 'failure').catch(() => {});
    throw error;
  } finally {
    await page.close();
    save();
  }
}

assert(fs.existsSync(path.join(workspace, 'first-room/room.glb')), 'Build first-room per README first');
assert(fs.existsSync(path.join(DIST_DIR, 'index.html')), 'Run npm run studio:build first');
const browser = await launchBrowser();
let studio, preview;
try {
  studio = await startStudio(workspace);
  preview = await startStaticServer(DIST_DIR);
  for (const row of plan) {
    const origin = row[0] === 'first-room' ? studio.url : 'http://127.0.0.1:' + preview.port;
    await checkRoom(browser, origin, row);
  }
  report.pass = true;
} finally {
  save();
  studio?.close();
  preview?.server.close();
  await browser.close();
}
