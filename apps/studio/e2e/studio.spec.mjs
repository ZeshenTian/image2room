#!/usr/bin/env node
/**
 * Real Headless Metal GPU Playwright E2E for image2room Web Studio.
 * Tests BOTH Static Demo Mode (GitHub Pages zero-backend) AND Local Studio Mode (FastAPI).
 * Verifies 3 demo rooms, FPS >= 55, isSoftware === false, Day/Evening, Before/After,
 * Edit + Recolor + Undo/Redo, AI Edit + Undo, and Regression Blacklist #1
 * (closing every collapsible drawer immediately returns WASD movement without clicking canvas).
 */
import http from 'node:http';
import fs from 'node:fs';
import path from 'node:path';
import { spawn } from 'node:child_process';
import { fileURLToPath } from 'node:url';

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const REPO_ROOT = path.resolve(__dirname, '../../..');
const DIST_DIR = path.join(REPO_ROOT, 'apps/studio/dist');
const OUT_DIR = path.join(REPO_ROOT, 'artifacts/e2e');
const PLAYWRIGHT_ENTRY = path.join(REPO_ROOT, 'engine/node_tools/node_modules/playwright/index.mjs');

const { chromium } = await import(PLAYWRIGHT_ENTRY);

const MIME = {
  '.html': 'text/html; charset=utf-8',
  '.js': 'application/javascript; charset=utf-8',
  '.css': 'text/css; charset=utf-8',
  '.json': 'application/json; charset=utf-8',
  '.glb': 'model/gltf-binary',
  '.webp': 'image/webp',
  '.jpg': 'image/jpeg',
  '.jpeg': 'image/jpeg',
  '.png': 'image/png',
  '.svg': 'image/svg+xml',
  '.txt': 'text/plain; charset=utf-8',
};

function startStaticServer(rootDir) {
  return new Promise((resolve) => {
    const server = http.createServer((req, res) => {
      const urlPath = decodeURIComponent((req.url || '/').split('?')[0]);
      // Simulate GitHub Pages: /api/* returns 404 HTML/empty
      if (urlPath.startsWith('/api/')) {
        res.writeHead(404, { 'Content-Type': 'text/plain' });
        res.end('Not Found');
        return;
      }
      let rel = urlPath === '/' ? 'index.html' : urlPath.replace(/^\/+/, '');
      let filePath = path.join(rootDir, rel);
      if (!filePath.startsWith(rootDir) || !fs.existsSync(filePath) || fs.statSync(filePath).isDirectory()) {
        filePath = path.join(rootDir, 'index.html');
      }
      const ext = path.extname(filePath).toLowerCase();
      res.writeHead(200, { 'Content-Type': MIME[ext] || 'application/octet-stream' });
      fs.createReadStream(filePath).pipe(res);
    });
    server.listen(0, '127.0.0.1', () => {
      const addr = server.address();
      resolve({ server, port: addr.port });
    });
  });
}

function assert(cond, msg) {
  if (!cond) throw new Error(`E2E ASSERTION FAILED: ${msg}`);
}

async function waitLoaded(page) {
  await page.waitForFunction(() => {
    const dbg = window.__STUDIO_DEBUG__;
    return dbg && dbg.getState && !dbg.getState().loading && dbg.getSpec() !== null;
  }, { timeout: 25000 });
  await page.waitForTimeout(450);
}

async function measureFps(page, ms = 1100) {
  await page.waitForTimeout(ms);
  return page.evaluate(() => window.__STUDIO_DEBUG__.getStats());
}

async function verifyWASDAfterClose(page, openBtnSelector, panelKey) {
  await page.click(openBtnSelector);
  await page.waitForTimeout(120);
  await page.click(`[data-close-panel="${panelKey}"]`);
  await page.waitForTimeout(100);
  // CRITICAL: Do NOT click the canvas! Immediately press W and check displacement.
  const before = await page.evaluate(() => window.__STUDIO_DEBUG__.getStats().cameraPos);
  await page.keyboard.down('KeyW');
  await page.waitForTimeout(420);
  await page.keyboard.up('KeyW');
  await page.waitForTimeout(80);
  const after = await page.evaluate(() => window.__STUDIO_DEBUG__.getStats().cameraPos);
  const dist = Math.hypot(after[0] - before[0], after[2] - before[2]);
  assert(dist >= 0.2, `WASD after closing '${panelKey}' drawer moved only ${dist.toFixed(3)}m (expected >= 0.20m)`);
  // Step back slightly so camera stays near room center for subsequent drawers
  await page.keyboard.down('KeyS');
  await page.waitForTimeout(380);
  await page.keyboard.up('KeyS');
  await page.waitForTimeout(60);
  return Number(dist.toFixed(3));
}

fs.mkdirSync(OUT_DIR, { recursive: true });
assert(fs.existsSync(path.join(DIST_DIR, 'index.html')), `Missing built dist at ${DIST_DIR}`);

const { server: staticServer, port: staticPort } = await startStaticServer(DIST_DIR);
const report = { staticMode: {}, localStudioMode: {}, drawersWasdM: {}, pass: false };

const browser = await chromium.launch({
  headless: true,
  args: [
    '--use-gl=angle',
    '--use-angle=metal',
    '--enable-webgl',
    '--ignore-gpu-blocklist',
    '--enable-unsafe-swiftshader=false',
  ],
});

try {
  // === 1. STATIC DEMO MODE E2E (GitHub Pages simulation) ===
  const ctx = await browser.newContext({ viewport: { width: 1280, height: 800 } });
  const page = await ctx.newPage();
  const consoleErrors = [];
  const pageErrors = [];
  page.on('console', (msg) => {
    if (msg.type() === 'error') {
      const text = msg.text();
      // Ignore expected 404 network log from silent /api/health probe if Chromium logs it,
      // wait: in GitHub Pages static mode we prefer 0 JS errors; record any error carefully.
      if (!/status of 404/i.test(text)) consoleErrors.push(text);
    }
  });
  page.on('pageerror', (err) => pageErrors.push(String(err)));

  await page.goto(`http://127.0.0.1:${staticPort}/`, { waitUntil: 'domcontentloaded' });
  await waitLoaded(page);

  const bootState = await page.evaluate(() => window.__STUDIO_DEBUG__.getState());
  assert(bootState.backendMode === 'static', `Expected static mode, got ${bootState.backendMode}`);
  assert(bootState.rooms.length >= 3, `Expected >= 3 demo rooms, got ${bootState.rooms.length}`);

  // Verify canvas fills >= 90% of viewport
  const canvasRatio = await page.evaluate(() => {
    const c = document.getElementById('studio-canvas').getBoundingClientRect();
    return (c.width * c.height) / (window.innerWidth * window.innerHeight);
  });
  assert(canvasRatio >= 0.9, `Canvas ratio ${canvasRatio.toFixed(3)} < 0.90`);

  // Check Room 1: modern-living
  const statsLiving = await measureFps(page);
  assert(!statsLiving.isSoftware, `Expected real Metal GPU, got ${statsLiving.renderer}`);
  assert(statsLiving.avgFps >= 55, `modern-living FPS ${statsLiving.avgFps} < 55`);
  assert(statsLiving.calls <= 150, `modern-living draw calls ${statsLiving.calls} > 150`);
  await page.screenshot({ path: path.join(OUT_DIR, 'static-modern-living.png') });

  // Regression Blacklist #1: close EVERY drawer and immediately walk with W
  report.drawersWasdM.rooms = await verifyWASDAfterClose(page, '#btn-rooms', 'rooms');
  report.drawersWasdM.edit = await verifyWASDAfterClose(page, '#btn-mode-edit', 'edit');
  report.drawersWasdM.nl = await verifyWASDAfterClose(page, '#btn-nl', 'nl');
  report.drawersWasdM.studio = await verifyWASDAfterClose(page, '#btn-studio', 'studio');

  // Test Day -> Evening lighting toggle
  await page.click('#btn-lighting');
  await page.waitForTimeout(250);
  const eveState = await page.evaluate(() => window.__STUDIO_DEBUG__.getState());
  assert(eveState.eveningMix === 1, 'Expected eveningMix === 1 after lighting toggle');
  await page.screenshot({ path: path.join(OUT_DIR, 'static-evening.png') });
  await page.click('#btn-lighting');
  await page.waitForTimeout(150);

  // Test Before / After split overlay
  await page.click('#btn-before');
  await page.waitForTimeout(200);
  await page.screenshot({ path: path.join(OUT_DIR, 'static-before-after.png') });
  await page.click('#btn-before');
  await page.waitForTimeout(100);

  // Test Edit Mode: select item -> move -> recolor -> Undo -> verify exact restoration
  await page.click('#btn-mode-edit');
  await page.waitForTimeout(200);
  const editCheck = await page.evaluate(() => {
    const dbg = window.__STUDIO_DEBUG__;
    const spec = dbg.getSpec();
    const target = spec.furniture.find((f) => (f.support_type || 'floor') === 'floor');
    const origPos = [...target.position_world_m];
    const origCol = target.primary_color_hex || '#FFFFFF';
    dbg.selectFurniture(target.id);
    dbg.applyOps([
      { op: 'move', id: target.id, value: [origPos[0] + 0.35, origPos[1], origPos[2]] },
      { op: 'recolor', id: target.id, value: '#B85D3B' },
    ]);
    const movedPos = [...dbg.getSpec().furniture.find((f) => f.id === target.id).position_world_m];
    const movedCol = dbg.getSpec().furniture.find((f) => f.id === target.id).primary_color_hex;
    dbg.undo();
    const undonePos = [...dbg.getSpec().furniture.find((f) => f.id === target.id).position_world_m];
    const undoneCol = dbg.getSpec().furniture.find((f) => f.id === target.id).primary_color_hex;
    return { id: target.id, origPos, movedPos, undonePos, origCol, movedCol, undoneCol };
  });
  assert(Math.abs(editCheck.movedPos[0] - (editCheck.origPos[0] + 0.35)) < 0.01, 'Move op did not apply');
  assert(editCheck.movedCol === '#B85D3B', 'Recolor op did not apply');
  assert(Math.abs(editCheck.undonePos[0] - editCheck.origPos[0]) < 0.001, 'Undo did not restore exact X coordinate');
  assert(editCheck.undoneCol === editCheck.origCol, 'Undo did not restore original color');
  await page.screenshot({ path: path.join(OUT_DIR, 'static-edit-mode.png') });
  await page.click('[data-close-panel="edit"]');
  await page.waitForTimeout(120);

  // Test AI Edit preset + Undo
  await page.click('#btn-nl');
  await page.waitForTimeout(150);
  const origWall = await page.evaluate(() => window.__STUDIO_DEBUG__.getSpec().surfaces.wall_0?.color_hex || '#F5F3EE');
  await page.fill('#nl-input', 'Make walls sage green');
  await page.click('#btn-nl-apply');
  await page.waitForTimeout(200);
  const sageWall = await page.evaluate(() => window.__STUDIO_DEBUG__.getSpec().surfaces.wall_0?.color_hex);
  assert(sageWall === '#C9D4C0', `Expected sage wall #C9D4C0, got ${sageWall}`);
  await page.evaluate(() => window.__STUDIO_DEBUG__.undo());
  const restoredWall = await page.evaluate(() => window.__STUDIO_DEBUG__.getSpec().surfaces.wall_0?.color_hex);
  assert(restoredWall === origWall, `NL Undo failed: expected ${origWall}, got ${restoredWall}`);
  await page.click('[data-close-panel="nl"]');
  await page.waitForTimeout(120);

  // Switch to Room 2 (cozy-bedroom) and Room 3 (hotel-suite)
  const roomStats = { 'modern-living': statsLiving };
  for (const slug of ['cozy-bedroom', 'hotel-suite']) {
    await page.click('#btn-rooms');
    await page.waitForTimeout(150);
    await page.click(`[data-room-id="${slug}"]`);
    await waitLoaded(page);
    const st = await measureFps(page);
    assert(!st.isSoftware, `${slug}: software WebGL detected`);
    assert(st.avgFps >= 55, `${slug}: FPS ${st.avgFps} < 55`);
    assert(st.calls <= 150, `${slug}: draw calls ${st.calls} > 150`);
    roomStats[slug] = st;
    await page.screenshot({ path: path.join(OUT_DIR, `static-${slug}.png`) });
  }

  assert(consoleErrors.length === 0, `Static mode console errors: ${consoleErrors.join('; ')}`);
  assert(pageErrors.length === 0, `Static mode page errors: ${pageErrors.join('; ')}`);
  report.staticMode = {
    ok: true,
    canvasRatio: Number(canvasRatio.toFixed(3)),
    rooms: roomStats,
    consoleErrors,
    pageErrors,
  };
  await ctx.close();

  // === 2. LOCAL STUDIO MODE E2E (FastAPI + Dist) ===
  const localPort = 8793;
  const serverProc = spawn(
    path.join(REPO_ROOT, '.venv/bin/python'),
    ['-m', 'engine.pipeline.cli', 'studio', '--host', '127.0.0.1', '--port', String(localPort)],
    { cwd: REPO_ROOT, stdio: 'pipe' }
  );
  try {
    // Wait for FastAPI /api/health
    let healthy = false;
    for (let i = 0; i < 40; i++) {
      try {
        const r = await fetch(`http://127.0.0.1:${localPort}/api/health`);
        if (r.ok) {
          healthy = true;
          break;
        }
      } catch {
        // retry
      }
      await new Promise((r) => setTimeout(r, 250));
    }
    assert(healthy, 'Local Studio FastAPI server failed to start');

    const ctx2 = await browser.newContext({ viewport: { width: 1280, height: 800 } });
    const page2 = await ctx2.newPage();
    const localErrors = [];
    page2.on('console', (m) => { if (m.type() === 'error') localErrors.push(m.text()); });
    page2.on('pageerror', (e) => localErrors.push(String(e)));

    await page2.goto(`http://127.0.0.1:${localPort}/`, { waitUntil: 'domcontentloaded' });
    await waitLoaded(page2);
    const localState = await page2.evaluate(() => window.__STUDIO_DEBUG__.getState());
    assert(localState.backendMode === 'local-studio', `Expected local-studio mode, got ${localState.backendMode}`);
    await page2.click('#btn-studio');
    await page2.waitForTimeout(200);
    const localVisible = await page2.isVisible('#studio-local-body');
    assert(localVisible, 'Expected #studio-local-body to be visible in local-studio mode');
    await page2.screenshot({ path: path.join(OUT_DIR, 'local-studio-mode.png') });
    assert(localErrors.length === 0, `Local studio console/page errors: ${localErrors.join('; ')}`);
    report.localStudioMode = { ok: true, backendMode: localState.backendMode, roomsCount: localState.rooms.length };
    await ctx2.close();
  } finally {
    serverProc.kill('SIGTERM');
  }

  report.pass = true;
  fs.writeFileSync(path.join(OUT_DIR, 'e2e_report.json'), JSON.stringify(report, null, 2));
  console.log('STUDIO_E2E_PASS=' + JSON.stringify(report, null, 2));
} finally {
  await browser.close();
  staticServer.close();
}
