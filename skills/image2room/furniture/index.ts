import * as T from 'three';
import { RoundedBoxGeometry } from 'three/examples/jsm/geometries/RoundedBoxGeometry.js';
import { mergeGeometries } from 'three/examples/jsm/utils/BufferGeometryUtils.js';
import { stock } from './catalog.ts';
export { stock, groups, palette } from './catalog.ts';
export const cream = '#fff1d3',
  oak = '#c98852',
  dark = '#704330',
  gold = '#f7b943',
  ink = '#38343b',
  leaf = '#43836a',
  pink = '#e98870';
export const finish = new T.MeshStandardMaterial({ vertexColors: true, roughness: 0.82 });
const sphere = new T.SphereGeometry(1, 16, 12).toNonIndexed();
const round = new T.CylinderGeometry(1, 1, 1, 32).toNonIndexed();
const plain = new T.BoxGeometry().toNonIndexed();
export function kit() {
  const parts: T.BufferGeometry[] = [];
  function part(
    g: T.BufferGeometry,
    c: string,
    x: number,
    y: number,
    z: number,
    w: number,
    h: number,
    d: number,
    angle = 0,
    tilt = 0,
    turn = 0,
  ) {
    g.scale(w, h, d).rotateX(tilt).rotateZ(angle).rotateY(turn).translate(x, y, z);
    const color = new T.Color(c),
      n = g.getAttribute('position').count,
      arr = new Float32Array(n * 3);
    for (let i = 0; i < n; i++) color.toArray(arr, i * 3);
    g.setAttribute('color', new T.BufferAttribute(arr, 3));
    parts.push(g);
  }
  function b(
    c: string,
    x: number,
    y: number,
    z: number,
    w: number,
    h: number,
    d: number,
    r = 0,
    a = 0,
    t = 0,
    turn = 0,
  ) {
    if (r) part(new RoundedBoxGeometry(w, h, d, 2, r), c, x, y, z, 1, 1, 1, a, t, turn);
    else part(plain.clone(), c, x, y, z, w, h, d, a, t, turn);
  }
  function o(c: string, x: number, y: number, z: number, w: number, h = w, d = w, a = 0, t = 0, turn = 0) {
    part(sphere.clone(), c, x, y, z, w / 2, h / 2, d / 2, a, t, turn);
  }
  function l(c: string, x: number, y: number, z: number, w: number, h: number, d = w, a = 0, t = 0, q = 1) {
    part(
      q === 1 ? round.clone() : new T.CylinderGeometry(q, 1, 1, 32).toNonIndexed(),
      c,
      x,
      y,
      z,
      w / 2,
      h,
      d / 2,
      a,
      t,
    );
  }
  function done() {
    const geo = mergeGeometries(parts)!;
    const mesh = new T.Mesh(geo, finish);
    mesh.castShadow = mesh.receiveShadow = true;
    return mesh;
  }
  return { b, o, l, done };
}
// Units are metres. The local origin is on the floor, with +Y up and +Z forward.
// Each instance owns its geometry. The default material is shared by the catalog.
export function prop(k: number, c?: string) {
  if (!Number.isInteger(k) || !stock[k]) throw new RangeError('Unknown furniture index');
  c ??= stock[k].color;
  if (!/^#[0-9a-f]{6}$/i.test(c)) throw new TypeError('Expected a six-digit hex color');
  const { w, d, h } = stock[k],
    { b, o, l, done } = kit();
  const legs = (y: number, dx = w * 0.39, dz = d * 0.37) => {
    for (const i of [-1, 1])
      for (const j of [-1, 1]) l(dark, i * dx, y / 2, j * dz, 0.078, y, 0.078, i * 0.08, 0, 1.18);
  };
  function books(x: number, y: number, z: number, n: number) {
    for (let i = 0; i < n; i++) {
      const u = 0.19 + ((i * 7) % 5) * 0.024;
      b([leaf, cream, pink, gold, ink, '#75aaa9'][i % 6], x + 0.078 * i, y + u / 2, z, 0.073, u, 0.19, 0.008);
      b(cream, x + 0.078 * i, y + 0.05, z + 0.096, 0.06, 0.012, 0.006);
    }
  }
  function pot(x: number, y: number, z: number, s: number) {
    l(pink, x, y + 0.09 * s, z, 0.16 * s, 0.18 * s, 0.16 * s, 0, 0, 1.35);
    for (let i = -2; i <= 2; i++)
      o(
        i % 2 ? leaf : '#8fb153',
        x + i * 0.048 * s,
        y + (0.3 - Math.abs(i) * 0.023) * s,
        z,
        0.09 * s,
        0.27 * s,
        0.074 * s,
        -i * 0.56,
      );
  }
  if ([0, 1, 7].includes(k)) {
    legs(0.21);
    b(c, 0, 0.29, 0, w, 0.31, d, 0.11);
    b(c, 0, 0.63, -d * 0.37, w, 0.73, 0.25, 0.12, 0, -0.11);
    const n = k === 1 ? 1 : k === 7 ? 3 : 2,
      u = (w - 0.32) / n;
    for (let i = 0; i < n; i++) {
      const x = u * (i - (n - 1) / 2);
      b(c, x, 0.464, 0.066, u - 0.012, 0.17, d - 0.23, 0.08);
      b(c, x, 0.754, -0.22, u - 0.012, 0.51, 0.245, 0.115, 0, -0.19);
    }
    for (const i of [-1, 1]) {
      b(c, i * (w / 2 - 0.095), 0.51, 0.02, 0.19, 0.47, d - 0.06, 0.09);
      if (k !== 1 || i === 1) {
        b(
          i === 1 ? gold : cream,
          i * (w / 2 - 0.415),
          0.723,
          0.015,
          0.39,
          0.389,
          0.17,
          0.08,
          -i * 0.23,
          -0.26,
        );
        o(i === 1 ? cream : pink, i * (w / 2 - 0.415), 0.73, 0.106, 0.079, 0.079, 0.027);
      }
    }
  } else if (k === 5) {
    legs(0.27);
    b(oak, 0, 0.28, 0, w, 0.22, d, 0.04);
    b(c, 0, 0.63, -0.99, w, 0.74, 0.13, 0.063);
    b(cream, 0, 0.455, 0, w - 0.055, 0.25, d - 0.1, 0.109);
    for (const i of [-1, 1]) b(cream, i * 0.354, 0.64, -0.652, 0.66, 0.18, 0.39, 0.089);
    b(c, 0, 0.561, 0.27, w, 0.19, 1.48, 0.09);
    b(cream, 0, 0.661, -0.315, w, 0.048, 0.224, 0.022);
    for (let i = 0; i < 6; i++) b(gold, 0, 0.663, 0.52 + 0.076 * i, w, 0.012, 0.028);
  } else if (k < 10) {
    if (k === 8) {
      o(c, 0, 0.255, 0.02, 0.89, 0.52, 0.82);
      o(c, 0, 0.451, -0.17, 0.71, 0.56, 0.43, 0, -0.45);
      o(cream, 0, 0.59, -0.104, 0.17, 0.17, 0.16);
    } else if (k === 4) {
      l(c, 0, 0.23, 0, 0.446, 0.46, 0.446, 0, 0, 0.85);
      o(c, 0, 0.412, 0, 0.5, 0.117, 0.5);
      l(cream, 0, 0.35, 0, 0.436, 0.03);
    } else {
      legs(0.41);
      b(c, 0, 0.425, 0, w, 0.143, d, 0.063);
      if (k === 9) {
        for (let i = -2; i <= 2; i++) b(cream, 0.12 * i, 0.497, 0, 0.032, 0.006, 0.46);
      } else {
        for (const i of [-1, 1]) {
          b(oak, i * (w / 2 - 0.045), h * 0.64, -d * 0.38, 0.061, h * 0.73, 0.053, 0.023, 0, -0.12);
          if (k === 6) {
            b(oak, i * 0.32, 0.642, 0, 0.065, 0.076, 0.806, 0.03);
            b(oak, i * 0.32, 0.53, 0.301, 0.052, 0.312, 0.05);
            o(dark, i * 0.29, 0.068, 0, 0.084, 0.133, 0.95);
          }
        }
        b(c, 0, h - 0.099, -d * 0.421, w, 0.196, 0.08, 0.039, 0, -0.1);
        if (k === 6)
          for (let i = -3; i <= 3; i++) b(oak, 0.08 * i, 0.695, -0.373, 0.041, 0.51, 0.041, 0.019, 0, -0.13);
      }
    }
  } else if (k < 20) {
    if ([10, 12, 15, 16].includes(k)) {
      l(
        k === 15 ? c : oak,
        0,
        h * 0.46,
        0,
        w * (k === 15 ? 0.92 : 0.43),
        h * 0.92,
        d * (k === 15 ? 0.92 : 0.45),
        0,
        0,
        0.81,
      );
      l(c, 0, h - 0.047, 0, w, 0.088, d);
      l(cream, 0, h - 0.077, 0, w + 0.002, 0.013, d + 0.003);
    } else {
      legs(h - 0.05);
      b(c, 0, h - 0.05, 0, w, 0.096, d, 0.04);
    }
    if (k === 10 || k === 11 || k === 18) {
      for (let i = 0; i < 2; i++)
        b(i ? cream : leaf, -0.18, h + 0.026 + i * 0.045, 0, 0.308, 0.045, 0.21, 0.009, 0, 0, i * 0.26);
      l(pink, 0.22, h + 0.069, 0.02, 0.136, 0.135);
      l(dark, 0.22, h + 0.138, 0.02, 0.108, 0.004);
      o(pink, 0.283, h + 0.07, 0.02, 0.096, 0.085, 0.038);
    }
    if (k === 11 || k === 19) b(c, -0.478, h - 0.159, 0, 0.394, 0.165, 0.62, 0.022);
    if (k === 12 || k === 16) pot(0, h, 0, 1);
    if (k === 14) b(c, 0, 0.148, 0, w, 0.05, d, 0.018);
    if (k === 17) {
      l(oak, 0, 1.178, -0.208, 0.87, 0.075, 0.87, 0, Math.PI / 2);
      l('#b9d9df', 0, 1.178, -0.163, 0.75, 0.025, 0.75, 0, Math.PI / 2);
      pot(0.42, h, 0.04, 0.8);
    }
    if (k === 19) {
      b(ink, 0, 1.126, -0.176, 0.85, 0.503, 0.05, 0.024);
      b('#70afbd', 0, 1.128, -0.149, 0.8, 0.448, 0.009);
      b(ink, 0, 0.96, -0.178, 0.1, 0.358, 0.082);
      b(cream, 0, h + 0.026, 0.116, 0.524, 0.042, 0.19, 0.017);
    }
  } else if (k < 30) {
    const H = k === 23 ? 0.55 : k === 24 ? 0.68 : h;
    legs(0.16);
    if ([20, 26, 28, 29].includes(k)) {
      const n = k === 20 ? 4 : k === 29 ? 2 : 3;
      for (const i of [-1, 1]) b(c, i * (w / 2 - 0.04), (H + 0.112) / 2, 0, 0.08, H - 0.112, d, 0.018);
      if (k !== 26) b(dark, 0, (H + 0.11) / 2, -d / 2 + 0.02, w - 0.04, H - 0.11, 0.04);
      for (let j = 0; j <= n; j++) {
        const y = 0.16 + (j * (H - 0.2)) / n;
        b(c, 0, y, 0, w, 0.079, d, 0.018);
        if (j === n) break;
        if (k === 28) b(c, 0, y + 0.177, 0, 0.045, 0.37, d);
        if (k === 26) {
          pot(-0.244, y + 0.04, 0, 0.8);
          pot(0.24, y + 0.04, 0, 0.72);
        } else if (k === 29) {
          for (const i of [-1, 1]) o(j ? cream : oak, i * 0.21, y + 0.105, 0.02, 0.244, 0.12, 0.337);
        } else {
          books(-w / 2 + 0.14, y + 0.04, 0, j % 2 ? 4 : 6);
          if (j % 2) pot(0.27, y + 0.04, 0, 0.75);
          else b(j ? cream : gold, 0.3, y + 0.163, 0, 0.407, 0.238, 0.317, 0.026);
        }
      }
    } else {
      b(oak, 0, (H + 0.13) / 2, 0, w, H - 0.13, d, 0.03);
      const n = k === 25 || k === 27 ? 1 : k === 22 ? 2 : 3;
      for (let i = 0; i < n; i++) {
        const x = ((i - (n - 1) / 2) * w) / n;
        b(c, x, (H + 0.109) / 2, d / 2, w / n - 0.034, H - 0.208, 0.041, 0.016);
        o(gold, x, H * 0.59, d / 2 + 0.04, 0.068);
        if (k === 21)
          for (let j = -3; j <= 3; j++)
            b('#719366', x + j * 0.05, H * 0.54, d / 2 + 0.023, 0.014, 0.303, 0.01);
      }
      if (k === 23) {
        b(ink, 0, 1.128, 0, 1.546, 0.884, 0.082, 0.04);
        b('#425461', 0, 1.128, 0.041, 1.466, 0.804, 0.016);
        b(ink, 0, 0.653, 0, 0.43, 0.212, 0.061);
      }
      if (k === 24) {
        b(dark, 0, H + 0.084, 0, 0.83, 0.151, 0.477, 0.02);
        l(ink, 0, H + 0.168, 0, 0.427, 0.018);
        l(pink, 0, H + 0.18, 0, 0.14, 0.01);
        b(cream, 0.287, H + 0.187, 0, 0.028, 0.04, 0.349);
      }
      if (k === 21 || k === 25) pot(-w * 0.237, H, 0.01, 0.93);
      if (k === 21) {
        books(0.198, H, 0, 5);
        o(gold, -0.024, H + 0.156, 0, 0.235, 0.301, 0.235);
      }
    }
  } else if (k < 36) {
    if (k === 32) legs(1.38, 0.197, 0.197);
    else {
      l(dark, 0, 0.044, 0, w * 0.72, 0.083);
      l(k === 31 ? cream : oak, 0, h * 0.411, 0, k === 31 ? 0.176 : 0.046, h * 0.782);
    }
    if (k === 31) {
      o(c, 0, h - 0.19, 0, w, 0.38, w);
      l(cream, 0, h - 0.26, 0, w, 0.119);
    } else if (k === 35 || k === 33) {
      for (let i = 0; i < 3; i++) o(c, 0, h - 0.2 - i * 0.295, 0, 0.455, k === 33 ? 0.339 : 0.432, 0.455);
    } else {
      l(c, 0, h - 0.216, 0, w, 0.424, w, 0, 0, k === 34 ? 0.42 : 0.68);
      l(gold, 0, h - 0.42, 0, w + 0.006, 0.024);
      o(cream, 0, h - 0.39, 0, 0.224);
    }
  } else if (k < 44) {
    l(c, 0, h * 0.154, 0, w * 0.46, h * 0.308, w * 0.46, 0, 0, 1.27);
    l(c, 0, h * 0.296, 0, w * 0.62, 0.075);
    l(dark, 0, h * 0.339, 0, w * 0.562, 0.01);
    if (k === 37) {
      o(leaf, 0, 0.66, 0, 0.244, 0.658, 0.24);
      for (const i of [-1, 1]) {
        o(leaf, 0.173 * i, 0.6, 0.008, 0.136, 0.336, 0.14, -0.36 * i);
        o(pink, 0.21 * i, 0.76, 0.009, 0.11);
      }
    } else {
      l(dark, 0, h * 0.548, 0, 0.044, h * 0.45);
      for (let i = 0; i < 17; i++) {
        const a = i * 2.4,
          t = i / 17,
          r = (0.135 + 0.155 * Math.sin(t * 3)) * w;
        const x = r * Math.cos(a),
          z = r * Math.sin(a),
          y = h * (0.493 + 0.364 * t);
        const col = [leaf, '#74a454', '#38785d', '#96b85c'][i % 4];
        if (k === 40 || k === 42) {
          o(k === 42 ? '#a48bcc' : col, x, y, z, w * 0.38);
          if (k === 40 && i % 2) o('#ff8a1d', x * 1.36, y, z * 1.36, 0.14);
        } else if (k === 39) {
          l(leaf, x * 0.62, y / 2 + 0.104, z * 0.62, 0.014, y - 0.18);
          for (let j = 0; j < 6; j++)
            o(
              cream,
              x * 0.62 + 0.045 * Math.cos(j * 1.047),
              y,
              z * 0.62 + 0.045 * Math.sin(j * 1.047),
              0.059,
            );
          o(gold, x * 0.62, y + 0.015, z * 0.62, 0.061);
        } else
          o(
            col,
            x * 0.75,
            y,
            z * 0.75,
            w * (k === 38 ? 0.17 : 0.296),
            h * (k === 38 ? 0.44 : 0.36),
            0.062,
            k === 38 ? -0.32 : -0.91,
            0,
            -a,
          );
      }
    }
  } else {
    const roundRug = k === 45 || k === 48;
    if (roundRug) {
      if (k === 48)
        for (let j = 0; j < 9; j++)
          o(c, 0.601 * Math.sin(j * 0.698), 0.015, 0.601 * Math.cos(j * 0.698), 0.62, 0.029, 0.62);
      l(c, 0, 0.016, 0, k === 48 ? 1.2 : w, 0.023);
      for (let i = 0; i < 4; i++)
        l(
          i % 2 ? c : k === 48 ? gold : cream,
          0,
          0.028 + 0.001 * i,
          0,
          w * (k === 48 ? 0.44 : 0.87) - i * 0.086,
          0.002,
        );
    } else {
      b(c, 0, 0.014, 0, w, 0.024, d, 0.01);
      if (k === 49 || k === 46) {
        for (let i = 0; i < 8; i++)
          for (let j = 0; j < 6; j++)
            if ((i + j) % 2) b(cream, ((i - 3.5) * w) / 8, 0.027, ((j - 2.5) * d) / 6, w / 8, 0.003, d / 6);
      } else {
        for (const s of [-1, 1])
          for (const f of [0.09, 0.153]) {
            b(oak, 0, 0.027, s * (d / 2 - f), w - 2 * f, 0.002, 0.02);
            b(oak, s * (w / 2 - f), 0.027, 0, 0.02, 0.002, d - 2 * f);
          }
        for (let i = -2; i <= 2; i++)
          b('#e8b47c', i * w * 0.153, 0.028, 0, w * 0.103, 0.002, w * 0.103, 0, 0, 0, 0.785);
        for (const s of [-1, 1])
          for (let i = -13; i <= 13; i++) b(c, (s * w) / 2, 0.012, (i * d) / 28, 0.102, 0.01, 0.031);
      }
    }
  }
  const mesh = done();
  mesh.name = 'image2room-' + String(k).padStart(2, '0');
  mesh.geometry.computeBoundingBox();
  mesh.geometry.translate(0, -mesh.geometry.boundingBox!.min.y, 0);
  return mesh;
}
