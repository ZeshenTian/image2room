#!/usr/bin/env node
/**
 * Step 7 Gate 5: Standalone Headless Metal Three.js + three-mesh-bvh Walkthrough QA.
 * Verifies desktop (1440x900) and mobile-simulated (390x844 dpr=2) viewports on real Apple M4 Metal
 * (rejects SwiftShader), measures FPS/draw calls/WebGL errors, runs WASD collision walk test,
 * and saves screenshots + JSON report.
 *
 * NOTE: Desktop Apple M4 Metal simulation ONLY — real-device iPhone Safari / Android WeChat WebView UNTESTED.
 *
 * Usage:
 *   INTERIOR_NODE_TOOLS=<dir> node three_metal_qa.mjs --glb <scene.glb> [--lightmap <lm.webp|lm.ktx2>] \
 *     [--cam-meta <export_meta.json>] [--out-dir <renders_dir>] [--out-json <qa.json>] [--tools-dir <dir>]
 */
import fs from 'node:fs';
import http from 'node:http';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const args = process.argv.slice(2);
let toolsDir = process.env.INTERIOR_NODE_TOOLS || '';
let glbPath = '';
let lmPath = '';
let camMetaPath = '';
let outDir = './qa_renders';
let outJson = './metal_qa_report.json';
let lmIntensity = 4.0;
let fov = 55;
let camPos = null;
let camFwd = null;

for (let i = 0; i < args.length; i++) {
  if (args[i] === '--tools-dir' && args[i + 1]) toolsDir = args[++i];
  else if (args[i] === '--glb' && args[i + 1]) glbPath = args[++i];
  else if (args[i] === '--lightmap' && args[i + 1]) lmPath = args[++i];
  else if (args[i] === '--cam-meta' && args[i + 1]) camMetaPath = args[++i];
  else if (args[i] === '--out-dir' && args[i + 1]) outDir = args[++i];
  else if (args[i] === '--out-json' && args[i + 1]) outJson = args[++i];
  else if (args[i] === '--lm-intensity' && args[i + 1]) lmIntensity = Number(args[++i]);
  else if (args[i] === '--fov' && args[i + 1]) fov = Number(args[++i]);
  else if (args[i] === '--cam-pos' && args[i + 1]) camPos = args[++i].split(',').map(Number);
  else if (args[i] === '--cam-fwd' && args[i + 1]) camFwd = args[++i].split(',').map(Number);
}

if (!glbPath) {
  console.error('Usage: node three_metal_qa.mjs --glb <scene.glb> [--lightmap <lm>] [--cam-meta <meta.json>] [--out-dir <dir>] [--out-json <json>] [--tools-dir <dir>]');
  process.exit(1);
}
if (!toolsDir) {
  throw new Error('Set INTERIOR_NODE_TOOLS or pass --tools-dir pointing to node_modules parent.');
}

if (camMetaPath && fs.existsSync(camMetaPath)) {
  const meta = JSON.parse(fs.readFileSync(camMetaPath, 'utf8'));
  const cm = meta.camera_main || meta;
  if (cm.pos && !camPos) camPos = cm.pos;
  if (cm.fwd && !camFwd) camFwd = cm.fwd;
  if (cm.fov_v_deg) fov = cm.fov_v_deg;
}

const nm = (pkg) => path.join(path.resolve(toolsDir), 'node_modules', pkg);
const { chromium } = await import(nm('playwright/index.mjs'));

const resolvedGlb = path.resolve(glbPath);
const resolvedLm = lmPath ? path.resolve(lmPath) : null;
const resolvedOutDir = path.resolve(outDir);
fs.mkdirSync(resolvedOutDir, { recursive: true });

const MIME = {
  '.html': 'text/html; charset=utf-8',
  '.js': 'application/javascript; charset=utf-8',
  '.mjs': 'application/javascript; charset=utf-8',
  '.wasm': 'application/wasm',
  '.glb': 'model/gltf-binary',
  '.webp': 'image/webp',
  '.ktx2': 'image/ktx2',
  '.png': 'image/png',
  '.json': 'application/json; charset=utf-8',
};

function startStaticServer() {
  const server = http.createServer((req, res) => {
    const cleanUrl = (req.url || '/').split('?')[0];
    if (cleanUrl === '/favicon.ico') {
      res.writeHead(204);
      res.end();
      return;
    }
    let filePath = null;
    if (cleanUrl === '/viewer.html') {
      filePath = path.join(__dirname, 'viewer.html');
    } else if (cleanUrl === '/scene.glb') {
      filePath = resolvedGlb;
    } else if (cleanUrl === '/lightmap' && resolvedLm) {
      filePath = resolvedLm;
    } else if (cleanUrl.startsWith('/vendor/three/')) {
      filePath = path.join(toolsDir, 'node_modules/three', cleanUrl.slice('/vendor/three/'.length));
    } else if (cleanUrl.startsWith('/vendor/three-mesh-bvh/')) {
      filePath = path.join(toolsDir, 'node_modules/three-mesh-bvh', cleanUrl.slice('/vendor/three-mesh-bvh/'.length));
    } else {
      res.writeHead(404);
      res.end('Not Found');
      return;
    }

    const resolved = path.resolve(filePath);
    const vendorRoot = path.resolve(toolsDir, 'node_modules') + path.sep;
    if (cleanUrl.startsWith('/vendor/') && !resolved.startsWith(vendorRoot)) {
      res.writeHead(403).end();
      return;
    }
    if (!fs.existsSync(resolved) || fs.statSync(resolved).isDirectory()) {
      res.writeHead(404);
      res.end('Not Found');
      return;
    }
    let ext = path.extname(resolved).toLowerCase();
    if (cleanUrl === '/lightmap' && resolvedLm) {
      ext = path.extname(resolvedLm).toLowerCase();
    }
    res.writeHead(200, { 'Content-Type': MIME[ext] || 'application/octet-stream' });
    fs.createReadStream(resolved).pipe(res);
  });

  return new Promise((resolve) => {
    server.listen(0, '127.0.0.1', () => {
      const addr = server.address();
      resolve({ server, baseUrl: `http://127.0.0.1:${addr.port}` });
    });
  });
}

async function runViewportQA(browser, baseUrl, vp) {
  const context = await browser.newContext({
    viewport: { width: vp.width, height: vp.height },
    deviceScaleFactor: vp.dpr,
    isMobile: vp.isMobile,
    hasTouch: vp.hasTouch,
  });
  const page = await context.newPage();

  const consoleErrors = [];
  const pageErrors = [];
  page.on('console', (msg) => {
    if (msg.type() === 'error') consoleErrors.push(msg.text());
  });
  page.on('pageerror', (err) => pageErrors.push(err.message || String(err)));

  const vpFov = vp.isMobile ? Math.max(fov, 55) : fov;
  const q = new URLSearchParams({
    glb: '/scene.glb',
    lmIntensity: String(lmIntensity),
    fov: String(vpFov),
    env: '0.08',
  });
  if (resolvedLm) {
    q.set('lm', '/lightmap');
    q.set('lmColorSpace', resolvedLm.endsWith('.ktx2') ? 'linear' : 'srgb');
  }
  if (camPos) q.set('camPos', camPos.join(','));
  if (camFwd) q.set('camFwd', camFwd.join(','));

  await page.goto(`${baseUrl}/viewer.html?${q.toString()}`, { waitUntil: 'domcontentloaded' });
  await page.waitForFunction(
    () => window.__IRB_VIEWER__ && (window.__IRB_VIEWER__.getState().ready || window.__IRB_VIEWER__.getState().error),
    undefined, { timeout: 30000 },
  );

  const initState = await page.evaluate(() => window.__IRB_VIEWER__.getState());
  if (initState.error) {
    await context.close();
    return { viewport: vp.label, ok: false, error: initState.error, consoleErrors, pageErrors };
  }
  if (initState.gpuInfo.isSoftware || !/metal|apple/i.test(initState.gpuInfo.renderer)) {
    await context.close();
    throw new Error(`GPU gate requires a hardware Metal renderer: ${JSON.stringify(initState.gpuInfo)}`);
  }

  const perf = await page.evaluate(() => window.__IRB_VIEWER__.measureFrames(120));
  const initShot = path.join(resolvedOutDir, `metal_${vp.label}_cam.png`);
  await page.screenshot({ path: initShot });

  for (const angle of ['top', 'reverse']) {
    await page.evaluate(mode => window.__IRB_VIEWER__.setInspectionView(mode), angle);
    await page.screenshot({ path: path.join(resolvedOutDir, `metal_${vp.label}_${angle}.png`) });
  }
  await page.evaluate(() => window.__IRB_VIEWER__.setInspectionView(null));
  // WASD + BVH walkthrough test
  const startPos = initState.playerPos;
  await page.click('canvas');
  await page.keyboard.down('KeyW');
  await page.waitForTimeout(550);
  await page.keyboard.up('KeyW');
  const midState = await page.evaluate(() => window.__IRB_VIEWER__.getState());
  const movedM = Math.hypot(midState.playerPos[0] - startPos[0], midState.playerPos[2] - startPos[2]);

  await page.keyboard.down('ArrowLeft');
  await page.waitForTimeout(260);
  await page.keyboard.up('ArrowLeft');
  await page.keyboard.down('KeyW');
  await page.waitForTimeout(600);
  await page.keyboard.up('KeyW');
  const endState = await page.evaluate(() => window.__IRB_VIEWER__.getState());
  const walkShot = path.join(resolvedOutDir, `metal_${vp.label}_walk.png`);
  await page.screenshot({ path: walkShot });

  await context.close();
  const spawnAudit = initState.spawnAudit || {};
  const sightlineOk = (spawnAudit.forwardClearanceM ?? 0) >= 0.40;
  const insideOk = spawnAudit.insideRoom !== false;
  const ok = (
    consoleErrors.length === 0 &&
    pageErrors.length === 0 &&
    perf.webglErrorCount === 0 &&
    initState.gpuInfo?.isSoftware === false &&
    perf.avgFps >= 55 &&
    perf.calls > 0 && perf.calls <= 150 &&
    movedM > 0.05 &&
    sightlineOk &&
    insideOk
  );

  return {
    viewport: vp.label,
    ok,
    gpuInfo: initState.gpuInfo,
    loadMs: initState.loadMs,
    bvhBuildMs: initState.bvhBuildMs,
    uv1MeshesBound: initState.uv1MeshesBound,
    totalMeshes: initState.totalMeshes,
    spawnAudit,
    sightlineOk,
    insideOk,
    ...perf,
    walkthrough: {
      startPos: startPos.map((v) => Number(v.toFixed(3))),
      midPos: midState.playerPos.map((v) => Number(v.toFixed(3))),
      endPos: endState.playerPos.map((v) => Number(v.toFixed(3))),
      forwardMoveM: Number(movedM.toFixed(3)),
      walkScreenshot: walkShot,
    },
    screenshotPath: initShot,
    consoleErrors,
    pageErrors,
  };
}

const VIEWPORTS = [
  { label: 'desktop', width: 1440, height: 900, dpr: 1, isMobile: false, hasTouch: false },
  { label: 'mobile_sim', width: 390, height: 844, dpr: 2, isMobile: true, hasTouch: true },
];

const { server, baseUrl } = await startStaticServer();
const browser = await chromium.launch({
  channel: 'chromium',
  headless: true,
  args: ['--headless=new', '--enable-gpu', '--use-angle=metal', '--ignore-gpu-blocklist'],
});

const cases = [];
try {
  for (const vp of VIEWPORTS) {
    const r = await runViewportQA(browser, baseUrl, vp);
    cases.push(r);
  }
} finally {
  await browser.close();
  server.close();
}

const gatePass = cases.every((c) => c.ok);
const report = {
  gate_pass: gatePass,
  glb: resolvedGlb,
  lightmap: resolvedLm,
  testingBoundary: 'Desktop headless Metal Chromium. Mobile viewport simulated. No physical phone tested.',
  cases,
};

fs.mkdirSync(path.dirname(path.resolve(outJson)), { recursive: true });
fs.writeFileSync(path.resolve(outJson), JSON.stringify(report, null, 2));
console.log('GATE5_METAL_QA=' + JSON.stringify(report, null, 2));
if (!gatePass) {
  process.exit(2);
}
