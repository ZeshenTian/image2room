#!/usr/bin/env node
/**
 * Record 3 optimized (<5 MB) Hero GIFs and a 1280x640 OG social preview image
 * using real headless Metal GPU Playwright + ffmpeg palette optimization.
 */
import http from 'node:http';
import fs from 'node:fs';
import path from 'node:path';
import { execFileSync } from 'node:child_process';
import { fileURLToPath } from 'node:url';

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const REPO_ROOT = path.resolve(__dirname, '..');
const DIST_DIR = path.join(REPO_ROOT, 'apps/studio/dist');
const MEDIA_DIR = path.join(REPO_ROOT, 'docs/media');
const FRAMES_ROOT = path.join(REPO_ROOT, 'artifacts/gif-frames');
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
  '.png': 'image/png',
};

function startStaticServer(rootDir) {
  return new Promise((resolve) => {
    const server = http.createServer((req, res) => {
      const urlPath = decodeURIComponent((req.url || '/').split('?')[0]);
      if (urlPath.startsWith('/api/')) {
        res.writeHead(404);
        res.end();
        return;
      }
      let rel = urlPath === '/' ? 'index.html' : urlPath.replace(/^\/+/, '');
      let fp = path.join(rootDir, rel);
      if (!fp.startsWith(rootDir) || !fs.existsSync(fp) || fs.statSync(fp).isDirectory()) {
        fp = path.join(rootDir, 'index.html');
      }
      res.writeHead(200, { 'Content-Type': MIME[path.extname(fp).toLowerCase()] || 'application/octet-stream' });
      fs.createReadStream(fp).pipe(res);
    });
    server.listen(0, '127.0.0.1', () => resolve({ server, port: server.address().port }));
  });
}

function encodeGif(frameDir, outGif, fps = 8, width = 800) {
  const palette = path.join(frameDir, 'palette.png');
  const pattern = path.join(frameDir, 'frame_%04d.png');
  execFileSync('ffmpeg', [
    '-y', '-framerate', String(fps), '-i', pattern,
    '-vf', `scale=${width}:-1:flags=lanczos,palettegen=max_colors=192:stats_mode=diff`,
    palette,
  ], { stdio: 'ignore' });
  execFileSync('ffmpeg', [
    '-y', '-framerate', String(fps), '-i', pattern, '-i', palette,
    '-lavfi', `scale=${width}:-1:flags=lanczos[x];[x][1:v]paletteuse=dither=bayer:bayer_scale=4:diff_mode=rectangle`,
    outGif,
  ], { stdio: 'ignore' });
  const mb = fs.statSync(outGif).size / (1024 * 1024);
  console.log(`GIF ${path.basename(outGif)}: ${mb.toFixed(2)} MB`);
  if (mb >= 5.0) {
    // Re-encode slightly narrower if ever >= 5 MB
    execFileSync('ffmpeg', [
      '-y', '-framerate', String(fps), '-i', pattern, '-i', palette,
      '-lavfi', `scale=680:-1:flags=lanczos[x];[x][1:v]paletteuse=dither=bayer:bayer_scale=4:diff_mode=rectangle`,
      outGif,
    ], { stdio: 'ignore' });
    console.log(`GIF ${path.basename(outGif)} (re-encoded 680px): ${(fs.statSync(outGif).size / (1024 * 1024)).toFixed(2)} MB`);
  }
}

async function waitLoaded(page) {
  await page.waitForFunction(() => {
    const dbg = window.__STUDIO_DEBUG__;
    return dbg && dbg.getState && !dbg.getState().loading && dbg.getSpec() !== null;
  }, { timeout: 25000 });
  await page.waitForTimeout(350);
}

fs.mkdirSync(MEDIA_DIR, { recursive: true });
fs.mkdirSync(FRAMES_ROOT, { recursive: true });

const { server, port } = await startStaticServer(DIST_DIR);
const browser = await chromium.launch({
  headless: true,
  args: ['--use-gl=angle', '--use-angle=metal', '--enable-webgl', '--ignore-gpu-blocklist'],
});

try {
  const ctx = await browser.newContext({ viewport: { width: 960, height: 540 } });
  const page = await ctx.newPage();
  await page.goto(`http://127.0.0.1:${port}/`, { waitUntil: 'domcontentloaded' });
  await waitLoaded(page);

  // === GIF 1: hero-photo-to-room.gif ===
  const d1 = path.join(FRAMES_ROOT, 'gif1');
  fs.mkdirSync(d1, { recursive: true });
  let f1 = 0;
  const snap1 = async (count = 1) => {
    for (let i = 0; i < count; i++) {
      f1++;
      await page.screenshot({ path: path.join(d1, `frame_${String(f1).padStart(4, '0')}.png`) });
    }
  };

  // Before/After reveal sweep on modern-living
  await page.click('#btn-before');
  for (const pct of [95, 80, 62, 44, 24, 5]) {
    await page.evaluate((v) => {
      const s = document.getElementById('before-slider');
      s.value = String(v);
      s.dispatchEvent(new Event('input', { bubbles: true }));
    }, pct);
    await page.waitForTimeout(60);
    await snap1(2);
  }
  await page.click('#btn-before');
  await page.waitForTimeout(100);

  // Smooth walkthrough step forward & gentle pan
  await page.keyboard.down('KeyW');
  for (let i = 0; i < 6; i++) {
    await page.waitForTimeout(110);
    await snap1(1);
  }
  await page.keyboard.up('KeyW');

  // Switch to Cozy Bedroom + walk
  await page.click('#btn-rooms');
  await page.waitForTimeout(80);
  await page.click('[data-room-id="cozy-bedroom"]');
  await waitLoaded(page);
  await snap1(4);
  await page.keyboard.down('KeyW');
  for (let i = 0; i < 5; i++) {
    await page.waitForTimeout(110);
    await snap1(1);
  }
  await page.keyboard.up('KeyW');

  // Switch to 4-View Hotel Suite + walk
  await page.click('#btn-rooms');
  await page.waitForTimeout(80);
  await page.click('[data-room-id="hotel-suite"]');
  await waitLoaded(page);
  await snap1(4);
  await page.keyboard.down('KeyW');
  for (let i = 0; i < 6; i++) {
    await page.waitForTimeout(110);
    await snap1(1);
  }
  await page.keyboard.up('KeyW');
  await snap1(3);

  encodeGif(d1, path.join(MEDIA_DIR, 'hero-photo-to-room.gif'), 8, 760);

  // === GIF 2: hero-edit-and-rebake.gif ===
  const d2 = path.join(FRAMES_ROOT, 'gif2');
  fs.mkdirSync(d2, { recursive: true });
  let f2 = 0;
  const snap2 = async (count = 1) => {
    for (let i = 0; i < count; i++) {
      f2++;
      await page.screenshot({ path: path.join(d2, `frame_${String(f2).padStart(4, '0')}.png`) });
    }
  };

  await page.click('#btn-rooms');
  await page.waitForTimeout(80);
  await page.click('[data-room-id="modern-living"]');
  await waitLoaded(page);
  await snap2(4);

  // Enter Edit Mode & select sofa -> recolor terracotta -> undo
  await page.click('#btn-mode-edit');
  await page.waitForTimeout(150);
  await page.evaluate(() => window.__STUDIO_DEBUG__.selectFurniture('sofa_blue'));
  await page.waitForTimeout(120);
  await snap2(4);
  await page.click('.swatch[data-hex="#B85D3B"]');
  await page.waitForTimeout(150);
  await snap2(5);
  await page.click('#btn-undo');
  await page.waitForTimeout(150);
  await snap2(3);
  await page.click('[data-close-panel="edit"]');
  await page.waitForTimeout(100);

  // Open AI Edit -> apply Sage Walls + Angle Chair -> Add Oak Coffee Table -> Undo
  await page.click('#btn-nl');
  await page.waitForTimeout(140);
  await snap2(3);
  await page.click('#nl-presets button:nth-child(1)');
  await page.waitForTimeout(180);
  await snap2(5);
  await page.click('#nl-presets button:nth-child(3)');
  await page.waitForTimeout(180);
  await snap2(5);
  await page.click('[data-close-panel="nl"]');
  await page.waitForTimeout(100);

  // Smooth Day -> Evening dual-lightmap crossfade
  await page.click('#btn-rooms');
  await page.waitForTimeout(100);
  for (const pct of [0, 20, 40, 60, 80, 100]) {
    await page.evaluate((v) => {
      const s = document.getElementById('light-mix-slider');
      s.value = String(v);
      s.dispatchEvent(new Event('input', { bubbles: true }));
    }, pct);
    await page.waitForTimeout(80);
    await snap2(2);
  }
  await page.click('[data-close-panel="rooms"]');
  await page.waitForTimeout(100);
  await snap2(5);

  encodeGif(d2, path.join(MEDIA_DIR, 'hero-edit-and-rebake.gif'), 8, 760);

  await ctx.close();
} finally {
  await browser.close();
  server.close();
}

// === GIF 3: hero-meshy-refine.gif + OG Preview 1280x640 via Python Pillow + ffmpeg ===
execFileSync(path.join(REPO_ROOT, '.venv/bin/python'), ['-c', `
import subprocess
from pathlib import Path
from PIL import Image, ImageDraw, ImageFont

root = Path(${JSON.stringify(REPO_ROOT)})
media = root / 'docs' / 'media'
ev = root / 'artifacts' / 'launch-evidence'
f3 = root / 'artifacts' / 'gif-frames' / 'gif3'
f3.mkdir(parents=True, exist_ok=True)

def find_file(folder: Path, prefix: str) -> Path | None:
    for p in sorted(folder.glob('*.png')):
        if prefix in p.name:
            return p
    return None

def fit_box(img_path: Path, size=(340, 340), bg=(245, 245, 247)):
    canvas = Image.new('RGB', size, bg)
    with Image.open(img_path) as im:
        im = im.convert('RGB')
        im.thumbnail((size[0] - 16, size[1] - 16), Image.Resampling.LANCZOS)
        canvas.paste(im, ((size[0] - im.width) // 2, (size[1] - im.height) // 2))
    return canvas

def cover_box(img_path: Path, size=(420, 340)):
    with Image.open(img_path) as im:
        im = im.convert('RGB')
        scale = max(size[0] / im.width, size[1] / im.height)
        im = im.resize((int(im.width * scale), int(im.height * scale)), Image.Resampling.LANCZOS)
        x0 = (im.width - size[0]) // 2
        y0 = (im.height - size[1]) // 2
        return im.crop((x0, y0, x0 + size[0], y0 + size[1]))

try:
    font_lg = ImageFont.truetype('/System/Library/Fonts/Helvetica.ttc', 24)
    font_md = ImageFont.truetype('/System/Library/Fonts/Helvetica.ttc', 16)
    font_xl = ImageFont.truetype('/System/Library/Fonts/Helvetica.ttc', 44)
except Exception:
    font_lg = font_md = font_xl = ImageFont.load_default()

# Build 2 real Meshy hero showcase slides (Modern Living armchair/sofa + Cozy Bedroom bed)
slides = [
    (
        'Modern Living — Photo Crop -> Studio Ref -> Baked 3D Room (1.95 MB GLB)',
        root / 'apps/studio/public/demos/modern-living/before.jpg',
        find_file(ev / 'living-meshy', 'studio_ref'),
        ev / 'living-meshy' / 'main.png',
    ),
    (
        'Cozy Bedroom — Photo Crop -> Studio Ref -> Baked 3D Room (0.81 MB GLB)',
        root / 'apps/studio/public/demos/cozy-bedroom/before.jpg',
        find_file(ev / 'cozy-bedroom', 'studio_ref'),
        ev / 'cozy-bedroom' / 'main.png',
    ),
    (
        'Hotel Suite (4-View) — Multi-View Photos -> Meshy Assets -> 60 FPS WebGL (1.21 MB)',
        root / 'apps/studio/public/demos/hotel-suite/before.jpg',
        find_file(ev / 'hotel-suite', 'studio_ref'),
        ev / 'hotel-suite' / 'main.png',
    ),
]

W, H = 960, 480
frame_idx = 0
for title, before_p, ref_p, room_p in slides:
    if not (before_p.is_file() and ref_p and ref_p.is_file() and room_p.is_file()):
        continue
    panels = [
        ('1. Input Photo', cover_box(before_p, (280, 320))),
        ('2. Studio Ref -> Meshy 3D', fit_box(ref_p, (280, 320), (255, 255, 255))),
        ('3. Baked WebGL Room (60 FPS)', cover_box(room_p, (312, 320))),
    ]
    for step in range(1, 5):
        img = Image.new('RGB', (W, H), (248, 248, 250))
        dr = ImageDraw.Draw(img)
        dr.text((28, 22), title, fill=(24, 24, 24), font=font_lg)
        xs = [28, 324, 620]
        for idx, (lbl, pimg) in enumerate(panels):
            if idx < step:
                img.paste(pimg, (xs[idx], 76))
                dr.rectangle([xs[idx], 76, xs[idx] + pimg.width, 76 + pimg.height], outline=(225, 225, 228), width=1)
                dr.text((xs[idx], 412), lbl, fill=(70, 70, 74), font=font_md)
        repeat = 4 if step == 4 else 2
        for _ in range(repeat):
            frame_idx += 1
            img.save(f3 / f'frame_{frame_idx:04d}.png')

palette = f3 / 'palette.png'
out_gif = media / 'hero-meshy-refine.gif'
subprocess.run(['ffmpeg', '-y', '-framerate', '4', '-i', str(f3 / 'frame_%04d.png'), '-vf', 'scale=820:-1:flags=lanczos,palettegen=max_colors=192', str(palette)], check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
subprocess.run(['ffmpeg', '-y', '-framerate', '4', '-i', str(f3 / 'frame_%04d.png'), '-i', str(palette), '-lavfi', 'scale=820:-1:flags=lanczos[x];[x][1:v]paletteuse=dither=bayer:bayer_scale=3', str(out_gif)], check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
print(f'GIF hero-meshy-refine.gif: {out_gif.stat().st_size / (1024 * 1024):.2f} MB')

# === Build crisp 1280x640 GitHub OG Preview ===
og = Image.new('RGB', (1280, 640), (248, 249, 251))
dr = ImageDraw.Draw(og)
dr.text((48, 34), 'image2room', fill=(24, 24, 24), font=font_xl)
dr.text((48, 92), 'Photo to <4 MB Editable 60 FPS WebGL 3D Rooms  |  Dual Baked Lightmaps  |  MIT + GPL-3.0', fill=(96, 96, 102), font=font_lg)

og_cards = [
    ('Modern Living · 1.95 MB · 7.58/10', ev / 'living-meshy' / 'main.png', 48),
    ('Cozy Bedroom · 0.81 MB · 7.50/10', ev / 'cozy-bedroom' / 'main.png', 456),
    ('Hotel Suite (4-View) · 1.21 MB · 7.83/10', ev / 'hotel-suite' / 'main.png', 864),
]
for caption, img_p, x in og_cards:
    card = cover_box(img_p, (368, 412))
    og.paste(card, (x, 152))
    dr.rectangle([x, 152, x + 368, 564], outline=(222, 224, 228), width=2)
    dr.text((x, 578), caption, fill=(36, 36, 40), font=font_md)

og_path = media / 'og-preview.png'
og.save(og_path, format='PNG', optimize=True)
print(f'OG preview saved: {og_path} ({og.size}, {og_path.stat().st_size / 1024:.1f} KB)')
`], { stdio: 'inherit' });
