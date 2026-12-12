#!/usr/bin/env node
/**
 * Step 6b: Compress Blender raw WEBP GLB using @gltf-transform v4.5.1 (Meshopt + WebP).
 * Enforces decoded GPU texture VRAM <= 58 MB (<= 64 MB Gate 2 ceiling with external lightmap)
 * by normalizing odd 1025/1026 dimensions and downscaling normal/roughness (then diffuse) to 512x512
 * when textures > 12 or total VRAM > 58 MB. Strictly skips TEXCOORD_1 in quantize()!
 *
 * Usage:
 *   INTERIOR_NODE_TOOLS=<dir> node compress_glb.mjs <in_raw.glb> <out_compressed.glb> [--lightmap <lm>] [--tools-dir <dir>]
 */
import fs from 'node:fs';
import path from 'node:path';
import { createRequire } from 'node:module';

const args = process.argv.slice(2);
let toolsDir = process.env.INTERIOR_NODE_TOOLS || '';
let lmPath = '';
const posArgs = [];
for (let i = 0; i < args.length; i++) {
  if (args[i] === '--tools-dir' && args[i + 1]) {
    toolsDir = args[++i];
  } else if (args[i] === '--lightmap' && args[i + 1]) {
    lmPath = args[++i];
  } else {
    posArgs.push(args[i]);
  }
}

const [inGlb, outGlb] = posArgs;
if (!inGlb || !outGlb) {
  console.error('Usage: node compress_glb.mjs <in_raw.glb> <out_compressed.glb> [--lightmap <lm>] [--tools-dir <dir>]');
  process.exit(1);
}
if (!toolsDir) {
  throw new Error('Set INTERIOR_NODE_TOOLS or pass --tools-dir pointing to node_modules parent.');
}
const nm = (pkg) => path.join(toolsDir, 'node_modules', pkg);

const { NodeIO } = await import(nm('@gltf-transform/core/dist/index.js'));
const { ALL_EXTENSIONS, EXTMeshoptCompression } = await import(nm('@gltf-transform/extensions/dist/index.js'));
const { dedup, weld, join, prune, reorder, quantize, textureCompress } = await import(nm('@gltf-transform/functions/dist/index.js'));
const { MeshoptEncoder, MeshoptDecoder } = await import(nm('meshoptimizer/index.js'));
const req = createRequire(import.meta.url);
const sharp = req(nm('sharp'));

await MeshoptEncoder.ready;
await MeshoptDecoder.ready;

const io = new NodeIO()
  .registerExtensions(ALL_EXTENSIONS)
  .registerDependencies({
    'meshopt.decoder': MeshoptDecoder,
    'meshopt.encoder': MeshoptEncoder,
  });

const doc = await io.read(path.resolve(inGlb));
for (const mat of doc.getRoot().listMaterials()) {
  mat.setRoughnessFactor(Math.min(1, Math.max(0, mat.getRoughnessFactor())));
  mat.setMetallicFactor(Math.min(1, Math.max(0, mat.getMetallicFactor())));
}

// Compute external lightmap VRAM reserve (default 4.0 MB for 1024x1024 RGBA)
let lmVramBytes = 4 * 1024 * 1024;
if (lmPath && fs.existsSync(lmPath)) {
  if (lmPath.endsWith('.ktx2')) {
    lmVramBytes = 5.3 * 1048576;
  } else {
    try {
      const m = await sharp(lmPath).metadata();
      lmVramBytes = (m.width || 1024) * (m.height || 1024) * 4;
    } catch {
      lmVramBytes = 4 * 1024 * 1024;
    }
  }
}

const MAX_VRAM_MB = 58.0;
const nonColorSet = new Set();
const baseColorSet = new Set();
for (const mat of doc.getRoot().listMaterials()) {
  if (mat.getNormalTexture()) nonColorSet.add(mat.getNormalTexture());
  if (mat.getMetallicRoughnessTexture()) nonColorSet.add(mat.getMetallicRoughnessTexture());
  if (mat.getOcclusionTexture()) nonColorSet.add(mat.getOcclusionTexture());
  if (mat.getBaseColorTexture()) baseColorSet.add(mat.getBaseColorTexture());
}

const textures = doc.getRoot().listTextures();
const texMeta = new Map();
for (const tex of textures) {
  const img = tex.getImage();
  let w = 0, h = 0;
  if (img) {
    try {
      const m = await sharp(Buffer.from(img)).metadata();
      w = m.width || 0;
      h = m.height || 0;
    } catch {
      const sz = tex.getSize();
      if (sz) { w = sz[0]; h = sz[1]; }
    }
  }
  const tname = (tex.getName() || '').toLowerCase();
  const isNonColor = nonColorSet.has(tex) || (!baseColorSet.has(tex) && /normal|rough|orm|metal|occ/.test(tname));
  texMeta.set(tex, { w, h, isNonColor });
}

async function resizeTex(tex, targetW, targetH) {
  const img = tex.getImage();
  if (!img) return;
  const resized = await sharp(Buffer.from(img))
    .resize(targetW, targetH, { fit: 'fill' })
    .png()
    .toBuffer();
  tex.setImage(new Uint8Array(resized));
  tex.setMimeType('image/png');
  const info = texMeta.get(tex);
  info.w = targetW;
  info.h = targetH;
}

function currentVramMb() {
  let bytes = lmVramBytes;
  for (const tex of textures) {
    const { w, h } = texMeta.get(tex);
    if (w > 0 && h > 0) bytes += w * h * 4;
  }
  return bytes / (1024 * 1024);
}

// 1) Normalize odd dimensions like 1024x1025 / 1024x1026 -> <= 1024x1024
for (const tex of textures) {
  const { w, h } = texMeta.get(tex);
  if (w > 1024 || h > 1024) {
    await resizeTex(tex, Math.min(1024, w), Math.min(1024, h));
  }
}

// 2) If textures > 12 or VRAM > 58 MB, downscale normal/roughness maps to 512x512 first
if (textures.length > 12 || currentVramMb() > MAX_VRAM_MB) {
  for (const tex of textures) {
    const { w, h, isNonColor } = texMeta.get(tex);
    if (isNonColor && (w > 512 || h > 512)) {
      await resizeTex(tex, Math.min(512, w), Math.min(512, h));
    }
  }
}

// 3) If VRAM still > 58 MB, downscale baseColor/diffuse textures to 512x512
if (currentVramMb() > MAX_VRAM_MB) {
  const diffuseSorted = textures
    .filter((t) => !texMeta.get(t).isNonColor && (texMeta.get(t).w > 512 || texMeta.get(t).h > 512))
    .sort((a, b) => (texMeta.get(b).w * texMeta.get(b).h) - (texMeta.get(a).w * texMeta.get(a).h));
  for (const tex of diffuseSorted) {
    if (currentVramMb() <= MAX_VRAM_MB) break;
    const { w, h } = texMeta.get(tex);
    await resizeTex(tex, Math.min(512, w), Math.min(512, h));
  }
}

// 4) Safety pass: if still > 58 MB, downscale non-color maps to 256x256
if (currentVramMb() > MAX_VRAM_MB) {
  for (const tex of textures) {
    if (currentVramMb() <= MAX_VRAM_MB) break;
    const { w, h, isNonColor } = texMeta.get(tex);
    if (isNonColor && (w > 256 || h > 256)) {
      await resizeTex(tex, Math.min(256, w), Math.min(256, h));
    }
  }
}

await doc.transform(
  dedup(),
  weld(),
  join({ keepNamed: true, cleanup: false }),
  prune({ keepAttributes: true, keepLeaves: false }),
  reorder({ encoder: MeshoptEncoder, target: 'size' }),
  quantize({
    // CRITICAL: skip TEXCOORD_1 to prevent 12/16-bit UV1 collapse
    pattern: /^(POSITION|NORMAL|TANGENT|TEXCOORD_0|JOINTS|WEIGHTS|COLOR)(_\d+)?$/,
    quantizePosition: 14,
    quantizeNormal: 10,
    quantizeTexcoord: 16,
  }),
  textureCompress({ encoder: sharp, targetFormat: 'webp', quality: 85 }),
);

doc.createExtension(EXTMeshoptCompression)
  .setRequired(true)
  .setEncoderOptions({ method: EXTMeshoptCompression.EncoderMethod.QUANTIZE });

fs.mkdirSync(path.dirname(path.resolve(outGlb)), { recursive: true });
await io.write(path.resolve(outGlb), doc);
const bytes = fs.statSync(path.resolve(outGlb)).size;
const estVramMb = Number(currentVramMb().toFixed(2));
console.log(JSON.stringify({ ok: true, outGlb, bytes, mb: Number((bytes / (1024 * 1024)).toFixed(3)), estimated_vram_mb: estVramMb, textures: textures.length }));
