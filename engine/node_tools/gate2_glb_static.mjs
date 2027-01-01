#!/usr/bin/env node
/**
 * Step 7 Gate 2: Static GLB & Decoded Texture VRAM Gate.
 * Checks:
 *   1) glTF-Validator schema errors === 0
 *   2) collapsed_uv0 === 0 (0%) AND collapsed_uv1 === 0 (0%)
 *   3) prims_with_uv1 === primCount
 *   4) GLB plus the provided day lightmap <= 4.0 MiB
 *   5) Decoded GPU texture VRAM sum(w * h * bpp) + external lightmap <= 64.0 MB
 *      (and emits vram_tex_count_warn: true if embedded texture count > 12)
 *
 * Usage:
 *   INTERIOR_NODE_TOOLS=<dir> node gate2_glb_static.mjs --glb <file.glb> [--lightmap <lm.webp|lm.ktx2>] [--out-json <report.json>] [--tools-dir <dir>]
 */
import fs from 'node:fs';
import path from 'node:path';

const args = process.argv.slice(2);
let toolsDir = process.env.INTERIOR_NODE_TOOLS || '';
let glbPath = '';
let lmPath = '';
let outJson = '';
let maxGlbMb = 4.0;
let maxVramMb = 64.0;

for (let i = 0; i < args.length; i++) {
  if (args[i] === '--tools-dir' && args[i + 1]) toolsDir = args[++i];
  else if (args[i] === '--glb' && args[i + 1]) glbPath = args[++i];
  else if (args[i] === '--lightmap' && args[i + 1]) lmPath = args[++i];
  else if (args[i] === '--out-json' && args[i + 1]) outJson = args[++i];
  else if (args[i] === '--max-glb-mb' && args[i + 1]) maxGlbMb = Number(args[++i]);
  else if (args[i] === '--max-vram-mb' && args[i + 1]) maxVramMb = Number(args[++i]);
}

if (!glbPath) {
  console.error('Usage: node gate2_glb_static.mjs --glb <file.glb> [--lightmap <lm>] [--out-json <out.json>] [--tools-dir <dir>]');
  process.exit(1);
}
if (!toolsDir) {
  throw new Error('Set INTERIOR_NODE_TOOLS or pass --tools-dir pointing to node_modules parent.');
}
const nm = (pkg) => path.join(toolsDir, 'node_modules', pkg);

const { NodeIO } = await import(nm('@gltf-transform/core/dist/index.js'));
const { ALL_EXTENSIONS } = await import(nm('@gltf-transform/extensions/dist/index.js'));
const { MeshoptDecoder } = await import(nm('meshoptimizer/index.js'));
const validator = await import(nm('gltf-validator/module.mjs'));

await MeshoptDecoder.ready;

function countCollapsedUvs(uvAttr, idxAttr, triCount) {
  if (!uvAttr) return { totalTris: triCount, collapsed: triCount };
  let collapsed = 0;
  const a = [0, 0], b = [0, 0], c = [0, 0];
  for (let i = 0; i < triCount; i++) {
    const i0 = idxAttr ? idxAttr.getScalar(i * 3) : i * 3;
    const i1 = idxAttr ? idxAttr.getScalar(i * 3 + 1) : i * 3 + 1;
    const i2 = idxAttr ? idxAttr.getScalar(i * 3 + 2) : i * 3 + 2;
    uvAttr.getElement(i0, a);
    uvAttr.getElement(i1, b);
    uvAttr.getElement(i2, c);
    const area2 = Math.abs((b[0] - a[0]) * (c[1] - a[1]) - (c[0] - a[0]) * (b[1] - a[1]));
    if (area2 < 1e-10) collapsed++;
  }
  return { totalTris: triCount, collapsed };
}

const resolvedGlb = path.resolve(glbPath);
const buf = fs.readFileSync(resolvedGlb);
const glbBytes = buf.length;
if (lmPath && (!fs.existsSync(lmPath) || !fs.statSync(lmPath).isFile() || !fs.statSync(lmPath).size)) {
  throw new Error('Provided lightmap is missing or empty: ' + path.basename(lmPath));
}
const lmBytes = lmPath ? fs.statSync(lmPath).size : 0;
const totalBundleBytes = glbBytes + lmBytes;

const valReport = await validator.validateBytes(new Uint8Array(buf));
const io = new NodeIO()
  .registerExtensions(ALL_EXTENSIONS)
  .registerDependencies({ 'meshopt.decoder': MeshoptDecoder });
const doc = await io.read(resolvedGlb);
const root = doc.getRoot();

let totalTris = 0;
let primCount = 0;
let primsWithUv0 = 0;
let primsWithUv1 = 0;
let colUv0 = 0;
let colUv1 = 0;
const offendingUv0 = [];
const offendingUv1 = [];

for (const mesh of root.listMeshes()) {
  const mname = mesh.getName() || '(unnamed)';
  let mCol0 = 0, mCol1 = 0;
  for (const prim of mesh.listPrimitives()) {
    primCount++;
    const pos = prim.getAttribute('POSITION');
    const idx = prim.getIndices();
    const triCount = idx ? Math.floor(idx.getCount() / 3) : (pos ? Math.floor(pos.getCount() / 3) : 0);
    totalTris += triCount;
    const uv0 = prim.getAttribute('TEXCOORD_0');
    const uv1 = prim.getAttribute('TEXCOORD_1');
    if (uv0) primsWithUv0++;
    if (uv1) primsWithUv1++;
    if (triCount > 0) {
      const r0 = countCollapsedUvs(uv0, idx, triCount);
      colUv0 += r0.collapsed;
      mCol0 += r0.collapsed;
      if (uv1) {
        const r1 = countCollapsedUvs(uv1, idx, triCount);
        colUv1 += r1.collapsed;
        mCol1 += r1.collapsed;
      }
    }
  }
  if (mCol0 > 0) offendingUv0.push({ mesh: mname, collapsed: mCol0 });
  if (mCol1 > 0) offendingUv1.push({ mesh: mname, collapsed: mCol1 });
}

// Compute decoded GPU VRAM for embedded textures + external lightmap
let decodedVramBytes = 0;
const texDetails = [];
for (const tex of root.listTextures()) {
  const size = tex.getSize();
  const mime = tex.getMimeType();
  if (size && size[0] > 0 && size[1] > 0) {
    const px = size[0] * size[1];
    const bpp = mime === 'image/ktx2' ? 1 : 4;
    const vram = px * bpp;
    decodedVramBytes += vram;
    texDetails.push({
      name: tex.getName() || '(tex)',
      mime,
      size,
      vram_mb: Number((vram / 1048576).toFixed(2)),
    });
  }
}

if (lmPath && fs.existsSync(lmPath)) {
  let lmVram = 0;
  if (lmPath.endsWith('.ktx2')) {
    lmVram = 5.3 * 1048576;
  } else {
    // Try probing image header with sharp if available, else fall back to byte heuristic
    try {
      const { createRequire } = await import('node:module');
      const req = createRequire(import.meta.url);
      const sharp = req(nm('sharp'));
      const meta = await sharp(lmPath).metadata();
      lmVram = (meta.width || 1024) * (meta.height || 1024) * 4;
    } catch {
      lmVram = lmBytes > 200000 ? 2048 * 2048 * 4 : 1024 * 1024 * 4;
    }
  }
  decodedVramBytes += lmVram;
  texDetails.push({
    name: path.basename(lmPath),
    mime: lmPath.endsWith('.ktx2') ? 'image/ktx2' : 'image/webp',
    size: ['external_lightmap'],
    vram_mb: Number((lmVram / 1048576).toFixed(2)),
  });
}

const decodedVramMb = Number((decodedVramBytes / (1024 * 1024)).toFixed(2));
const texCount = root.listTextures().length;
const vramTexCountWarn = texCount > 12;

const valErrors = valReport.issues?.numErrors ?? 0;
const valWarnings = valReport.issues?.numWarnings ?? 0;
const gatePass = (
  primCount > 0 && totalTris > 0 &&
  valErrors === 0 &&
  colUv0 === 0 &&
  colUv1 === 0 &&
  primsWithUv1 === primCount &&
  totalBundleBytes <= maxGlbMb * 1024 * 1024 &&
  decodedVramBytes <= maxVramMb * 1024 * 1024
);

const report = {
  gate_pass: gatePass,
  glb_bytes: glbBytes,
  glb_mb: Number((glbBytes / (1024 * 1024)).toFixed(3)),
  lightmap_bytes: lmBytes,
  total_bundle_bytes: totalBundleBytes,
  total_bundle_mb: Number((totalBundleBytes / (1024 * 1024)).toFixed(3)),
  decoded_vram_mb: decodedVramMb,
  max_vram_mb: maxVramMb,
  vram_tex_count_warn: vramTexCountWarn,
  vram_warning_msg: vramTexCountWarn
    ? `Texture count (${texCount}) > 12; downscale Albedo/Normal textures to 512-1024px or use toktx UASTC/ETC1S if approaching ${maxVramMb} MB VRAM.`
    : null,
  nodes: root.listNodes().length,
  meshes: root.listMeshes().length,
  materials: root.listMaterials().length,
  textures: texCount,
  primitives: primCount,
  prims_with_uv0: primsWithUv0,
  prims_with_uv1: primsWithUv1,
  triangles: totalTris,
  collapsed_uv0: colUv0,
  collapsed_uv0_pct: totalTris ? Number(((colUv0 / totalTris) * 100).toFixed(4)) : 0,
  collapsed_uv1: colUv1,
  collapsed_uv1_pct: totalTris ? Number(((colUv1 / totalTris) * 100).toFixed(4)) : 0,
  validator_errors: valErrors,
  validator_warnings: valWarnings,
  validator_error_msgs: (valReport.issues?.messages || []).filter((m) => m.severity === 0),
  offending_uv0: offendingUv0,
  offending_uv1: offendingUv1,
  texture_vram_breakdown: texDetails,
};

console.log('GATE2=' + JSON.stringify(report, null, 2));
if (outJson) {
  fs.mkdirSync(path.dirname(path.resolve(outJson)), { recursive: true });
  fs.writeFileSync(path.resolve(outJson), JSON.stringify(report, null, 2));
}
if (!gatePass) {
  process.exit(2);
}
