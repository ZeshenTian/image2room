import * as THREE from 'three';
import type { RoomOpening, RoomShell, RoomStyle } from './contract.ts';

export interface PbrTextureSet {
  map: THREE.Texture;
  normalMap: THREE.DataTexture;
  roughnessMap: THREE.DataTexture;
}

function mulberry32(seed: number): () => number {
  let a = seed >>> 0;
  return () => {
    a |= 0;
    a = (a + 0x6d2b79f5) | 0;
    let t = Math.imul(a ^ (a >>> 15), 1 | a);
    t = (t + Math.imul(t ^ (t >>> 7), 61 | t)) ^ t;
    return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
  };
}

function hexToRgb(hex: string): [number, number, number] {
  const clean = hex.replace('#', '');
  const num = Number.parseInt(clean.length === 6 ? clean : 'cccccc', 16);
  return [(num >> 16) & 255, (num >> 8) & 255, num & 255];
}

function clampByte(v: number): number {
  return v < 0 ? 0 : v > 255 ? 255 : Math.round(v);
}

function rgbCss(r: number, g: number, b: number, a = 1): string {
  return a >= 1
    ? `rgb(${clampByte(r)},${clampByte(g)},${clampByte(b)})`
    : `rgba(${clampByte(r)},${clampByte(g)},${clampByte(b)},${a.toFixed(3)})`;
}

/** Convert a scalar heightfield [0..1] into a wrap-around tangent-space normal DataTexture. */
export function heightToNormalTexture(
  heightField: Float32Array,
  width: number,
  height: number,
  strength = 2.2,
): THREE.DataTexture {
  const data = new Uint8Array(width * height * 4);
  for (let y = 0; y < height; y++) {
    const ym = (y - 1 + height) % height;
    const yp = (y + 1) % height;
    for (let x = 0; x < width; x++) {
      const xm = (x - 1 + width) % width;
      const xp = (x + 1) % width;
      const hL = heightField[y * width + xm];
      const hR = heightField[y * width + xp];
      const hD = heightField[ym * width + x];
      const hU = heightField[yp * width + x];
      const dx = (hL - hR) * strength;
      const dy = (hD - hU) * strength;
      const dz = 1.0;
      const inv = 1 / Math.hypot(dx, dy, dz);
      const idx = (y * width + x) * 4;
      data[idx] = clampByte((dx * inv * 0.5 + 0.5) * 255);
      data[idx + 1] = clampByte((dy * inv * 0.5 + 0.5) * 255);
      data[idx + 2] = clampByte((dz * inv * 0.5 + 0.5) * 255);
      data[idx + 3] = 255;
    }
  }
  const tex = new THREE.DataTexture(data, width, height, THREE.RGBAFormat);
  tex.wrapS = tex.wrapT = THREE.RepeatWrapping;
  tex.magFilter = THREE.LinearFilter;
  tex.minFilter = THREE.LinearMipmapLinearFilter;
  tex.generateMipmaps = true;
  tex.needsUpdate = true;
  return tex;
}

export function scalarToRoughnessTexture(
  roughField: Float32Array,
  width: number,
  height: number,
): THREE.DataTexture {
  const data = new Uint8Array(width * height * 4);
  for (let i = 0; i < width * height; i++) {
    const v = clampByte(roughField[i] * 255);
    const idx = i * 4;
    data[idx] = v;
    data[idx + 1] = v;
    data[idx + 2] = v;
    data[idx + 3] = 255;
  }
  const tex = new THREE.DataTexture(data, width, height, THREE.RGBAFormat);
  tex.wrapS = tex.wrapT = THREE.RepeatWrapping;
  tex.magFilter = THREE.LinearFilter;
  tex.minFilter = THREE.LinearMipmapLinearFilter;
  tex.generateMipmaps = true;
  tex.needsUpdate = true;
  return tex;
}

export class ProceduralTextureCache {
  private pbrSets = new Map<string, PbrTextureSet>();
  private singleTextures = new Map<string, THREE.Texture>();

  getToonGradient(): THREE.DataTexture {
    const key = 'toon_gradient_4step';
    const existing = this.singleTextures.get(key) as THREE.DataTexture | undefined;
    if (existing) return existing;
    const shades = [68, 138, 205, 255];
    const data = new Uint8Array(shades.length * 4);
    for (let i = 0; i < shades.length; i++) {
      data[i * 4] = shades[i];
      data[i * 4 + 1] = shades[i];
      data[i * 4 + 2] = shades[i];
      data[i * 4 + 3] = 255;
    }
    const tex = new THREE.DataTexture(data, shades.length, 1, THREE.RGBAFormat);
    tex.minFilter = THREE.NearestFilter;
    tex.magFilter = THREE.NearestFilter;
    tex.generateMipmaps = false;
    tex.needsUpdate = true;
    this.singleTextures.set(key, tex);
    return tex;
  }

  getContactShadowTexture(): THREE.CanvasTexture {
    const key = 'contact_shadow_radial';
    const existing = this.singleTextures.get(key) as THREE.CanvasTexture | undefined;
    if (existing) return existing;
    const canvas = document.createElement('canvas');
    canvas.width = 128;
    canvas.height = 128;
    const ctx = canvas.getContext('2d')!;
    const grad = ctx.createRadialGradient(64, 64, 6, 64, 64, 62);
    grad.addColorStop(0, 'rgba(18, 14, 10, 0.44)');
    grad.addColorStop(0.55, 'rgba(18, 14, 10, 0.19)');
    grad.addColorStop(1, 'rgba(18, 14, 10, 0.0)');
    ctx.fillStyle = grad;
    ctx.fillRect(0, 0, 128, 128);
    const tex = new THREE.CanvasTexture(canvas);
    this.singleTextures.set(key, tex);
    return tex;
  }

  getEdgeAoTexture(): THREE.CanvasTexture {
    const key = 'edge_ao_linear';
    const existing = this.singleTextures.get(key) as THREE.CanvasTexture | undefined;
    if (existing) return existing;
    const canvas = document.createElement('canvas');
    canvas.width = 16;
    canvas.height = 128;
    const ctx = canvas.getContext('2d')!;
    const grad = ctx.createLinearGradient(0, 128, 0, 0);
    grad.addColorStop(0, 'rgba(15, 12, 10, 0.34)');
    grad.addColorStop(0.4, 'rgba(15, 12, 10, 0.11)');
    grad.addColorStop(1, 'rgba(15, 12, 10, 0.0)');
    ctx.fillStyle = grad;
    ctx.fillRect(0, 0, 16, 128);
    const tex = new THREE.CanvasTexture(canvas);
    this.singleTextures.set(key, tex);
    return tex;
  }

  getLightShaftTexture(tintHex = '#ffe4b5'): THREE.CanvasTexture {
    const key = `light_shaft:${tintHex.toLowerCase()}`;
    const existing = this.singleTextures.get(key) as THREE.CanvasTexture | undefined;
    if (existing) return existing;
    const [r, g, b] = hexToRgb(tintHex);
    const canvas = document.createElement('canvas');
    canvas.width = 128;
    canvas.height = 256;
    const ctx = canvas.getContext('2d')!;
    const vGrad = ctx.createLinearGradient(0, 0, 0, 256);
    vGrad.addColorStop(0, `rgba(${r}, ${g}, ${b}, 0.24)`);
    vGrad.addColorStop(0.55, `rgba(${r}, ${g}, ${b}, 0.09)`);
    vGrad.addColorStop(1, `rgba(${r}, ${g}, ${b}, 0.0)`);
    ctx.fillStyle = vGrad;
    ctx.fillRect(0, 0, 128, 256);
    // Soft horizontal edge vignette
    ctx.globalCompositeOperation = 'destination-in';
    const hGrad = ctx.createLinearGradient(0, 0, 128, 0);
    hGrad.addColorStop(0, 'rgba(0,0,0,0)');
    hGrad.addColorStop(0.16, 'rgba(0,0,0,1)');
    hGrad.addColorStop(0.84, 'rgba(0,0,0,1)');
    hGrad.addColorStop(1, 'rgba(0,0,0,0)');
    ctx.fillStyle = hGrad;
    ctx.fillRect(0, 0, 128, 256);
    const tex = new THREE.CanvasTexture(canvas);
    tex.colorSpace = THREE.SRGBColorSpace;
    this.singleTextures.set(key, tex);
    return tex;
  }

  getFloorSet(
    pattern: NonNullable<RoomShell['floor']['pattern']> | undefined,
    baseColor: string,
    style: RoomStyle = 'realistic',
  ): PbrTextureSet {
    const pat = pattern ?? 'plank_wood';
    const key = `floor:${pat}:${baseColor.toLowerCase()}:${style}`;
    const cached = this.pbrSets.get(key);
    if (cached) return cached;

    const size = 256;
    const canvas = document.createElement('canvas');
    canvas.width = size;
    canvas.height = size;
    const ctx = canvas.getContext('2d')!;
    const [br, bg, bb] = hexToRgb(baseColor);
    const heights = new Float32Array(size * size).fill(0.75);
    const rough = new Float32Array(size * size).fill(0.62);
    const rng = mulberry32(pat.length * 997 + br * 31 + bg * 17 + bb);

    ctx.fillStyle = rgbCss(br, bg, bb);
    ctx.fillRect(0, 0, size, size);

    if (pat === 'herringbone_oak') {
      // True interlocking 45-degree V-chevron herringbone oak parquet planks
      const unit = 24;
      const ratio = 4; // each plank is 4 * unit long by 1 * unit wide
      ctx.save();
      ctx.translate(size / 2, size / 2);
      ctx.rotate(Math.PI / 4);
      for (let i = -14; i <= 14; i++) {
        for (let k = -4; k <= 4; k++) {
          // Horizontal plank in rotated frame: [x0 .. x0 + ratio*unit, y0 .. y0 + unit]
          const hx = (i + k * 2 * ratio) * unit;
          const hy = i * unit;
          const hTone = (rng() - 0.5) * 30;
          ctx.fillStyle = rgbCss(br + hTone, bg + hTone * 0.86, bb + hTone * 0.68);
          ctx.fillRect(hx + 0.7, hy + 0.7, ratio * unit - 1.4, unit - 1.4);
          ctx.strokeStyle = rgbCss(br * 0.56, bg * 0.52, bb * 0.46, 0.62);
          ctx.lineWidth = 1.1;
          ctx.strokeRect(hx + 0.5, hy + 0.5, ratio * unit - 1, unit - 1);
          // Wood grain lines along horizontal plank
          ctx.strokeStyle = rgbCss(br + hTone - 18, bg + hTone - 15, bb + hTone - 11, 0.24);
          for (let f = 1; f <= 3; f++) {
            ctx.beginPath();
            ctx.moveTo(hx + 2, hy + (unit * f) / 4);
            ctx.lineTo(hx + ratio * unit - 2, hy + (unit * f) / 4);
            ctx.stroke();
          }

          // Interlocking vertical plank in rotated frame
          const vx = (i - 1 + k * 2 * ratio + ratio) * unit;
          const vy = (i - ratio + 1) * unit;
          const vTone = (rng() - 0.5) * 30;
          ctx.fillStyle = rgbCss(br + vTone, bg + vTone * 0.86, bb + vTone * 0.68);
          ctx.fillRect(vx + 0.7, vy + 0.7, unit - 1.4, ratio * unit - 1.4);
          ctx.strokeStyle = rgbCss(br * 0.56, bg * 0.52, bb * 0.46, 0.62);
          ctx.strokeRect(vx + 0.5, vy + 0.5, unit - 1, ratio * unit - 1);
          ctx.strokeStyle = rgbCss(br + vTone - 18, bg + vTone - 15, bb + vTone - 11, 0.24);
          for (let f = 1; f <= 3; f++) {
            ctx.beginPath();
            ctx.moveTo(vx + (unit * f) / 4, vy + 2);
            ctx.lineTo(vx + (unit * f) / 4, vy + ratio * unit - 2);
            ctx.stroke();
          }
        }
      }
      ctx.restore();

      const imgData = ctx.getImageData(0, 0, size, size).data;
      for (let i = 0; i < size * size; i++) {
        const lum = (imgData[i * 4] * 0.3 + imgData[i * 4 + 1] * 0.59 + imgData[i * 4 + 2] * 0.11) / 255;
        heights[i] = Math.min(1, Math.max(0.18, lum));
        rough[i] = 0.46 + (1 - lum) * 0.32;
      }
    } else if (pat === 'plank_wood') {
      const rows = 6;
      const rowH = size / rows;
      for (let rIdx = 0; rIdx < rows; rIdx++) {
        const y0 = rIdx * rowH;
        const offset = (rIdx % 3) * 74;
        for (let seg = -1; seg < 3; seg++) {
          const x0 = offset + seg * 128;
          const tone = (rng() - 0.5) * 24;
          ctx.fillStyle = rgbCss(br + tone, bg + tone * 0.85, bb + tone * 0.7);
          ctx.fillRect(x0 + 1, y0 + 1, 126, rowH - 2);
          ctx.strokeStyle = rgbCss(br * 0.55, bg * 0.52, bb * 0.48, 0.5);
          ctx.strokeRect(x0 + 0.5, y0 + 0.5, 127, rowH - 1);
          for (let f = 1; f < 6; f++) {
            ctx.strokeStyle = rgbCss(br + tone - 15, bg + tone - 13, bb + tone - 10, 0.2);
            ctx.beginPath();
            ctx.moveTo(x0 + 2, y0 + (rowH * f) / 6);
            ctx.lineTo(x0 + 126, y0 + (rowH * f) / 6);
            ctx.stroke();
          }
        }
      }
      for (let y = 0; y < size; y++) {
        const ly = y % rowH;
        for (let x = 0; x < size; x++) {
          const seam = ly < 2 || ly > rowH - 2;
          heights[y * size + x] = seam ? 0.28 : 0.76 + Math.sin(y * 0.8) * 0.05;
          rough[y * size + x] = seam ? 0.9 : 0.54 + Math.cos(x * 0.1) * 0.05;
        }
      }
    } else if (pat === 'carpet') {
      const img = ctx.getImageData(0, 0, size, size);
      for (let y = 0; y < size; y++) {
        for (let x = 0; x < size; x++) {
          const weave = ((x >> 1) + (y >> 1)) & 1 ? 7 : -7;
          const n = (rng() - 0.5) * 18 + weave;
          const idx = (y * size + x) * 4;
          img.data[idx] = clampByte(br + n);
          img.data[idx + 1] = clampByte(bg + n * 0.95);
          img.data[idx + 2] = clampByte(bb + n);
          img.data[idx + 3] = 255;
          heights[y * size + x] = 0.5 + n * 0.015;
          rough[y * size + x] = 0.92 + (rng() - 0.5) * 0.08;
        }
      }
      ctx.putImageData(img, 0, 0);
    } else if (pat === 'lunar_slate') {
      // Aerospace basalt & metallic deck panels with chamfered seams and subtle crater dust
      const grid = 4;
      const cell = size / grid;
      for (let gy = 0; gy < grid; gy++) {
        for (let gx = 0; gx < grid; gx++) {
          const tone = (rng() - 0.5) * 16;
          const x0 = gx * cell;
          const y0 = gy * cell;
          ctx.fillStyle = rgbCss(br + tone, bg + tone, bb + tone * 1.1);
          ctx.fillRect(x0 + 2, y0 + 2, cell - 4, cell - 4);
          ctx.strokeStyle = rgbCss(br * 0.52, bg * 0.55, bb * 0.62, 0.85);
          ctx.lineWidth = 2;
          ctx.strokeRect(x0 + 1, y0 + 1, cell - 2, cell - 2);
          // Corner Deck Bolts
          ctx.fillStyle = rgbCss(br + 28, bg + 30, bb + 36, 0.7);
          for (const bx of [x0 + 7, x0 + cell - 9]) {
            for (const by of [y0 + 7, y0 + cell - 9]) {
              ctx.fillRect(bx, by, 2.5, 2.5);
            }
          }
        }
      }
      for (let y = 0; y < size; y++) {
        const ly = y % cell;
        for (let x = 0; x < size; x++) {
          const lx = x % cell;
          const seam = lx < 3 || ly < 3 || lx > cell - 3 || ly > cell - 3;
          const speck = (rng() - 0.5) * 0.08;
          heights[y * size + x] = seam ? 0.22 : 0.78 + speck;
          rough[y * size + x] = seam ? 0.88 : 0.64 + speck;
        }
      }
    } else {
      // tile or concrete
      const isTile = pat === 'tile';
      const cell = isTile ? 64 : 256;
      const img = ctx.getImageData(0, 0, size, size);
      for (let y = 0; y < size; y++) {
        for (let x = 0; x < size; x++) {
          const seam = isTile && (x % cell < 3 || y % cell < 3);
          const mottling = Math.sin(x * 0.07) * Math.cos(y * 0.07) * 8 + (rng() - 0.5) * 10;
          const idx = (y * size + x) * 4;
          if (seam) {
            img.data[idx] = clampByte(br * 0.72);
            img.data[idx + 1] = clampByte(bg * 0.72);
            img.data[idx + 2] = clampByte(bb * 0.72);
          } else {
            img.data[idx] = clampByte(br + mottling);
            img.data[idx + 1] = clampByte(bg + mottling);
            img.data[idx + 2] = clampByte(bb + mottling);
          }
          img.data[idx + 3] = 255;
          heights[y * size + x] = seam ? 0.25 : 0.76 + mottling * 0.008;
          rough[y * size + x] = seam ? 0.92 : isTile ? 0.36 : 0.78;
        }
      }
      ctx.putImageData(img, 0, 0);
    }

    if (style === 'cartoon') {
      // Bold hand-inked gouache cel-illustration floor cue
      ctx.fillStyle = rgbCss(Math.min(255, br * 1.08 + 10), Math.min(255, bg * 1.06 + 8), Math.min(255, bb * 1.04 + 6));
      ctx.fillRect(0, 0, size, size);
      const bands = 4;
      const bandH = size / bands;
      for (let bIdx = 0; bIdx < bands; bIdx++) {
        const y0 = bIdx * bandH;
        const shift = (bIdx % 2) * 128;
        const tone = (bIdx % 2 === 0 ? 1 : -1) * 12;
        ctx.fillStyle = rgbCss(br + tone + 10, bg + tone + 8, bb + tone + 5);
        ctx.fillRect(0, y0 + 2, size, bandH - 4);
        ctx.strokeStyle = '#261d24';
        ctx.lineWidth = 3;
        ctx.beginPath();
        ctx.moveTo(0, y0);
        ctx.lineTo(size, y0);
        ctx.moveTo(shift + 64, y0);
        ctx.lineTo(shift + 64, y0 + bandH);
        ctx.stroke();
      }
      heights.fill(0.5);
      rough.fill(0.75);
    } else if (style === 'lowpoly') {
      // Crisp geometric triangulated paper-craft floor facets
      const cells = 4;
      const cSize = size / cells;
      for (let gy = 0; gy < cells; gy++) {
        for (let gx = 0; gx < cells; gx++) {
          const x0 = gx * cSize;
          const y0 = gy * cSize;
          const t1 = ((gx * 5 + gy * 3) % 5 - 2) * 11;
          const t2 = -t1 * 0.85;
          ctx.fillStyle = rgbCss(br + t1, bg + t1, bb + t1);
          ctx.beginPath();
          ctx.moveTo(x0, y0);
          ctx.lineTo(x0 + cSize, y0);
          ctx.lineTo(x0, y0 + cSize);
          ctx.closePath();
          ctx.fill();

          ctx.fillStyle = rgbCss(br + t2, bg + t2, bb + t2);
          ctx.beginPath();
          ctx.moveTo(x0 + cSize, y0);
          ctx.lineTo(x0 + cSize, y0 + cSize);
          ctx.lineTo(x0, y0 + cSize);
          ctx.closePath();
          ctx.fill();

          ctx.strokeStyle = 'rgba(25, 30, 42, 0.28)';
          ctx.lineWidth = 1.5;
          ctx.strokeRect(x0, y0, cSize, cSize);
        }
      }
      heights.fill(0.5);
      rough.fill(0.8);
    }

    const map = new THREE.CanvasTexture(canvas);
    map.colorSpace = THREE.SRGBColorSpace;
    map.wrapS = map.wrapT = THREE.RepeatWrapping;
    map.anisotropy = 4;
    const normalMap = heightToNormalTexture(
      heights,
      size,
      size,
      style === 'realistic' ? (pat === 'carpet' ? 1.8 : 2.6) : 0.15,
    );
    const roughnessMap = scalarToRoughnessTexture(rough, size, size);
    const set = { map, normalMap, roughnessMap };
    this.pbrSets.set(key, set);
    return set;
  }

  getWallSet(materialId: string, baseColor: string, style: RoomStyle = 'realistic'): PbrTextureSet {
    const isLunar = materialId.toLowerCase().includes('lunar') || materialId.toLowerCase().includes('hull');
    const key = `wall:${isLunar ? 'hull' : 'plaster'}:${baseColor.toLowerCase()}:${style}`;
    const cached = this.pbrSets.get(key);
    if (cached) return cached;

    const size = 256;
    const canvas = document.createElement('canvas');
    canvas.width = size;
    canvas.height = size;
    const ctx = canvas.getContext('2d')!;
    const [br, bg, bb] = hexToRgb(baseColor);
    const heights = new Float32Array(size * size).fill(0.5);
    const rough = new Float32Array(size * size).fill(0.86);
    const rng = mulberry32(br * 73 + bg * 37 + bb * 19 + (isLunar ? 500 : 11));

    const img = ctx.getImageData(0, 0, size, size);
    for (let y = 0; y < size; y++) {
      for (let x = 0; x < size; x++) {
        const idx = (y * size + x) * 4;
        if (isLunar) {
          const panelSeam = x % 128 < 2 || y % 128 < 2;
          const n = (rng() - 0.5) * 8;
          img.data[idx] = clampByte((panelSeam ? br * 0.68 : br) + n);
          img.data[idx + 1] = clampByte((panelSeam ? bg * 0.68 : bg) + n);
          img.data[idx + 2] = clampByte((panelSeam ? bb * 0.72 : bb) + n);
          img.data[idx + 3] = 255;
          heights[y * size + x] = panelSeam ? 0.24 : 0.75 + n * 0.008;
          rough[y * size + x] = panelSeam ? 0.85 : 0.58 + (rng() - 0.5) * 0.06;
        } else {
          // Architectural matte plaster with gentle trowel wash and micro-grain
          const wash = Math.sin(x * 0.045) * Math.cos(y * 0.05) * 4.5 + (rng() - 0.5) * 6.5;
          img.data[idx] = clampByte(br + wash);
          img.data[idx + 1] = clampByte(bg + wash);
          img.data[idx + 2] = clampByte(bb + wash);
          img.data[idx + 3] = 255;
          heights[y * size + x] = 0.5 + wash * 0.015;
          rough[y * size + x] = 0.86 + (rng() - 0.5) * 0.06;
        }
      }
    }
    ctx.putImageData(img, 0, 0);
    if (style === 'cartoon' && isLunar) {
      ctx.strokeStyle = '#1b1622';
      ctx.lineWidth = 3;
      ctx.strokeRect(2, 2, 124, 124);
      ctx.strokeRect(130, 2, 124, 124);
      ctx.strokeRect(2, 130, 124, 124);
      ctx.strokeRect(130, 130, 124, 124);
    } else if (style === 'lowpoly') {
      // Subtle geometric hull/wall facet diagonals
      ctx.strokeStyle = isLunar ? 'rgba(180, 205, 255, 0.14)' : 'rgba(40, 35, 30, 0.07)';
      ctx.lineWidth = 1.5;
      ctx.beginPath();
      ctx.moveTo(0, 0);
      ctx.lineTo(size, size);
      ctx.moveTo(size, 0);
      ctx.lineTo(0, size);
      ctx.stroke();
    }

    const map = new THREE.CanvasTexture(canvas);
    map.colorSpace = THREE.SRGBColorSpace;
    map.wrapS = map.wrapT = THREE.RepeatWrapping;
    map.anisotropy = 4;
    const normalMap = heightToNormalTexture(
      heights,
      size,
      size,
      style === 'realistic' ? (isLunar ? 2.1 : 1.15) : 0.1,
    );
    const roughnessMap = scalarToRoughnessTexture(rough, size, size);
    const set = { map, normalMap, roughnessMap };
    this.pbrSets.set(key, set);
    return set;
  }

  getBackdropTexture(
    backdrop: NonNullable<RoomOpening['backdrop']> | undefined,
    style: RoomStyle,
  ): THREE.CanvasTexture {
    const kind = backdrop ?? 'day_garden';
    const key = `backdrop:${kind}:${style}`;
    const existing = this.singleTextures.get(key) as THREE.CanvasTexture | undefined;
    if (existing) return existing;

    const W = 1024;
    const H = 640;
    const canvas = document.createElement('canvas');
    canvas.width = W;
    canvas.height = H;
    const ctx = canvas.getContext('2d')!;
    const rng = mulberry32(kind.length * 4099 + 137);

    if (kind === 'earth_lunar') {
      // Deep lunar space sky, crisp stars, luminous blue Earth with cloud bands, and cratered lunar horizon
      const sky = ctx.createLinearGradient(0, 0, 0, H);
      sky.addColorStop(0, '#04070f');
      sky.addColorStop(0.66, '#091124');
      sky.addColorStop(1, '#182238');
      ctx.fillStyle = sky;
      ctx.fillRect(0, 0, W, H);

      // Starfield
      for (let i = 0; i < 220; i++) {
        const sx = rng() * W;
        const sy = rng() * H * 0.68;
        const sr = 0.7 + rng() * 1.6;
        ctx.fillStyle = `rgba(235, 245, 255, ${(0.35 + rng() * 0.65).toFixed(2)})`;
        ctx.beginPath();
        ctx.arc(sx, sy, sr, 0, Math.PI * 2);
        ctx.fill();
      }

      // Earth globe in upper-center sky
      const ex = W * 0.54;
      const ey = H * 0.32;
      const er = 122;
      const halo = ctx.createRadialGradient(ex, ey, er * 0.85, ex, ey, er * 1.38);
      halo.addColorStop(0, 'rgba(96, 185, 255, 0.45)');
      halo.addColorStop(1, 'rgba(40, 110, 220, 0.0)');
      ctx.fillStyle = halo;
      ctx.beginPath();
      ctx.arc(ex, ey, er * 1.38, 0, Math.PI * 2);
      ctx.fill();

      ctx.save();
      ctx.beginPath();
      ctx.arc(ex, ey, er, 0, Math.PI * 2);
      ctx.clip();
      const ocean = ctx.createRadialGradient(ex - 36, ey - 36, 18, ex, ey, er);
      ocean.addColorStop(0, '#5ec2ff');
      ocean.addColorStop(0.55, '#1d6fd6');
      ocean.addColorStop(1, '#092352');
      ctx.fillStyle = ocean;
      ctx.fillRect(ex - er, ey - er, er * 2, er * 2);

      // Stylized landmasses & cloud swirls
      ctx.fillStyle = '#4ea874';
      for (const [dx, dy, rx, ry, rot] of [
        [-28, -22, 46, 26, 0.3],
        [24, 18, 38, 28, -0.4],
        [-10, 44, 30, 16, 0.1],
      ]) {
        ctx.beginPath();
        ctx.ellipse(ex + dx, ey + dy, rx, ry, rot, 0, Math.PI * 2);
        ctx.fill();
      }
      ctx.fillStyle = 'rgba(255, 255, 255, 0.72)';
      for (let c = 0; c < 7; c++) {
        ctx.beginPath();
        ctx.ellipse(
          ex - 55 + c * 20,
          ey - 65 + c * 21,
          52,
          9 + (c % 3) * 4,
          -0.22,
          0,
          Math.PI * 2,
        );
        ctx.fill();
      }
      // Terminator shadow
      const term = ctx.createLinearGradient(ex - er, ey - er, ex + er, ey + er);
      term.addColorStop(0, 'rgba(255,255,255,0.08)');
      term.addColorStop(0.62, 'rgba(6,12,28,0.05)');
      term.addColorStop(1, 'rgba(3,6,16,0.78)');
      ctx.fillStyle = term;
      ctx.fillRect(ex - er, ey - er, er * 2, er * 2);
      ctx.restore();

      // Sunlit lunar mountain ridge & cratered regolith foreground
      ctx.fillStyle = '#4b5468';
      ctx.beginPath();
      ctx.moveTo(0, H);
      ctx.lineTo(0, H * 0.68);
      const peaks = [0, 0.14, 0.28, 0.44, 0.62, 0.79, 0.91, 1.0];
      const heightsY = [0.68, 0.59, 0.65, 0.56, 0.64, 0.58, 0.63, 0.67];
      for (let i = 0; i < peaks.length; i++) {
        ctx.lineTo(peaks[i] * W, heightsY[i] * H);
      }
      ctx.lineTo(W, H);
      ctx.closePath();
      ctx.fill();

      const regolith = ctx.createLinearGradient(0, H * 0.66, 0, H);
      regolith.addColorStop(0, '#727c92');
      regolith.addColorStop(1, '#3d4558');
      ctx.fillStyle = regolith;
      ctx.fillRect(0, H * 0.72, W, H * 0.28);

      for (let c = 0; c < 9; c++) {
        const cx = 70 + c * 108 + (rng() - 0.5) * 36;
        const cy = H * (0.77 + rng() * 0.17);
        const cr = 16 + rng() * 28;
        ctx.fillStyle = 'rgba(32, 38, 52, 0.55)';
        ctx.beginPath();
        ctx.ellipse(cx, cy, cr, cr * 0.36, 0, 0, Math.PI * 2);
        ctx.fill();
        ctx.strokeStyle = 'rgba(175, 190, 218, 0.4)';
        ctx.lineWidth = 2;
        ctx.stroke();
      }
    } else if (kind === 'evening_city') {
      // Warm amber sunset horizon into deep twilight blue with illuminated city skyline
      const sky = ctx.createLinearGradient(0, 0, 0, H * 0.78);
      sky.addColorStop(0, '#182442');
      sky.addColorStop(0.45, '#3b4872');
      sky.addColorStop(0.78, '#c97b58');
      sky.addColorStop(1, '#f4b87a');
      ctx.fillStyle = sky;
      ctx.fillRect(0, 0, W, H);

      // Soft dusk clouds
      for (let i = 0; i < 9; i++) {
        ctx.fillStyle = `rgba(255, 196, 146, ${(0.12 + rng() * 0.12).toFixed(2)})`;
        ctx.beginPath();
        ctx.ellipse(110 + i * 115, H * (0.34 + (i % 3) * 0.08), 110, 22, 0, 0, Math.PI * 2);
        ctx.fill();
      }

      // Layered city buildings + warm apartment windows
      for (let layer = 0; layer < 2; layer++) {
        const baseColor = layer === 0 ? '#2b334f' : '#192036';
        const count = layer === 0 ? 18 : 14;
        for (let i = 0; i < count; i++) {
          const bw = W / count + 14;
          const bx = i * (W / count) - 6;
          const bh = (layer === 0 ? 150 : 115) + rng() * (layer === 0 ? 140 : 120);
          const by = H - bh;
          ctx.fillStyle = baseColor;
          ctx.fillRect(bx, by, bw - 4, bh);

          // Lit evening windows
          const cols = Math.max(2, Math.floor((bw - 14) / 13));
          const rows = Math.max(3, Math.floor((bh - 20) / 16));
          for (let r = 0; r < rows; r++) {
            for (let c = 0; c < cols; c++) {
              if (rng() > 0.42) {
                ctx.fillStyle = rng() > 0.25 ? '#ffdca2' : '#ffae68';
                ctx.fillRect(bx + 7 + c * 13, by + 10 + r * 15, 7, 9);
              }
            }
          }
        }
      }
    } else if (kind === 'courtyard') {
      // Soft daylight hotel courtyard facade + foliage (matches cozy bedroom window view)
      const sky = ctx.createLinearGradient(0, 0, 0, H);
      sky.addColorStop(0, '#dfe9f2');
      sky.addColorStop(0.35, '#f4efe6');
      sky.addColorStop(1, '#d9cfc2');
      ctx.fillStyle = sky;
      ctx.fillRect(0, 0, W, H);

      // Opposite limestone courtyard building facade
      ctx.fillStyle = '#e7dfd2';
      ctx.fillRect(60, H * 0.18, W - 120, H * 0.78);
      ctx.fillStyle = '#d5cab9';
      ctx.fillRect(60, H * 0.18, W - 120, 16);
      ctx.fillRect(60, H * 0.48, W - 120, 10);

      for (let row = 0; row < 3; row++) {
        for (let col = 0; col < 5; col++) {
          const wx = 128 + col * 168;
          const wy = H * 0.24 + row * 145;
          ctx.fillStyle = '#9aa8b4';
          ctx.fillRect(wx, wy, 74, 102);
          ctx.strokeStyle = '#f8f5ef';
          ctx.lineWidth = 4;
          ctx.strokeRect(wx, wy, 74, 102);
          ctx.beginPath();
          ctx.moveTo(wx + 37, wy);
          ctx.lineTo(wx + 37, wy + 102);
          ctx.moveTo(wx, wy + 51);
          ctx.lineTo(wx + 74, wy + 51);
          ctx.stroke();
        }
      }

      // Courtyard tree canopy along bottom
      for (let i = 0; i < 14; i++) {
        ctx.fillStyle = i % 2 === 0 ? '#5f7d58' : '#739166';
        ctx.beginPath();
        ctx.arc(60 + i * 74, H * 0.9 + (i % 3) * 14, 58, 0, Math.PI * 2);
        ctx.fill();
      }
    } else {
      // day_garden or twilight_trees
      const dusk = kind === 'twilight_trees';
      const sky = ctx.createLinearGradient(0, 0, 0, H);
      sky.addColorStop(0, dusk ? '#2a355c' : '#78bde0');
      sky.addColorStop(0.65, dusk ? '#b67d8e' : '#cfe8f2');
      sky.addColorStop(1, dusk ? '#f2ba8c' : '#f7efd8');
      ctx.fillStyle = sky;
      ctx.fillRect(0, 0, W, H);

      ctx.fillStyle = dusk ? '#3c4a63' : '#8ab89f';
      ctx.beginPath();
      ctx.moveTo(0, H);
      for (let x = 0; x <= W; x += 64) {
        ctx.lineTo(x, H * 0.62 + Math.sin(x * 0.008) * 34);
      }
      ctx.lineTo(W, H);
      ctx.fill();

      for (let i = 0; i < 20; i++) {
        ctx.fillStyle = dusk
          ? i % 2 ? '#233146' : '#1b2638'
          : i % 2 ? '#5a8f58' : '#74a868';
        ctx.beginPath();
        ctx.arc(30 + i * 52, H * 0.8 + Math.cos(i * 1.3) * 24, 56, 0, Math.PI * 2);
        ctx.fill();
      }
    }

    // Style-specific backdrop detailing: cartoon hand-inked framing vs lowpoly crystal facets
    if (style === 'cartoon') {
      ctx.strokeStyle = 'rgba(34, 26, 36, 0.65)';
      ctx.lineWidth = 4;
      ctx.strokeRect(4, 4, W - 8, H - 8);
    } else if (style === 'lowpoly') {
      // Subtle geometric facet triangulation sheen overlay
      ctx.strokeStyle = 'rgba(255, 255, 255, 0.09)';
      ctx.lineWidth = 1.5;
      for (let gx = 0; gx < W; gx += 128) {
        for (let gy = 0; gy < H; gy += 128) {
          ctx.beginPath();
          ctx.moveTo(gx, gy);
          ctx.lineTo(gx + 128, gy + 128);
          ctx.moveTo(gx + 128, gy);
          ctx.lineTo(gx, gy + 128);
          ctx.stroke();
        }
      }
    }

    const tex = new THREE.CanvasTexture(canvas);
    tex.colorSpace = THREE.SRGBColorSpace;
    this.singleTextures.set(key, tex);
    return tex;
  }

  dispose(): void {
    for (const set of this.pbrSets.values()) {
      set.map.dispose();
      set.normalMap.dispose();
      set.roughnessMap.dispose();
    }
    this.pbrSets.clear();
    for (const tex of this.singleTextures.values()) {
      tex.dispose();
    }
    this.singleTextures.clear();
  }
}
