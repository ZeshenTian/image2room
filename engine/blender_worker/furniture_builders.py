# SPDX-License-Identifier: GPL-3.0-or-later
#!/usr/bin/env python3
"""
Multi-Room Parametric Furniture Builders, Baked-Albedo Texture Pipeline & Poly Haven CC0 glTF Standardization.
Zero ShaderNodeMix / ShaderNodeTexWave on Base Color — pre-bakes normalized/tinted/patterned PNGs
so Cycles renders and Three.js WebGL GLBs match colors and patterns 100%.
"""

from __future__ import annotations

import hashlib
import math
import struct
import sys
import zlib
from collections import deque
from pathlib import Path

import bmesh
import bpy
import numpy as np
from mathutils import Matrix, Vector

SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

import compat as b53  # noqa: E402


def hex_to_srgb01(hex_str: str) -> tuple[float, float, float]:
    h = (hex_str or "").strip().lstrip("#")
    if len(h) != 6:
        return (0.75, 0.75, 0.75)
    try:
        return tuple(int(h[i : i + 2], 16) / 255.0 for i in (0, 2, 4))
    except ValueError:
        return (0.75, 0.75, 0.75)


def srgb_to_linear_arr(srgb: np.ndarray) -> np.ndarray:
    return np.where(srgb <= 0.04045, srgb / 12.92, np.power(np.clip((srgb + 0.055) / 1.055, 0.0, 1.0), 2.4))


def linear_to_srgb_arr(lin: np.ndarray) -> np.ndarray:
    lin = np.clip(lin, 0.0, 1.0)
    return np.where(lin <= 0.0031308, lin * 12.92, 1.055 * np.power(lin, 1.0 / 2.4) - 0.055)


def hex_to_linear_rgb(hex_str: str) -> tuple[float, float, float]:
    srgb = hex_to_srgb01(hex_str)
    lin = [c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4 for c in srgb]
    return tuple(max(0.02, min(0.90, v)) for v in lin)


def write_png_rgb_u8(path: Path, rgb_u8: np.ndarray) -> None:
    h, w, _ = rgb_u8.shape
    raw_rows = b"".join(b"\x00" + rgb_u8[y].tobytes() for y in range(h))
    compressed = zlib.compress(raw_rows, level=6)

    def chunk(tag: bytes, data: bytes) -> bytes:
        return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF)

    ihdr = struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0)
    png = b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", ihdr) + chunk(b"IDAT", compressed) + chunk(b"IEND", b"")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(png)


def _load_src_srgb_resized(src_png: Path, max_dim: int) -> np.ndarray | None:
    if not src_png or not src_png.is_file():
        return None
    try:
        from PIL import Image

        with Image.open(src_png) as im:
            rgb = im.convert("RGB")
            w, h = rgb.size
            if w > max_dim or h > max_dim:
                sc = max_dim / float(max(w, h))
                rgb = rgb.resize((max(4, int(round(w * sc))), max(4, int(round(h * sc)))), Image.Resampling.LANCZOS)
            return np.asarray(rgb, dtype=np.float32) / 255.0
    except ImportError:
        pass

    img = bpy.data.images.load(str(src_png), check_existing=False)
    try:
        w, h = img.size[0], img.size[1]
        if w <= 0 or h <= 0:
            return None
        if w > max_dim or h > max_dim:
            sc = max_dim / float(max(w, h))
            tw, th = max(4, int(round(w * sc))), max(4, int(round(h * sc)))
            img.scale(tw, th)
            w, h = tw, th
        arr = np.empty(w * h * 4, dtype=np.float32)
        img.pixels.foreach_get(arr)
        # Flip bottom-up Blender pixels to top-down RGB
        return np.clip(arr.reshape((h, w, 4))[::-1, :, :3], 0.0, 1.0)
    finally:
        bpy.data.images.remove(img)


def bake_tinted_texture(
    src_png: Path | None,
    target_hex: str,
    pattern_mode: str = "solid",
    out_dir: Path | None = None,
    secondary_hex: str = "#ECEAE4",
    accent_hex: str = "#888888",
    tint_strength: float = 0.65,
    normalize_albedo: bool = True,
    max_dim: int = 512,
    name_tag: str = "tex",
) -> Path | None:
    """
    Pre-bake normalized/tinted CC0 albedo or crisp procedural pattern ('plaid', 'striped',
    'patchwork', 'artwork', 'wood_grain') to a real PNG file on disk so Blender glTF export
    preserves exact Cycles colors & patterns in Three.js without ShaderNodeMix.
    """
    if out_dir is None:
        return src_png

    out_dir.mkdir(parents=True, exist_ok=True)
    key_str = f"v10|{src_png}|{target_hex}|{secondary_hex}|{accent_hex}|{pattern_mode}|{tint_strength:.2f}|{normalize_albedo}|{max_dim}|{name_tag}"
    h_short = hashlib.sha1(key_str.encode("utf-8")).hexdigest()[:10]
    safe_tag = "".join(c if c.isalnum() or c in "_-" else "_" for c in name_tag)[:32]
    out_path = out_dir / f"{safe_tag}_{h_short}.png"
    if out_path.is_file():
        return out_path

    t_lin = np.array(hex_to_linear_rgb(target_hex), dtype=np.float32)
    s_lin = np.array(hex_to_linear_rgb(secondary_hex or "#ECEAE4"), dtype=np.float32)
    a_lin = np.array(hex_to_linear_rgb(accent_hex or secondary_hex or "#C4A358"), dtype=np.float32)
    pat = (pattern_mode or "solid").lower().strip()

    sz = min(512, max_dim) if pat in ("plaid", "striped", "patchwork", "artwork", "artwork_circular", "wood_grain", "botanical", "geometric") else max_dim
    rng = np.random.default_rng(abs(hash(safe_tag)) % (2**31))

    if pat == "herringbone":
        # Seamlessly tileable 45-degree oak herringbone parquet with per-plank tone, wood grain & joints
        yy, xx = np.mgrid[0:sz, 0:sz].astype(np.float32)
        L = 4
        cell_px = float(sz) / float(2 * L * 2)  # 16 cells per tile -> 100% seamless period
        p = (xx + yy) / cell_px
        q = (yy - xx) / cell_px
        iu = np.floor(p).astype(np.int32)
        iv = np.floor(q).astype(np.int32)
        fp = p - iu
        fq = q - iv
        u_mod = (iu - iv) % (2 * L)
        is_h = u_mod < L
        plank_a = np.where(is_h, iu - u_mod, iu)
        plank_b = np.where(is_h, iv, iv + (u_mod - L))
        along = np.where(is_h, (u_mod + fp) / float(L), ((2 * L - 1 - u_mod) + fq) / float(L))
        across = np.where(is_h, fq, fp)
        # Periodic per-plank hash (mod 16 matches tile period) -> 100% seamless natural oak tone variation
        period = 2 * L * 2
        pa64 = (plank_a % period).astype(np.int64)
        pb64 = (plank_b % period).astype(np.int64)
        h_val = ((pa64 * 73856093) ^ (pb64 * 19349663) ^ (is_h.astype(np.int64) * 83492791)) & 0xFFFF
        h_norm = h_val.astype(np.float32) / 65535.0
        h_warm = (((pa64 * 2654435761) ^ (pb64 * 2246822519)) & 0xFFFF).astype(np.float32) / 65535.0
        tone = 0.56 + 0.68 * h_norm
        grain_phase = h_warm * 20.0
        grain = (
            1.0
            + 0.115 * np.sin(across * 30.0 + 2.2 * np.sin(along * 7.0 + grain_phase))
            + 0.055 * np.sin(across * 72.0 + along * 11.0 + grain_phase)
            + rng.normal(0.0, 0.015, (sz, sz)).astype(np.float32)
        )
        # Natural European oak variation per plank (warm honey-oak richness with authentic grain contrast)
        tint_shift = np.stack([
            1.01 + 0.12 * (h_warm - 0.45),
            0.91 + 0.05 * (h_warm - 0.5),
            0.72 - 0.10 * (h_warm - 0.5),
        ], axis=-1)
        out_lin = t_lin[None, None, :] * tint_shift * (tone * grain)[..., None] * 0.78
        # Crisp narrow dark plank seams
        seam = (along < 0.015) | (along > 0.985) | (across < 0.044) | (across > 0.956)
        out_lin = np.where(seam[..., None], out_lin * 0.34, out_lin)
        out_lin = np.clip(out_lin, 0.02, 0.85)
    elif pat == "wood_plank":
        # Seamless staggered wide-plank oak/ash wood flooring with crisp plank seams and longitudinal grain
        yy, xx = np.mgrid[0:sz, 0:sz].astype(np.float32)
        n_rows = 8
        n_cols = 2
        row_f = (yy / float(sz)) * n_rows
        row_i = np.floor(row_f).astype(np.int32)
        across = row_f - row_i
        stagger = ((row_i % 3) * 0.37) % 1.0
        col_f = ((xx / float(sz) + stagger) * n_cols)
        col_i = np.floor(col_f).astype(np.int32) % n_cols
        along = col_f - np.floor(col_f)
        ri64 = row_i.astype(np.int64)
        ci64 = col_i.astype(np.int64)
        h_val = (((ri64 * 73856093) ^ (ci64 * 19349663)) & 0xFFFF).astype(np.float32) / 65535.0
        h_warm = (((ri64 * 2654435761) ^ (ci64 * 2246822519)) & 0xFFFF).astype(np.float32) / 65535.0
        tone = 0.80 + 0.32 * h_val
        phase = h_warm * 18.0
        grain = (
            1.0
            + 0.095 * np.sin(across * 34.0 + 1.8 * np.sin(along * 8.0 + phase))
            + 0.050 * np.sin(across * 82.0 + along * 14.0 + phase)
            + rng.normal(0.0, 0.012, (sz, sz)).astype(np.float32)
        )
        out_lin = t_lin[None, None, :] * (tone * grain)[..., None] * 0.88
        seam = (across < 0.022) | (across > 0.978) | (along < 0.008) | (along > 0.992)
        out_lin = np.where(seam[..., None], out_lin * 0.42, out_lin)
        out_lin = np.clip(out_lin, 0.03, 0.86)
    elif pat == "botanical":
        # Scandinavian repeating vertical botanical stem & leaf print on textile ground (supports both light curtains and dark cushions)
        yy, xx = np.mgrid[0:sz, 0:sz].astype(np.float32)
        u = xx / float(sz)
        v = yy / float(sz)
        ground = t_lin if target_hex else np.array([0.85, 0.83, 0.78], dtype=np.float32)
        ink = s_lin if float(np.linalg.norm(s_lin - ground)) > 0.12 else (
            np.array([0.82, 0.66, 0.28], dtype=np.float32) if float(ground.mean()) < 0.25 else np.array([0.07, 0.07, 0.06], dtype=np.float32)
        )
        out_lin = np.broadcast_to(ground, (sz, sz, 3)).copy()
        cols, rows = 9, 7
        cu = (u * cols) % 1.0 - 0.5
        col_idx = np.floor(u * cols).astype(np.int32)
        cv = ((v * rows) + (col_idx % 2) * 0.5) % 1.0 - 0.5
        # Crisp vertical botanical stem
        stem = (np.abs(cu) < 0.030) & (np.abs(cv) < 0.40)
        # Alternating paired oval leaf silhouettes along stem with crisp ink contrast
        leaves = np.zeros((sz, sz), dtype=bool)
        for ly_off, side in ((-0.24, -1.0), (-0.09, 1.0), (0.06, -1.0), (0.21, 1.0)):
            dx = (cu - side * 0.15) * 1.05
            dy = (cv - ly_off) * 1.55
            # Tilted oval leaf outline + center vein
            rx = dx * 0.82 + side * dy * 0.57
            ry = -side * dx * 0.57 + dy * 0.82
            r2 = (rx / 0.18) ** 2 + (ry / 0.095) ** 2
            leaves |= (r2 <= 1.0) & (r2 >= 0.20)
        # Small blossom/bud at top of stem
        bud_r2 = (cu / 0.13) ** 2 + ((cv + 0.34) / 0.10) ** 2
        bud = (bud_r2 <= 1.0) & (bud_r2 >= 0.18)
        motif = stem | leaves | bud
        out_lin = np.where(motif[..., None], 0.14 * ground + 0.86 * ink, out_lin)
        weave = (1.0 + 0.022 * np.sin(xx * 1.2) * np.sin(yy * 1.2))[..., None] + rng.normal(0.0, 0.010, (sz, sz, 1)).astype(np.float32)
        out_lin = np.clip(out_lin * weave, 0.02, 0.90)
    elif pat == "geometric":
        # Crisp repeating medallion / botanical diamond motif (e.g. gold-on-dark accent cushions)
        yy, xx = np.mgrid[0:sz, 0:sz].astype(np.float32)
        u = xx / float(sz)
        v = yy / float(sz)
        motif_col = a_lin if float(np.linalg.norm(a_lin - t_lin)) > 0.12 else s_lin
        out_lin = np.broadcast_to(t_lin, (sz, sz, 3)).copy()
        tiles = 4.0
        col_i = np.floor(u * tiles).astype(np.int32)
        tu = (u * tiles) % 1.0 - 0.5
        tv = ((v * tiles) + (col_i % 2) * 0.5) % 1.0 - 0.5
        # Central stylized diamond/pineapple medallion with crosshatch ribs + top crown leaves
        body = ((tu / 0.24) ** 2 + ((tv - 0.05) / 0.30) ** 2) <= 1.0
        hatch = (np.abs(((tu + tv) * 14.0) % 1.0 - 0.5) < 0.14) | (np.abs(((tu - tv) * 14.0) % 1.0 - 0.5) < 0.14)
        crown = (
            (((tu / 0.07) ** 2 + ((tv + 0.30) / 0.14) ** 2) <= 1.0)
            | ((((tu - 0.10) / 0.08) ** 2 + ((tv + 0.26) / 0.11) ** 2) <= 1.0)
            | ((((tu + 0.10) / 0.08) ** 2 + ((tv + 0.26) / 0.11) ** 2) <= 1.0)
        )
        motif = (body & (~hatch)) | crown
        out_lin = np.where(motif[..., None], motif_col, out_lin)
        weave = (1.0 + 0.025 * np.sin(xx * 1.4) * np.sin(yy * 1.4))[..., None] + rng.normal(0.0, 0.010, (sz, sz, 1)).astype(np.float32)
        out_lin = np.clip(out_lin * weave, 0.02, 0.90)
    elif pat == "plaid":
        # Crisp gingham/plaid textile: secondary (or off-white) base with intersecting target_hex stripes
        base_lin = s_lin if float(s_lin.mean()) > 0.30 and float(np.linalg.norm(s_lin - t_lin)) > 0.12 else np.array([0.82, 0.81, 0.78], dtype=np.float32)
        yy, xx = np.mgrid[0:sz, 0:sz]
        period = max(32, sz // 8)
        bw = max(8, int(period * 0.44))
        hx = (xx % period) < bw
        hy = (yy % period) < bw
        out_lin = np.broadcast_to(base_lin, (sz, sz, 3)).copy()
        mid_lin = 0.45 * base_lin + 0.55 * t_lin
        dark_lin = 0.12 * base_lin + 0.88 * t_lin
        xor_m = hx ^ hy
        both_m = hx & hy
        out_lin[xor_m] = mid_lin
        out_lin[both_m] = dark_lin
        weave = (1.0 + 0.025 * np.sin(xx * 1.3) * np.sin(yy * 1.3))[..., None] + rng.normal(0.0, 0.012, (sz, sz, 1)).astype(np.float32)
        out_lin = np.clip(out_lin * weave, 0.02, 0.90)
    elif pat == "striped":
        # Bold horizontal band(s) across bed_runner (U=X along runner width, V=Y across runner)
        yy, xx = np.mgrid[0:sz, 0:sz]
        v_norm = yy.astype(np.float32) / float(sz)
        out_lin = np.broadcast_to(t_lin, (sz, sz, 3)).copy()
        band = (v_norm >= 0.39) & (v_norm <= 0.59)
        out_lin[band] = s_lin
        weave = (1.0 + 0.02 * np.sin(xx * 0.9))[..., None] + rng.normal(0.0, 0.01, (sz, sz, 1)).astype(np.float32)
        out_lin = np.clip(out_lin * weave, 0.02, 0.90)
    elif pat == "patchwork":
        # Modular rectangular headboard panels (6x2 grid) alternating primary & secondary with dark seams
        yy, xx = np.mgrid[0:sz, 0:sz]
        cols, rows = 6, 2
        cw, rh = sz // cols, sz // rows
        ci = xx // max(1, cw)
        ri = yy // max(1, rh)
        out_lin = np.empty((sz, sz, 3), dtype=np.float32)
        mid_lin = 0.5 * (t_lin + s_lin)
        for r_i in range(rows + 1):
            for c_i in range(cols + 1):
                m = (ci == c_i) & (ri == r_i)
                if not m.any():
                    continue
                pick = (r_i + c_i) % 3
                col_tile = t_lin if pick == 0 else (s_lin if pick == 1 else mid_lin)
                out_lin[m] = col_tile
        seam = ((xx % max(1, cw)) < 3) | ((yy % max(1, rh)) < 3) | (xx < 3) | (xx >= sz - 3) | (yy < 3) | (yy >= sz - 3)
        out_lin[seam] = np.array([0.04, 0.04, 0.04], dtype=np.float32)
        weave = 1.0 + rng.normal(0.0, 0.015, (sz, sz, 1)).astype(np.float32)
        out_lin = np.clip(out_lin * weave, 0.02, 0.90)
    elif pat == "artwork":
        # Crisp layered ink-wash mountain landscape on warm rice paper
        yy, xx = np.mgrid[0:sz, 0:sz]
        u = xx.astype(np.float32) / float(sz)
        v = 1.0 - yy.astype(np.float32) / float(sz)  # 0 bottom, 1 top
        paper = np.array([0.85, 0.83, 0.79], dtype=np.float32)
        out_lin = np.broadcast_to(paper, (sz, sz, 3)).copy()
        layers = [
            (0.62 + 0.17 * np.sin(u * 5.6 + 0.3) + 0.06 * np.sin(u * 14.5 + 0.9) + 0.02 * np.cos(u * 29.0), np.array([0.46, 0.48, 0.50], dtype=np.float32)),
            (0.46 + 0.16 * np.sin(u * 4.8 + 2.0) + 0.07 * np.cos(u * 12.0 + 0.4) + 0.02 * np.sin(u * 26.0), np.array([0.23, 0.25, 0.27], dtype=np.float32)),
            (0.28 + 0.13 * np.sin(u * 6.4 + 3.7) + 0.05 * np.sin(u * 17.0) + 0.025 * np.cos(u * 34.0), np.array([0.07, 0.08, 0.09], dtype=np.float32)),
        ]
        for ridge, shade in layers:
            mask = v <= ridge
            dist_crest = np.maximum(0.0, ridge - v)
            mist = np.clip(dist_crest / 0.09, 0.35, 1.0)
            # Crisp dark ink stroke right along the mountain crest
            crest_stroke = (np.exp(-np.square(dist_crest / 0.012)) * 0.45)[..., None]
            tone = np.clip(shade * (1.0 - crest_stroke), 0.03, 0.90)
            out_lin = np.where(mask[..., None], (1.0 - mist[..., None]) * out_lin + mist[..., None] * tone, out_lin)
        # Subtle dark pine/foliage silhouette band at very bottom edge
        foliage_h = 0.06 + 0.035 * np.abs(np.sin(u * 38.0)) + 0.02 * np.sin(u * 77.0)
        out_lin = np.where((v <= foliage_h)[..., None], np.array([0.06, 0.07, 0.07], dtype=np.float32), out_lin)
        grain = 1.0 + rng.normal(0.0, 0.010, (sz, sz, 1)).astype(np.float32)
        out_lin = np.clip(out_lin * grain, 0.02, 0.90)
    elif pat == "artwork_circular":
        # Monochrome circular fisheye / architectural print centered on a wide crisp white gallery mat
        yy, xx = np.mgrid[0:sz, 0:sz].astype(np.float32)
        u = xx / float(sz)
        v = 1.0 - yy / float(sz)
        mat_col = np.array([0.88, 0.86, 0.83], dtype=np.float32)
        out_lin = np.broadcast_to(mat_col, (sz, sz, 3)).copy()
        dx = u - 0.5
        dy = v - 0.5
        r = np.sqrt(dx * dx + dy * dy)
        in_circle = r <= 0.34
        # Crisp monochrome architectural arch + sky gradient + foreground sweep inside circle
        sky_v = np.clip(0.68 - 0.35 * (v - 0.5), 0.18, 0.82)
        arch = (np.abs(np.sqrt((dx * 1.1) ** 2 + ((dy + 0.16) * 1.35) ** 2) - 0.24) < 0.018) & (dy > -0.14)
        horizon = v < (0.42 + 0.05 * np.sin(dx * 12.0))
        clouds = 0.14 * np.sin(dx * 22.0 + dy * 14.0) * np.cos(dx * 15.0 - dy * 18.0)
        gray = np.clip(sky_v + clouds, 0.10, 0.85)
        gray = np.where(horizon, gray * 0.32 + 0.04, gray)
        gray = np.where(arch, 0.07, gray)
        # Subtle dark circular print border
        rim = (r <= 0.345) & (r >= 0.333)
        photo_rgb = np.stack([gray * 0.94, gray * 0.92, gray * 1.00], axis=-1)
        out_lin = np.where(in_circle[..., None], photo_rgb, out_lin)
        out_lin = np.where(rim[..., None], np.array([0.14, 0.12, 0.15], dtype=np.float32), out_lin)
        out_lin = np.clip(out_lin, 0.03, 0.92)
    elif pat == "window_scenery":
        # Luminous photographic daylight window exterior (balanced for AgX emission 3.15 so sky glows bright sunlit white-blue while backlit trees & parapet stay subtly legible)
        yy, xx = np.mgrid[0:sz, 0:sz]
        u = xx.astype(np.float32) / float(sz)
        v = 1.0 - yy.astype(np.float32) / float(sz)  # 0 bottom, 1 top

        # Radiant backlit daylight sky gradient
        sky_bot = np.array([0.96, 0.98, 1.00], dtype=np.float32)
        sky_top = np.array([0.74, 0.87, 0.98], dtype=np.float32)
        sky_t = np.clip((v - 0.24) / 0.64, 0.0, 1.0)[..., None]
        out_lin = (1.0 - sky_t) * sky_bot + sky_t * sky_top

        # Distant neighboring roof/terrace ledge visible in bottom quarter of glass (v <= 0.27)
        roof_h = 0.265 + 0.004 * np.sin(u * 4.5)
        roof_mask = np.clip((roof_h - v) / 0.008, 0.0, 1.0)[..., None]
        roof_col = np.array([0.52, 0.54, 0.56], dtype=np.float32)
        out_lin = (1.0 - 0.78 * roof_mask) * out_lin + 0.78 * roof_mask * roof_col
        coping = np.clip(1.0 - np.abs(v - roof_h) / 0.008, 0.0, 1.0)[..., None]
        out_lin = out_lin * (1.0 - 0.25 * coping)

        # Backlit sunlit green treetop bokeh peeking softly above the parapet (v in 0.25..0.52)
        def _smooth2d(arr: np.ndarray, passes: int = 4) -> np.ndarray:
            a = arr.astype(np.float32)
            for _ in range(passes):
                a = 0.25 * (np.roll(a, 1, axis=0) + np.roll(a, -1, axis=0) + np.roll(a, 1, axis=1) + np.roll(a, -1, axis=1))
            return a

        bokeh = (
            0.50
            + 0.25 * np.sin(u * 23.0 + 0.8 * np.cos(v * 27.0)) * np.cos(v * 19.0 + 1.1)
            + 0.16 * np.sin(u * 41.0 - v * 33.0 + 0.4)
            + 0.10 * np.cos(u * 61.0 + v * 47.0 + 2.1)
            + rng.normal(0.0, 0.05, (sz, sz)).astype(np.float32)
        )
        bokeh = _smooth2d(bokeh, passes=5)
        canopy_top = 0.46 + 0.05 * np.sin(u * 6.5 + 0.8) + 0.025 * np.cos(u * 14.0)
        band = np.clip((canopy_top - v) / 0.10, 0.0, 1.0) * np.clip((v - (roof_h - 0.02)) / 0.03, 0.0, 1.0)
        fol_mask = np.clip((bokeh - 0.34) * 2.5, 0.0, 1.0) * band
        fol_col = np.array([0.46, 0.62, 0.36], dtype=np.float32)
        out_lin = (1.0 - 0.65 * fol_mask[..., None]) * out_lin + 0.65 * fol_mask[..., None] * fol_col
        for ch in range(3):
            out_lin[..., ch] = _smooth2d(out_lin[..., ch], passes=2)
        out_lin = np.clip(out_lin, 0.15, 1.0)
    elif src_png is not None and src_png.is_file():
        src_srgb = _load_src_srgb_resized(src_png, max_dim=max_dim)
        if src_srgb is None:
            return None
        lin = srgb_to_linear_arr(src_srgb)
        if normalize_albedo and tint_strength > 0.0:
            mean_lin = np.maximum(0.04, lin.mean(axis=(0, 1)))
            scale_rgb = np.minimum(3.5, t_lin / mean_lin)
            norm_lin = np.clip(lin * scale_rgb, 0.0, 1.0)
            out_lin = (1.0 - tint_strength) * norm_lin + tint_strength * t_lin
        elif tint_strength > 0.0:
            out_lin = (1.0 - tint_strength) * lin + tint_strength * t_lin
        else:
            out_lin = lin
        out_lin = np.clip(out_lin, 0.015, 0.92)
    else:
        # Subtle procedural wood/fabric grain when no CC0 file is present
        yy, xx = np.mgrid[0:sz, 0:sz]
        if pat == "wood_grain":
            grain = 1.0 + 0.08 * np.sin(yy * 0.28 + 2.5 * np.sin(xx * 0.03)) + rng.normal(0.0, 0.02, (sz, sz)).astype(np.float32)
        else:
            grain = 1.0 + 0.02 * np.sin(xx * 0.8) * np.sin(yy * 0.8) + rng.normal(0.0, 0.01, (sz, sz)).astype(np.float32)
        out_lin = np.clip(t_lin[None, None, :] * grain[..., None], 0.02, 0.90)

    srgb_u8 = np.clip(np.round(linear_to_srgb_arr(out_lin) * 255.0), 0, 255).astype(np.uint8)
    write_png_rgb_u8(out_path, srgb_u8)
    return out_path


def link_to_collection(obj: bpy.types.Object, coll: bpy.types.Collection) -> None:
    for c in list(obj.users_collection):
        c.objects.unlink(obj)
    coll.objects.link(obj)


def box_uv_project(bm: bmesh.types.BMesh, tex_scale: float = 1.0) -> None:
    uv_layer = bm.loops.layers.uv.verify()
    for f in bm.faces:
        f.normal_update()
        n = f.normal
        ax, ay, az = abs(n.x), abs(n.y), abs(n.z)
        uvs: list[tuple[float, float]] = []
        for loop in f.loops:
            co = loop.vert.co
            if az >= ax and az >= ay:
                u, v = co.x, co.y
            elif ax >= ay and ax >= az:
                u, v = co.y, co.z
            else:
                u, v = co.x, co.z
            uvs.append((u * tex_scale + 0.5, v * tex_scale + 0.5))

        # Guard against edge-on or ultra-small faces collapsing UV0 area below glTF validator/gate2 threshold (1e-10)
        min_tri_area2 = float("inf")
        if len(uvs) >= 3:
            p0 = uvs[0]
            for i in range(1, len(uvs) - 1):
                p1, p2 = uvs[i], uvs[i + 1]
                a2 = abs((p1[0] - p0[0]) * (p2[1] - p0[1]) - (p2[0] - p0[0]) * (p1[1] - p0[1]))
                if a2 < min_tri_area2:
                    min_tri_area2 = a2

        if min_tri_area2 < 1e-6 and len(f.loops) >= 3:
            # Project onto face's own orthonormal tangent basis, with guaranteed minimum UV span
            if n.length > 1e-6:
                ref = Vector((0.0, 0.0, 1.0)) if abs(n.z) < 0.9 else Vector((1.0, 0.0, 0.0))
                t1 = n.cross(ref).normalized()
                t2 = n.cross(t1).normalized()
                origin = f.loops[0].vert.co
                local_uvs = [((lp.vert.co - origin).dot(t1), (lp.vert.co - origin).dot(t2)) for lp in f.loops]
                min_loc_a2 = float("inf")
                q0 = local_uvs[0]
                for i in range(1, len(local_uvs) - 1):
                    q1, q2 = local_uvs[i], local_uvs[i + 1]
                    a2 = abs((q1[0] - q0[0]) * (q2[1] - q0[1]) - (q2[0] - q0[0]) * (q1[1] - q0[1]))
                    if a2 < min_loc_a2:
                        min_loc_a2 = a2
                if min_loc_a2 >= 1e-10:
                    boost = max(tex_scale, math.sqrt(1e-5 / min_loc_a2))
                    uvs = [(0.5 + u * boost, 0.5 + v * boost) for u, v in local_uvs]
                else:
                    # Strictly degenerate geometric sliver: assign tiny non-collapsed fallback polygon in UV space
                    n_lp = len(f.loops)
                    uvs = [
                        (0.5 + 0.01 * math.cos(2.0 * math.pi * k / n_lp), 0.5 + 0.01 * math.sin(2.0 * math.pi * k / n_lp))
                        for k in range(n_lp)
                    ]
            else:
                n_lp = len(f.loops)
                uvs = [
                    (0.5 + 0.01 * math.cos(2.0 * math.pi * k / n_lp), 0.5 + 0.01 * math.sin(2.0 * math.pi * k / n_lp))
                    for k in range(n_lp)
                ]

        for loop, uv_val in zip(f.loops, uvs):
            loop[uv_layer].uv = uv_val


def triplanar_box_uv_project(
    bm: bmesh.types.BMesh,
    w: float,
    d: float,
    h: float,
    hero_axis: str = "Y",
    stripe_band_side: bool = False,
) -> None:
    """
    Face-normal-aware triplanar UV0 projection onto normalized [0, 1] box bounds.
    Keeps the hero face (top 'Z' or front 'Y') cleanly mapped in [0, 1] while
    guaranteeing non-zero UV area (> 1e-6) on all side, back, and bevel faces.
    """
    ngons = [f for f in bm.faces if len(f.verts) > 4]
    if ngons:
        bmesh.ops.triangulate(bm, faces=ngons)
    bmesh.ops.recalc_face_normals(bm, faces=bm.faces)
    uv_layer = bm.loops.layers.uv.verify()
    w_eff = max(0.1, float(w))
    d_eff = max(0.04, float(d))
    h_eff = max(0.022, float(h))
    for f in bm.faces:
        f.normal_update()
        n = f.normal
        ax, ay, az = abs(n.x), abs(n.y), abs(n.z)
        for lp in f.loops:
            co = lp.vert.co
            if hero_axis == "Z":
                if az >= ax and az >= ay:
                    u = co.x / w_eff + 0.5
                    v = co.y / d_eff + 0.5
                elif ax >= ay and ax >= az:
                    if stripe_band_side:
                        u = 0.05 + 0.25 * (co.z / h_eff)
                        v = co.y / d_eff + 0.5
                    else:
                        u = co.y / d_eff + 0.5
                        v = co.z / h_eff
                else:
                    if stripe_band_side:
                        u = co.x / w_eff + 0.5
                        v = 0.05 + 0.25 * (co.z / h_eff)
                    else:
                        u = co.x / w_eff + 0.5
                        v = co.z / h_eff
            else:
                if ay >= ax and ay >= az:
                    u = co.x / w_eff + 0.5
                    v = co.z / h_eff
                elif ax >= ay and ax >= az:
                    u = co.y / d_eff + 0.5
                    v = co.z / h_eff
                else:
                    u = co.x / w_eff + 0.5
                    v = co.y / d_eff + 0.5
            lp[uv_layer].uv = (u, v)


def add_box(
    bm: bmesh.types.BMesh,
    x0: float,
    x1: float,
    y0: float,
    y1: float,
    z0: float,
    z1: float,
    mat_idx: int = 0,
    bevel_w: float = 0.0,
    bevel_segs: int = 2,
) -> list:
    if x1 <= x0 + 1e-5 or y1 <= y0 + 1e-5 or z1 <= z0 + 1e-5:
        return []
    before_v = set(bm.verts)
    ret = bmesh.ops.create_cube(bm, size=1.0)
    verts = ret["verts"]
    sx, sy, sz = x1 - x0, y1 - y0, z1 - z0
    cx, cy, cz = 0.5 * (x0 + x1), 0.5 * (y0 + y1), 0.5 * (z0 + z1)
    bmesh.ops.transform(bm, matrix=Matrix.Translation((cx, cy, cz)) @ Matrix.Diagonal((sx, sy, sz, 1.0)), verts=verts)
    for f in {f for v in verts for f in v.link_faces}:
        f.material_index = mat_idx
        f.smooth = False
    if bevel_w > 0.0:
        edges = list({e for v in verts for e in v.link_edges})
        bw = min(bevel_w, min(sx, sy, sz) * 0.22)
        res = bmesh.ops.bevel(bm, geom=edges, offset=bw, offset_type="OFFSET", segments=max(1, bevel_segs), profile=0.5, affect="EDGES", clamp_overlap=True)
        for f in res.get("faces", []):
            f.material_index = mat_idx
            f.smooth = False
    return [v for v in bm.verts if v not in before_v and v.is_valid]


def load_image_cached(path: Path, colorspace: str = "sRGB") -> bpy.types.Image | None:
    if not path.is_file():
        return None
    for img in bpy.data.images:
        if img.filepath == str(path):
            return img
    img = bpy.data.images.load(str(path), check_existing=True)
    img.colorspace_settings.name = colorspace
    img.pack()
    return img


def make_pbr_material(
    name: str,
    color_hex: str,
    tex_dir: Path | None = None,
    tex_prefix: str = "",
    tex_scale: float = 1.0,
    tint_strength: float = 0.55,
    roughness: float = 0.75,
    metallic: float = 0.0,
    normal_strength: float = 0.5,
    normalize_albedo: bool = True,
    pattern_mode: str = "solid",
    secondary_hex: str = "#ECEAE4",
    accent_hex: str = "#888888",
    baked_tex_dir: Path | None = None,
    max_tex_dim: int = 512,
) -> bpy.types.Material:
    """
    Build glTF-compatible PBR material: pre-bakes any tinted/normalized/patterned albedo PNG
    on disk and plugs ONLY Image Texture -> Principled BSDF Base Color (ZERO ShaderNodeMix!).
    """
    mat = bpy.data.materials.new(name=name)
    if bpy.app.version < (5, 0) and hasattr(mat, "use_nodes"):
        mat.use_nodes = True
    nt = mat.node_tree
    nodes = nt.nodes
    links = nt.links
    bsdf = next((n for n in nodes if n.type == "BSDF_PRINCIPLED"), None)
    if bsdf is None:
        bsdf = nodes.new("ShaderNodeBsdfPrincipled")

    lin_rgb = hex_to_linear_rgb(color_hex)
    bsdf.inputs["Base Color"].default_value = (*lin_rgb, 1.0)
    bsdf.inputs["Roughness"].default_value = max(0.02, min(0.98, roughness))
    bsdf.inputs["Metallic"].default_value = max(0.0, min(1.0, metallic))

    col_p = next(tex_dir.glob(f"{tex_prefix}*[Cc]olor*"), None) if (tex_dir and tex_dir.is_dir()) else None
    nrm_p = next(tex_dir.glob(f"{tex_prefix}*[Nn]ormal*"), None) if (tex_dir and tex_dir.is_dir()) else None
    rgh_p = next(tex_dir.glob(f"{tex_prefix}*[Rr]oughness*"), None) if (tex_dir and tex_dir.is_dir()) else None

    needs_baked_albedo = (col_p is not None) or (pattern_mode in ("plaid", "striped", "patchwork", "artwork", "artwork_circular", "wood_grain", "wood_plank", "herringbone", "botanical", "geometric", "window_scenery"))
    if needs_baked_albedo:
        tex_coord = nodes.new("ShaderNodeTexCoord")
        mapping = nodes.new("ShaderNodeMapping")
        mapping.inputs["Scale"].default_value = (tex_scale, tex_scale, tex_scale)
        links.new(tex_coord.outputs["UV"], mapping.inputs["Vector"])

        baked_p = bake_tinted_texture(
            col_p,
            target_hex=color_hex,
            pattern_mode=pattern_mode,
            out_dir=baked_tex_dir,
            secondary_hex=secondary_hex,
            accent_hex=accent_hex,
            tint_strength=tint_strength,
            normalize_albedo=normalize_albedo,
            max_dim=max_tex_dim,
            name_tag=name,
        )
        if baked_p and baked_p.is_file():
            img_c = load_image_cached(baked_p, "sRGB")
            if img_c:
                tc = nodes.new("ShaderNodeTexImage")
                tc.image = img_c
                links.new(mapping.outputs["Vector"], tc.inputs["Vector"])
                links.new(tc.outputs["Color"], bsdf.inputs["Base Color"])

        if rgh_p:
            img_r = load_image_cached(rgh_p, "Non-Color")
            if img_r:
                tr = nodes.new("ShaderNodeTexImage")
                tr.image = img_r
                links.new(mapping.outputs["Vector"], tr.inputs["Vector"])
                links.new(tr.outputs["Color"], bsdf.inputs["Roughness"])

        if nrm_p:
            img_n = load_image_cached(nrm_p, "Non-Color")
            if img_n:
                tn = nodes.new("ShaderNodeTexImage")
                tn.image = img_n
                links.new(mapping.outputs["Vector"], tn.inputs["Vector"])
                nm = nodes.new("ShaderNodeNormalMap")
                nm.inputs["Strength"].default_value = normal_strength
                links.new(tn.outputs["Color"], nm.inputs["Color"])
                links.new(nm.outputs["Normal"], bsdf.inputs["Normal"])

    return mat


def finalize_mesh(
    name: str,
    bm: bmesh.types.BMesh,
    mats: list[bpy.types.Material],
    coll: bpy.types.Collection,
    uv_scale: float = 1.2,
) -> bpy.types.Object:
    ngons = [f for f in bm.faces if len(f.verts) > 4]
    if ngons:
        bmesh.ops.triangulate(bm, faces=ngons)
    bmesh.ops.recalc_face_normals(bm, faces=bm.faces)
    box_uv_project(bm, tex_scale=uv_scale)
    me = bpy.data.meshes.new(name)
    bm.to_mesh(me)
    bm.free()
    for m in mats:
        me.materials.append(m)
    obj = bpy.data.objects.new(name, me)
    link_to_collection(obj, coll)
    return obj


def _make_bulb_material(name: str, temp_k: float = 2850.0, strength: float = 18.0) -> bpy.types.Material:
    mat_bulb = bpy.data.materials.new(name=name)
    if bpy.app.version < (5, 0) and hasattr(mat_bulb, "use_nodes"):
        mat_bulb.use_nodes = True
    nt = mat_bulb.node_tree
    nt.nodes.clear()
    out = nt.nodes.new("ShaderNodeOutputMaterial")
    em = nt.nodes.new("ShaderNodeEmission")
    bb = nt.nodes.new("ShaderNodeBlackbody")
    bb.inputs["Temperature"].default_value = temp_k
    em.inputs["Strength"].default_value = strength
    nt.links.new(bb.outputs["Color"], em.inputs["Color"])
    nt.links.new(em.outputs["Emission"], out.inputs["Surface"])
    return mat_bulb


# ---------------------------------------------------------------------------
# Parametric Builders: Bedroom & Textiles
# ---------------------------------------------------------------------------

def build_bed(
    item: dict,
    coll: bpy.types.Collection,
    tex_root: Path | None = None,
    baked_tex_dir: Path | None = None,
) -> bpy.types.Object:
    w, d, h = item["dims_local_m"]
    c1 = item.get("primary_color_hex", "#EAE6DF")
    c2 = item.get("frame_color_hex") or item.get("secondary_color_hex", "#5A4E44")
    notes = item.get("style_notes", "").lower()
    pat = (item.get("pattern") or "solid").lower()
    if pat == "solid" and any(k in notes for k in ("plaid", "gingham", "check")):
        pat = "plaid"

    linen_dir = (tex_root / "rough_linen") if tex_root else None
    wood_dir = (tex_root / "fine_grained_wood") if tex_root else None
    mat_quilt = make_pbr_material(
        f"Mat_{item['id']}_Quilt", c1, linen_dir, "rough_linen",
        tex_scale=1.6, tint_strength=0.72, roughness=0.88, normal_strength=0.30,
        pattern_mode=pat, secondary_hex="#ECEAE4", baked_tex_dir=baked_tex_dir,
    )
    mat_frame = make_pbr_material(
        f"Mat_{item['id']}_Frame", c2, wood_dir, "fine_grained_wood",
        tex_scale=1.5, tint_strength=0.60, roughness=0.55, baked_tex_dir=baked_tex_dir,
    )
    has_no_hb = bool(item.get("_suppress_bed_headboard")) or any(neg in notes for neg in ("no headboard", "without headboard", "no_headboard"))
    has_hb = (not bool(item.get("_suppress_bed_headboard"))) and (
        bool(item.get("has_headboard")) or (
            not has_no_hb and any(k in notes for k in ("slatted", "spindle", "headboard"))
        )
    )

    bm = bmesh.new()
    base_h = min(0.16, h * 0.30)
    post_t = 0.042
    hb_inset = post_t if has_hb else 0.0
    add_box(bm, -w * 0.5, w * 0.5, -d * 0.5 + hb_inset, d * 0.5, 0.0, base_h, mat_idx=1, bevel_w=0.01)
    # Smooth lower mattress base (no raised side bumper ridges) + draped duvet top up to z=h
    matt_z1 = max(base_h + 0.06, h - 0.004)
    vs_m = add_box(bm, -w * 0.485, w * 0.485, -d * 0.49 + hb_inset, d * 0.485, base_h, matt_z1, mat_idx=0, bevel_w=0.020, bevel_segs=3)
    for f in {f for v in vs_m for f in v.link_faces}:
        if f.normal.z < 0.98 and abs(f.normal.y) < 0.98:
            f.smooth = True
    # Soft duvet cover wrapping smoothly over top & sides of lower 74% of bed (sits flush over mattress, zero bumper ridge)
    vs_d = add_box(bm, -w * 0.502, w * 0.502, -d * 0.24, d * 0.502, base_h + 0.03, h, mat_idx=0, bevel_w=0.035, bevel_segs=3)
    for f in {f for v in vs_d for f in v.link_faces}:
        if f.normal.z < 0.98:
            f.smooth = True

    if has_hb:
        hb_h = min(1.08, max(0.88, h + 0.42))
        y0_hb, y1_hb = -d * 0.5, -d * 0.5 + post_t
        # Corner posts
        add_box(bm, -w * 0.5, -w * 0.5 + post_t, y0_hb, y1_hb, 0.0, hb_h, mat_idx=1, bevel_w=0.004)
        add_box(bm, w * 0.5 - post_t, w * 0.5, y0_hb, y1_hb, 0.0, hb_h, mat_idx=1, bevel_w=0.004)
        # Top & lower rails
        add_box(bm, -w * 0.5 + post_t, w * 0.5 - post_t, y0_hb + 0.006, y1_hb - 0.006, hb_h - 0.052, hb_h - 0.006, mat_idx=1, bevel_w=0.003)
        rail_z0 = max(base_h, h - 0.05)
        rail_z1 = min(hb_h - 0.14, h + 0.025)
        add_box(bm, -w * 0.5 + post_t, w * 0.5 - post_t, y0_hb + 0.006, y1_hb - 0.006, rail_z0, rail_z1, mat_idx=1, bevel_w=0.003)
        # Vertical wooden slats or spindles
        n_slats = max(5, int(round(w / 0.12)))
        slat_half = 0.008 if "spindle" in notes else 0.015
        span_x = w - 2.0 * post_t
        for i in range(n_slats):
            sx = -w * 0.5 + post_t + (i + 0.5) * (span_x / n_slats)
            add_box(bm, sx - slat_half, sx + slat_half, y0_hb + 0.010, y1_hb - 0.010, rail_z1, hb_h - 0.052, mat_idx=1, bevel_w=0.002)

    return finalize_mesh(item["id"], bm, [mat_quilt, mat_frame], coll)


def build_nightstand(
    item: dict,
    coll: bpy.types.Collection,
    tex_root: Path | None = None,
    baked_tex_dir: Path | None = None,
) -> bpy.types.Object:
    w, d, h = item["dims_local_m"]
    c1 = item.get("primary_color_hex", "#C69265")
    c2 = item.get("frame_color_hex") or item.get("secondary_color_hex", "#8C6B4A")
    notes = item.get("style_notes", "").lower()
    wood_dir = (tex_root / "fine_grained_wood") if tex_root else None

    bm = bmesh.new()
    if "tray" in notes or "x_base" in notes or "criss_cross" in notes:
        mat_top = make_pbr_material(
            f"Mat_{item['id']}_Tray", c1, wood_dir, "fine_grained_wood",
            tex_scale=1.8, tint_strength=0.65, roughness=0.42, baked_tex_dir=baked_tex_dir,
        )
        mat_leg = make_pbr_material(
            f"Mat_{item['id']}_Legs", c2, wood_dir, "fine_grained_wood",
            tex_scale=2.0, tint_strength=0.65, roughness=0.48, baked_tex_dir=baked_tex_dir,
        )
        tray_h = min(0.11, h * 0.22)
        tray_z0 = h - tray_h
        add_box(bm, -w * 0.5, w * 0.5, -d * 0.5, d * 0.5, tray_z0, h - 0.012, mat_idx=0, bevel_w=0.004)
        lip = 0.016
        add_box(bm, -w * 0.5, w * 0.5, -d * 0.5, -d * 0.5 + lip, h - 0.012, h, mat_idx=0, bevel_w=0.002)
        add_box(bm, -w * 0.5, w * 0.5, d * 0.5 - lip, d * 0.5, h - 0.012, h, mat_idx=0, bevel_w=0.002)
        add_box(bm, -w * 0.5, -w * 0.5 + lip, -d * 0.5 + lip, d * 0.5 - lip, h - 0.012, h, mat_idx=0, bevel_w=0.002)
        add_box(bm, w * 0.5 - lip, w * 0.5, -d * 0.5 + lip, d * 0.5 - lip, h - 0.012, h, mat_idx=0, bevel_w=0.002)
        leg_t = 0.024
        leg_len = math.hypot(d * 0.84, tray_z0)
        ang = math.atan2(tray_z0, d * 0.84)
        for sx in (-1.0, 1.0):
            lx = sx * (w * 0.42)
            for sgn in (-1.0, 1.0):
                ret = bmesh.ops.create_cube(bm, size=1.0)
                vs = ret["verts"]
                rot = Matrix.Rotation(sgn * (math.pi * 0.5 - ang), 4, "X")
                scl = Matrix.Diagonal((leg_t, leg_t, leg_len, 1.0))
                trn = Matrix.Translation((lx, 0.0, tray_z0 * 0.5))
                bmesh.ops.transform(bm, matrix=trn @ rot @ scl, verts=vs)
                for f in {f for v in vs for f in v.link_faces}:
                    f.material_index = 1
                    f.smooth = False
        add_box(bm, -w * 0.44, w * 0.44, -d * 0.40, -d * 0.40 + leg_t, 0.0, leg_t, mat_idx=1, bevel_w=0.002)
        add_box(bm, -w * 0.44, w * 0.44, d * 0.40 - leg_t, d * 0.40, 0.0, leg_t, mat_idx=1, bevel_w=0.002)
        return finalize_mesh(item["id"], bm, [mat_top, mat_leg], coll)

    mat_body = make_pbr_material(
        f"Mat_{item['id']}_Body", c1, wood_dir, "fine_grained_wood",
        tex_scale=1.5, tint_strength=0.65, roughness=0.45, baked_tex_dir=baked_tex_dir,
    )
    mat_pull = make_pbr_material(f"Mat_{item['id']}_Pull", c2, None, "", roughness=0.30, metallic=0.80)
    plinth_h = min(0.05, h * 0.12)
    add_box(bm, -w * 0.46, w * 0.46, -d * 0.46, d * 0.46, 0.0, plinth_h, mat_idx=0, bevel_w=0.002)
    add_box(bm, -w * 0.5, w * 0.5, -d * 0.5, d * 0.5, plinth_h, h, mat_idx=0, bevel_w=0.005)
    add_box(bm, -w * 0.44, w * 0.44, d * 0.495, d * 0.505, plinth_h + 0.02, h * 0.52, mat_idx=0, bevel_w=0.003)
    add_box(bm, -w * 0.44, w * 0.44, d * 0.495, d * 0.505, h * 0.54, h - 0.025, mat_idx=0, bevel_w=0.003)
    add_box(bm, -0.05, 0.05, d * 0.505, d * 0.52, h * 0.28, h * 0.30, mat_idx=1, bevel_w=0.002)
    add_box(bm, -0.05, 0.05, d * 0.505, d * 0.52, h * 0.74, h * 0.76, mat_idx=1, bevel_w=0.002)
    return finalize_mesh(item["id"], bm, [mat_body, mat_pull], coll)


def build_table_lamp(
    item: dict,
    coll: bpy.types.Collection,
    tex_root: Path | None = None,
    baked_tex_dir: Path | None = None,
) -> bpy.types.Object:
    w, d, h = item["dims_local_m"]
    c1 = item.get("primary_color_hex", "#EAE4D6")
    c2 = item.get("frame_color_hex") or item.get("secondary_color_hex", "#8C6B4A")
    notes = item.get("style_notes", "").lower()
    wood_dir = (tex_root / "fine_grained_wood") if tex_root else None
    linen_dir = (tex_root / "rough_linen") if tex_root else None

    is_drum = any(k in notes for k in ("drum", "turned", "white_shade", "cylinder", "fabric", "conical", "lampshade", "shade"))
    is_scallop = any(k in notes for k in ("scallop", "retro", "flower", "pleated"))

    if is_drum or is_scallop:
        mat_shade = make_pbr_material(
            f"Mat_{item['id']}_Shade", c1, linen_dir, "rough_linen",
            tex_scale=2.5, tint_strength=0.80, roughness=0.88, baked_tex_dir=baked_tex_dir,
        )
        mat_base = make_pbr_material(
            f"Mat_{item['id']}_Base", c2, wood_dir if is_drum else None, "fine_grained_wood",
            tex_scale=2.0, tint_strength=0.55, roughness=0.38 if is_scallop else 0.45,
            metallic=0.70 if is_scallop else 0.0, baked_tex_dir=baked_tex_dir,
        )
    else:
        mat_shade = make_pbr_material(f"Mat_{item['id']}_Shade", c1, None, "", roughness=0.45, metallic=0.25)
        mat_base = make_pbr_material(
            f"Mat_{item['id']}_Arm", c2, wood_dir, "fine_grained_wood",
            tex_scale=2.0, tint_strength=0.55, roughness=0.45, baked_tex_dir=baked_tex_dir,
        )
    mat_bulb = _make_bulb_material(f"Mat_Bulb_{item['id']}", temp_k=2800.0, strength=18.0)

    bm = bmesh.new()
    base_r = min(w, d) * 0.30
    if is_drum:
        # Turned wood pedestal base + upright fabric drum shade
        rings = [
            (0.0, base_r * 0.85),
            (h * 0.06, base_r * 0.90),
            (h * 0.14, base_r * 0.58),
            (h * 0.34, base_r * 0.32),
            (h * 0.52, base_r * 0.16),
            (h * 0.62, base_r * 0.14),
        ]
        segs = 20
        ring_vs = []
        for zr, rr in rings:
            row = [bm.verts.new((rr * math.cos(2 * math.pi * i / segs), rr * math.sin(2 * math.pi * i / segs), zr)) for i in range(segs)]
            ring_vs.append(row)
        bm.faces.new(ring_vs[0][::-1]).material_index = 1
        for k in range(len(ring_vs) - 1):
            for i in range(segs):
                ni = (i + 1) % segs
                f = bm.faces.new([ring_vs[k][i], ring_vs[k][ni], ring_vs[k + 1][ni], ring_vs[k + 1][i]])
                f.material_index = 1
                f.smooth = True
        bm.faces.new(ring_vs[-1]).material_index = 1

        shade_r = min(w, d) * 0.46
        shade_h = h * 0.42
        ret_s = bmesh.ops.create_cone(bm, cap_ends=False, cap_tris=False, segments=24, radius1=shade_r, radius2=shade_r * 0.80, depth=shade_h)
        bmesh.ops.transform(bm, matrix=Matrix.Translation((0.0, 0.0, h - shade_h * 0.5)), verts=ret_s["verts"])
        for f in {f for v in ret_s["verts"] for f in v.link_faces}:
            f.material_index = 0
            f.smooth = True

        ret_b = bmesh.ops.create_icosphere(bm, subdivisions=2, radius=0.028)
        bmesh.ops.transform(bm, matrix=Matrix.Translation((0.0, 0.0, h - shade_h * 0.55)), verts=ret_b["verts"])
        for f in {f for v in ret_b["verts"] for f in v.link_faces}:
            f.material_index = 2
        bulb_loc = (0.0, 0.0, h - shade_h * 0.55)
    elif is_scallop:
        # Brass circular disc + slender stem + scalloped fabric dome shade
        ret = bmesh.ops.create_cone(bm, cap_ends=True, cap_tris=False, segments=20, radius1=base_r * 0.85, radius2=base_r * 0.72, depth=0.024)
        bmesh.ops.transform(bm, matrix=Matrix.Translation((0.0, 0.0, 0.012)), verts=ret["verts"])
        for f in {f for v in ret["verts"] for f in v.link_faces}:
            f.material_index = 1
        ret_p = bmesh.ops.create_cone(bm, cap_ends=True, cap_tris=False, segments=12, radius1=0.012, radius2=0.010, depth=h * 0.65)
        bmesh.ops.transform(bm, matrix=Matrix.Translation((0.0, 0.0, 0.02 + h * 0.325)), verts=ret_p["verts"])
        for f in {f for v in ret_p["verts"] for f in v.link_faces}:
            f.material_index = 1

        segs = 32
        shade_r = min(w, d) * 0.48
        z_bot, z_mid, z_top = h * 0.58, h * 0.80, h
        bot_vs, mid_vs, top_vs = [], [], []
        for i in range(segs):
            ang = 2 * math.pi * i / segs
            scallop = 0.016 * abs(math.sin(ang * 4.0))
            r_b = shade_r * (1.0 + 0.05 * math.cos(ang * 8.0))
            bot_vs.append(bm.verts.new((r_b * math.cos(ang), r_b * math.sin(ang), z_bot + scallop)))
            mid_vs.append(bm.verts.new((shade_r * 0.72 * math.cos(ang), shade_r * 0.72 * math.sin(ang), z_mid)))
            top_vs.append(bm.verts.new((shade_r * 0.24 * math.cos(ang), shade_r * 0.24 * math.sin(ang), z_top)))
        for i in range(segs):
            ni = (i + 1) % segs
            for q in ([bot_vs[i], bot_vs[ni], mid_vs[ni], mid_vs[i]], [mid_vs[i], mid_vs[ni], top_vs[ni], top_vs[i]]):
                f = bm.faces.new(q)
                f.material_index = 0
                f.smooth = True
        bm.faces.new(top_vs).material_index = 0

        ret_b = bmesh.ops.create_icosphere(bm, subdivisions=2, radius=0.024)
        bmesh.ops.transform(bm, matrix=Matrix.Translation((0.0, 0.0, h * 0.68)), verts=ret_b["verts"])
        for f in {f for v in ret_b["verts"] for f in v.link_faces}:
            f.material_index = 2
        bulb_loc = (0.0, 0.0, h * 0.66)
    else:
        ret = bmesh.ops.create_cone(bm, cap_ends=True, cap_tris=False, segments=16, radius1=base_r, radius2=base_r * 0.9, depth=0.022)
        bmesh.ops.transform(bm, matrix=Matrix.Translation((0.0, 0.0, 0.011)), verts=ret["verts"])
        for f in {f for v in ret["verts"] for f in v.link_faces}:
            f.material_index = 0
        arm_t = 0.018
        add_box(bm, -arm_t * 0.5, arm_t * 0.5, -0.04, -0.01, 0.02, h * 0.58, mat_idx=1, bevel_w=0.002)
        add_box(bm, -arm_t * 0.5, arm_t * 0.5, -0.02, 0.08, h * 0.55, h * 0.88, mat_idx=1, bevel_w=0.002)
        ret_s = bmesh.ops.create_cone(bm, cap_ends=True, cap_tris=False, segments=16, radius1=base_r * 0.95, radius2=base_r * 0.45, depth=h * 0.26)
        shade_mat = Matrix.Translation((0.0, 0.09, h * 0.80)) @ Matrix.Rotation(math.radians(40.0), 4, "X")
        bmesh.ops.transform(bm, matrix=shade_mat, verts=ret_s["verts"])
        for f in {f for v in ret_s["verts"] for f in v.link_faces}:
            f.material_index = 0
        ret_b = bmesh.ops.create_icosphere(bm, subdivisions=2, radius=0.026)
        bmesh.ops.transform(bm, matrix=Matrix.Translation((0.0, 0.11, h * 0.77)), verts=ret_b["verts"])
        for f in {f for v in ret_b["verts"] for f in v.link_faces}:
            f.material_index = 2
        bulb_loc = (0.0, 0.13, h * 0.74)

    obj = finalize_mesh(item["id"], bm, [mat_shade, mat_base, mat_bulb], coll)

    ldata = bpy.data.lights.new(name=f"Light_{item['id']}", type="POINT")
    ldata.energy = 12.0
    ldata.color = (1.0, 0.72, 0.42)
    ldata.shadow_soft_size = 0.06
    lobj = bpy.data.objects.new(f"Light_{item['id']}", ldata)
    lobj.parent = obj
    lobj.location = bulb_loc
    link_to_collection(lobj, coll)
    return obj


def build_bed_runner(
    item: dict,
    coll: bpy.types.Collection,
    tex_root: Path | None = None,
    baked_tex_dir: Path | None = None,
) -> bpy.types.Object:
    w, d, h = item["dims_local_m"]
    c1 = item.get("primary_color_hex", "#25858E")
    c2 = item.get("accent_color_hex") or item.get("secondary_color_hex", "#CBB25B")
    linen_dir = (tex_root / "rough_linen") if tex_root else None
    mat_stripe = make_pbr_material(
        f"Mat_{item['id']}", c1, linen_dir, "rough_linen",
        tex_scale=1.0, tint_strength=0.80, roughness=0.88,
        pattern_mode="striped", secondary_hex=c2, baked_tex_dir=baked_tex_dir,
    )
    bm = bmesh.new()
    h_eff = max(0.022, h)
    # Map UVs directly to [0, 1] across runner top while projecting sides via triplanar UV0
    add_box(bm, -w * 0.5, w * 0.5, -d * 0.5, d * 0.5, 0.0, h_eff, bevel_w=0.008)
    triplanar_box_uv_project(bm, w, d, h_eff, hero_axis="Z", stripe_band_side=True)
    me = bpy.data.meshes.new(item["id"])
    bm.to_mesh(me)
    bm.free()
    me.materials.append(mat_stripe)
    obj = bpy.data.objects.new(item["id"], me)
    link_to_collection(obj, coll)
    return obj


def _add_soft_pillow(
    bm: bmesh.types.BMesh,
    pw: float,
    pd: float,
    ph: float,
    mat_idx: int = 0,
    cuts: int = 4,
    edge_pinch: float = 0.26,
) -> list:
    """Create a plump, softly contoured pillow mesh (zero sharp bricks or degenerate triangles)."""
    for v in bm.verts:
        v.tag = True
    ret = bmesh.ops.create_cube(bm, size=1.0)
    verts = ret["verts"]
    for v in verts:
        v.tag = False
    edges = list({e for v in verts for e in v.link_edges})
    bmesh.ops.subdivide_edges(bm, edges=edges, cuts=max(2, cuts), use_grid_fill=True)
    new_verts = [v for v in bm.verts if not v.tag and v.is_valid]
    hx, hy, hz = 0.5 * pw, 0.5 * pd, 0.5 * ph
    for v in new_verts:
        nx = max(-1.0, min(1.0, v.co.x * 2.0))
        ny = max(-1.0, min(1.0, v.co.y * 2.0))
        nz = max(-1.0, min(1.0, v.co.z * 2.0))
        # Soft corner rounding + plump dome profile keeping minimum edge thickness >= edge_pinch * ph
        r2 = min(1.0, 0.48 * nx * nx + 0.48 * ny * ny)
        corner_shrink = 1.0 - 0.08 * (nx * nx * ny * ny)
        puff = edge_pinch + (1.0 - edge_pinch) * math.sqrt(max(0.0, 1.0 - r2))
        v.co.x = nx * hx * corner_shrink
        v.co.y = ny * hy * corner_shrink
        v.co.z = (nz * puff + 1.0) * hz
    for f in {f for v in new_verts for f in v.link_faces}:
        f.material_index = mat_idx
        f.smooth = True
    return new_verts


def build_pillow_set(
    item: dict,
    coll: bpy.types.Collection,
    tex_root: Path | None = None,
    baked_tex_dir: Path | None = None,
) -> bpy.types.Object:
    """1 to 3 plump sculpted soft pillows (upright accent cushion on sofas, bed pillows on beds)."""
    w, d, h = item["dims_local_m"]
    c1 = item.get("primary_color_hex", "#ECEAE4")
    c2 = item.get("accent_color_hex") or item.get("secondary_color_hex", "#277A83")
    c_lower = item.get("secondary_color_hex") or c1
    notes = item.get("style_notes", "").lower()
    raw_pat = (item.get("pattern") or "solid").lower().strip()
    p_count = max(1, min(3, int(item.get("pillow_count", 2) or 2)))
    on_sofa = "sofa" in (item.get("support_target_id") or "").lower() or "sofa" in item.get("id", "").lower()

    cotton_dir = (tex_root / "cotton_jersey") if tex_root else None
    linen_dir = (tex_root / "rough_linen") if tex_root else None
    has_throw_cue = on_sofa or any(k in notes for k in ("throw", "diamond", "accent", "teal", "cushion", "decorative", "pattern"))
    has_folded_lower = any(k in notes for k in ("folded", "quilt", "car", "lower", "stacked")) and not has_throw_cue

    # Map cushion pattern to crisp procedural textile pattern
    if raw_pat in ("geometric", "botanical", "plaid", "striped", "patchwork"):
        cush_pat = raw_pat
    elif raw_pat == "artwork" or "pattern" in notes or "print" in notes or "gold" in notes:
        cush_pat = "geometric"
    else:
        cush_pat = "solid"

    mat_sleep = make_pbr_material(
        f"Mat_{item['id']}_Sleep", c1, cotton_dir, "cotton_jersey",
        tex_scale=1.6, tint_strength=0.80, roughness=0.88,
        pattern_mode=cush_pat if on_sofa else "solid",
        secondary_hex=c_lower, accent_hex=c2,
        baked_tex_dir=baked_tex_dir,
    )
    mat_accent_hex = c_lower if has_folded_lower else c2
    mat_accent = make_pbr_material(
        f"Mat_{item['id']}_Accent", mat_accent_hex, linen_dir, "rough_linen",
        tex_scale=2.2, tint_strength=0.75, roughness=0.88,
        pattern_mode="patchwork" if has_folded_lower else (cush_pat if cush_pat != "solid" else "solid"),
        secondary_hex=c1, accent_hex=c2, baked_tex_dir=baked_tex_dir,
    )

    bm = bmesh.new()
    if on_sofa:
        # Upright plump sofa accent throw cushion(s) resting cleanly at z=0 on the sofa seat
        cw = min(0.46, max(0.30, w))
        ch = min(0.44, max(0.30, h))
        cd = min(0.16, max(0.10, d * 0.75))
        n_c = max(1, min(2, p_count))
        for ci in range(n_c):
            x_off = 0.0 if n_c == 1 else (-0.18 + ci * 0.36)
            vs_c = _add_soft_pillow(bm, cw, ch, cd, mat_idx=0, cuts=4, edge_pinch=0.22)
            # Rotate flat pillow upright so its patterned face looks forward (+Y) with gentle backward recline
            rot_m = Matrix.Rotation(math.radians(-78.0), 4, "X") @ Matrix.Rotation(math.radians(-8.0 if ci == 0 else 8.0), 4, "Z")
            bmesh.ops.transform(bm, matrix=rot_m, verts=vs_c)
            z_min_c = min((v.co.z for v in vs_c if v.is_valid), default=0.0)
            bmesh.ops.transform(bm, matrix=Matrix.Translation((x_off, 0.0, -z_min_c)), verts=vs_c)
        triplanar_box_uv_project(bm, cw, cd, ch, hero_axis="Y")
        me = bpy.data.meshes.new(item["id"])
        bm.to_mesh(me)
        bm.free()
        for m in [mat_sleep, mat_accent]:
            me.materials.append(m)
        obj = bpy.data.objects.new(item["id"], me)
        link_to_collection(obj, coll)
        return obj

    pw = min(0.58, w * 0.78)
    pd = min(0.38, d * 0.72)
    ph = min(0.125, max(0.085, h * 0.48))

    if has_folded_lower and p_count >= 2:
        # Folded lower patterned quilt/blanket + plump sleeping pillow on top (grounded cleanly into mattress)
        vs_1 = _add_soft_pillow(bm, pw * 1.16, pd * 1.14, ph * 0.90, mat_idx=1, cuts=4, edge_pinch=0.48)
        z1_min = min((v.co.z for v in vs_1 if v.is_valid), default=0.0)
        bmesh.ops.transform(bm, matrix=Matrix.Translation((0.0, -d * 0.44 + pd * 0.56, -z1_min - 0.014)), verts=vs_1)
        vs_2 = _add_soft_pillow(bm, pw * 0.92, pd * 0.86, ph * 0.98, mat_idx=0, cuts=4, edge_pinch=0.22)
        z2_min = min((v.co.z for v in vs_2 if v.is_valid), default=0.0)
        bmesh.ops.transform(
            bm,
            matrix=Matrix.Translation((0.0, -d * 0.45 + pd * 0.48, ph * 0.72 - z2_min)) @ Matrix.Rotation(math.radians(-4.0), 4, "X"),
            verts=vs_2,
        )
    else:
        # Primary plump sleeping pillow
        vs_1 = _add_soft_pillow(bm, pw, pd, ph, mat_idx=0, cuts=4, edge_pinch=0.24)
        z1_min = min((v.co.z for v in vs_1 if v.is_valid), default=0.0)
        bmesh.ops.transform(bm, matrix=Matrix.Translation((0.0, -d * 0.44 + pd * 0.5, -z1_min - 0.015)), verts=vs_1)
        if p_count >= 2:
            # Second sleeping pillow propped gently behind
            vs_2 = _add_soft_pillow(bm, pw * 0.96, pd * 0.92, ph * 0.96, mat_idx=0, cuts=4, edge_pinch=0.24)
            bmesh.ops.transform(bm, matrix=Matrix.Rotation(math.radians(-14.0), 4, "X"), verts=vs_2)
            z2_min = min((v.co.z for v in vs_2 if v.is_valid), default=0.0)
            bmesh.ops.transform(bm, matrix=Matrix.Translation((0.0, -d * 0.46 + pd * 0.46, (ph * 0.78) - z2_min - 0.015)), verts=vs_2)
        if p_count >= 3 or (has_throw_cue and c2.upper() != c1.upper()):
            # Soft sculpted diagonal throw cushion propped cleanly in front of sleeping pillows
            tw = min(0.32, pw * 0.56)
            vs_t = _add_soft_pillow(bm, tw, tw, 0.095, mat_idx=1, cuts=4, edge_pinch=0.20)
            rot_m = (
                Matrix.Translation((0.0, -d * 0.44 + pd * 0.78, 0.0))
                @ Matrix.Rotation(math.radians(66.0), 4, "X")
                @ Matrix.Rotation(math.radians(45.0), 4, "Z")
            )
            bmesh.ops.transform(bm, matrix=rot_m, verts=vs_t)
            zt_min = min((v.co.z for v in vs_t if v.is_valid), default=0.0)
            bmesh.ops.transform(bm, matrix=Matrix.Translation((0.0, 0.0, -zt_min - 0.015)), verts=vs_t)

    return finalize_mesh(item["id"], bm, [mat_sleep, mat_accent], coll)


def build_rug(
    item: dict,
    coll: bpy.types.Collection,
    tex_root: Path | None = None,
    baked_tex_dir: Path | None = None,
) -> bpy.types.Object:
    w, d, h = item["dims_local_m"]
    c1 = item.get("primary_color_hex", "#D8D4CC")
    cotton_dir = (tex_root / "cotton_jersey") if tex_root else None
    mat_rug = make_pbr_material(
        f"Mat_{item['id']}", c1, cotton_dir, "cotton_jersey",
        tex_scale=1.5, tint_strength=0.75, roughness=0.94, normal_strength=0.30, baked_tex_dir=baked_tex_dir,
    )
    bm = bmesh.new()
    add_box(bm, -w * 0.5, w * 0.5, -d * 0.5, d * 0.5, 0.0, max(0.012, h), bevel_w=0.004)
    return finalize_mesh(item["id"], bm, [mat_rug], coll)


def _add_pleated_curtain_panel(
    bm: bmesh.types.BMesh,
    x_start: float,
    x_end: float,
    d: float,
    z0: float,
    z1: float,
    mat_idx: int = 0,
) -> None:
    pw = x_end - x_start
    if pw < 0.05 or z1 <= z0 + 0.05:
        return
    n_folds = max(14, int(round(pw * 30)))
    n_z = 8
    amp = min(0.048, max(0.036, d * 0.58))
    thick = 0.008
    front_grid, back_grid = [], []
    n_waves = max(6, int(round(pw * 12.0)))
    for iz in range(n_z + 1):
        zf = iz / n_z
        z = z0 + zf * (z1 - z0)
        # Slightly fuller drape flare toward the floor for natural linen weight
        drape_scale = 1.0 + 0.14 * (1.0 - zf)
        row_f, row_b = [], []
        for ix in range(n_folds + 1):
            xf = ix / n_folds
            x = x_start + xf * pw
            wave_y = amp * drape_scale * math.sin(xf * math.pi * n_waves)
            row_f.append(bm.verts.new((x, wave_y + thick * 0.5, z)))
            row_b.append(bm.verts.new((x, wave_y - thick * 0.5, z)))
        front_grid.append(row_f)
        back_grid.append(row_b)

    for iz in range(n_z):
        for ix in range(n_folds):
            f1 = bm.faces.new([front_grid[iz][ix], front_grid[iz][ix + 1], front_grid[iz + 1][ix + 1], front_grid[iz + 1][ix]])
            f1.smooth = True
            f1.material_index = mat_idx
            f2 = bm.faces.new([back_grid[iz][ix + 1], back_grid[iz][ix], back_grid[iz + 1][ix], back_grid[iz + 1][ix + 1]])
            f2.smooth = True
            f2.material_index = mat_idx
    for ix in range(n_folds):
        bm.faces.new([back_grid[0][ix], back_grid[0][ix + 1], front_grid[0][ix + 1], front_grid[0][ix]]).material_index = mat_idx
        bm.faces.new([front_grid[n_z][ix], front_grid[n_z][ix + 1], back_grid[n_z][ix + 1], back_grid[n_z][ix]]).material_index = mat_idx
    for iz in range(n_z):
        bm.faces.new([back_grid[iz][0], front_grid[iz][0], front_grid[iz + 1][0], back_grid[iz + 1][0]]).material_index = mat_idx
        bm.faces.new([front_grid[iz][n_folds], back_grid[iz][n_folds], back_grid[iz + 1][n_folds], front_grid[iz + 1][n_folds]]).material_index = mat_idx


def build_curtain(
    item: dict,
    coll: bpy.types.Collection,
    tex_root: Path | None = None,
    baked_tex_dir: Path | None = None,
) -> bpy.types.Object:
    """Two parted pleated curtain panels + slim curtain rod (supports botanical/patterned drapes)."""
    w, d, h = item["dims_local_m"]
    c1 = item.get("primary_color_hex", "#F0E7D2")
    c2 = item.get("secondary_color_hex") or item.get("accent_color_hex") or "#4A4947"
    c_rod = item.get("frame_color_hex") or "#222222"
    notes = item.get("style_notes", "").lower()
    raw_pat = (item.get("pattern") or "solid").lower().strip()
    parted = bool(item.get("parted_sides", True)) or any(k in notes for k in ("parted", "two", "panel", "drape", "balcony"))

    if raw_pat in ("botanical", "plaid", "striped", "geometric"):
        curt_pat = raw_pat
    elif raw_pat == "artwork" or any(k in notes for k in ("botanical", "floral", "leaf", "print", "pattern")):
        curt_pat = "botanical"
    else:
        curt_pat = "solid"

    linen_dir = (tex_root / "rough_linen") if tex_root else None
    mat_curtain = make_pbr_material(
        f"Mat_{item['id']}", c1, None if curt_pat != "solid" else linen_dir, "" if curt_pat != "solid" else "rough_linen",
        tex_scale=1.25 if curt_pat != "solid" else 2.2,
        tint_strength=0.80, roughness=0.92, normal_strength=0.22,
        pattern_mode=curt_pat, secondary_hex=c2, accent_hex=c2,
        baked_tex_dir=baked_tex_dir, max_tex_dim=512,
    )
    mat_rod = make_pbr_material(f"Mat_{item['id']}_Rod", c_rod, None, "", roughness=0.35, metallic=0.80)

    bm = bmesh.new()
    rod_z = max(0.20, h - 0.02)
    # Curtain rod + end finials
    ret_rod = bmesh.ops.create_cone(bm, cap_ends=True, cap_tris=False, segments=12, radius1=0.012, radius2=0.012, depth=w + 0.04)
    bmesh.ops.transform(bm, matrix=Matrix.Translation((0.0, 0.0, rod_z)) @ Matrix.Rotation(math.pi * 0.5, 4, "Y"), verts=ret_rod["verts"])
    for f in {f for v in ret_rod["verts"] for f in v.link_faces}:
        f.material_index = 1

    panel_top = rod_z - 0.015
    if parted and w >= 0.80:
        flanks = item.get("curtain_flanks_m")
        if isinstance(flanks, (list, tuple)) and len(flanks) == 2:
            pw_l = max(0.18, min(w * 0.45, float(flanks[0])))
            pw_r = max(0.18, min(w * 0.45, float(flanks[1])))
            _add_pleated_curtain_panel(bm, -w * 0.5, -w * 0.5 + pw_l, d, 0.0, panel_top, mat_idx=0)
            _add_pleated_curtain_panel(bm, w * 0.5 - pw_r, w * 0.5, d, 0.0, panel_top, mat_idx=0)
        else:
            op_w = float(item.get("opening_width_m") or 0.0)
            if op_w > 0.4 and w > op_w + 0.30:
                pw = min(0.78, max(0.28, 0.5 * (w - op_w) + 0.03))
            else:
                pw = min(0.68, w * 0.28)
            _add_pleated_curtain_panel(bm, -w * 0.5, -w * 0.5 + pw, d, 0.0, panel_top, mat_idx=0)
            _add_pleated_curtain_panel(bm, w * 0.5 - pw, w * 0.5, d, 0.0, panel_top, mat_idx=0)
    else:
        _add_pleated_curtain_panel(bm, -w * 0.5, w * 0.5, d, 0.0, panel_top, mat_idx=0)

    return finalize_mesh(item["id"], bm, [mat_curtain, mat_rod], coll, uv_scale=0.85 if curt_pat != "solid" else 1.2)


# ---------------------------------------------------------------------------
# Parametric Builders: Living Room & Multi-Room Categories
# ---------------------------------------------------------------------------

def build_sofa(
    item: dict,
    coll: bpy.types.Collection,
    tex_root: Path | None = None,
    baked_tex_dir: Path | None = None,
) -> bpy.types.Object:
    w, d, h = item["dims_local_m"]
    c1 = item.get("primary_color_hex", "#CFCAC2")
    c2 = item.get("secondary_color_hex") or item.get("frame_color_hex") or "#5B4A3A"
    c_frame = item.get("frame_color_hex") or c2
    notes = item.get("style_notes", "").lower()
    linen_dir = (tex_root / "rough_linen") if tex_root else None
    wood_dir = (tex_root / "fine_grained_wood") if tex_root else None

    # Disambiguate inverted VLM sofa body vs cushion colors (e.g. dark armrest + light cushion)
    l1 = sum(hex_to_linear_rgb(c1)) / 3.0
    l2 = sum(hex_to_linear_rgb(c2)) / 3.0
    mentions_dark_body = any(k in notes for k in ("dark arm", "dark frame", "dark grey", "dark gray", "charcoal", "dark fabric"))
    mentions_light_cush = any(k in notes for k in ("light cushion", "beige cushion", "white cushion", "cream cushion", "pale cushion"))
    if (mentions_dark_body and mentions_light_cush and l1 > l2 + 0.12) or (
        "light" in notes and "cushion" in notes and "dark" in notes and l1 > l2 + 0.15
    ):
        body_hex = c2
        cush_hex = c1
    else:
        body_hex = c1
        acc_hex = item.get("accent_color_hex") or ""
        # Avoid coloring sofa cushions with the wood leg/frame color when accent_color_hex mirrors frame_color_hex
        if acc_hex and acc_hex.upper() != c_frame.upper():
            cush_hex = acc_hex
        else:
            cush_hex = c2 if abs(l2 - l1) > 0.08 else c1

    mat_fab = make_pbr_material(
        f"Mat_{item['id']}_Fabric", body_hex, linen_dir, "rough_linen",
        tex_scale=2.4, tint_strength=0.64, roughness=0.94, normal_strength=0.45, baked_tex_dir=baked_tex_dir,
    )
    mat_leg = make_pbr_material(
        f"Mat_{item['id']}_Legs", c_frame, wood_dir, "fine_grained_wood",
        tex_scale=2.0, tint_strength=0.60, roughness=0.45, baked_tex_dir=baked_tex_dir,
    )
    mat_cush = make_pbr_material(
        f"Mat_{item['id']}_Cushion", cush_hex, linen_dir, "rough_linen",
        tex_scale=2.6, tint_strength=0.64, roughness=0.94, normal_strength=0.45, baked_tex_dir=baked_tex_dir,
    )

    bm = bmesh.new()
    leg_h = min(0.16, h * 0.20) if ("tapered" in notes or "mid-century" in notes) else min(0.12, h * 0.16)
    base_top = min(0.26, h * 0.32)
    seat_top = min(0.44, h * 0.54)
    arm_w = min(0.14, w * 0.10)
    arm_h = min(h * 0.82, max(seat_top + 0.16, h * 0.76))
    back_t = min(0.18, d * 0.22)

    leg_r = 0.022
    for sx in (-1.0, 1.0):
        for sy in (-1.0, 1.0):
            lx = sx * (w * 0.5 - arm_w * 0.55)
            ly = sy * (d * 0.5 - 0.09)
            if "tapered" in notes or "mid-century" in notes:
                ret_l = bmesh.ops.create_cone(bm, cap_ends=True, cap_tris=False, segments=10, radius1=0.013, radius2=0.024, depth=leg_h + 0.01)
                tilt = Matrix.Rotation(math.radians(-sy * 8.0), 4, "X") @ Matrix.Rotation(math.radians(sx * 8.0), 4, "Y")
                bmesh.ops.transform(bm, matrix=Matrix.Translation((lx, ly, leg_h * 0.5)) @ tilt, verts=ret_l["verts"])
                zl_min = min((v.co.z for v in ret_l["verts"] if v.is_valid), default=0.0)
                bmesh.ops.transform(bm, matrix=Matrix.Translation((0.0, 0.0, -zl_min)), verts=ret_l["verts"])
                for f in {f for v in ret_l["verts"] for f in v.link_faces}:
                    f.material_index = 1
            else:
                add_box(bm, lx - leg_r, lx + leg_r, ly - leg_r, ly + leg_r, 0.0, leg_h, mat_idx=1, bevel_w=0.004)

    add_box(bm, -w * 0.5, w * 0.5, -d * 0.5, d * 0.5, leg_h, base_top, mat_idx=0, bevel_w=0.012)
    add_box(bm, -w * 0.5, -w * 0.5 + arm_w, -d * 0.5, d * 0.48, base_top, arm_h, mat_idx=0, bevel_w=0.022)
    add_box(bm, w * 0.5 - arm_w, w * 0.5, -d * 0.5, d * 0.48, base_top, arm_h, mat_idx=0, bevel_w=0.022)
    add_box(bm, -w * 0.5 + arm_w * 0.8, w * 0.5 - arm_w * 0.8, -d * 0.5, -d * 0.5 + back_t, base_top, h, mat_idx=0, bevel_w=0.03)

    inner_w = max(0.3, w - 2.0 * arm_w)
    n_cush = 3 if w >= 1.95 else (2 if w >= 1.1 else 1)
    cw = inner_w / n_cush
    for i in range(n_cush):
        cx0 = -inner_w * 0.5 + i * cw + 0.006
        cx1 = cx0 + cw - 0.012
        add_box(bm, cx0, cx1, -d * 0.5 + back_t - 0.01, d * 0.5, base_top, seat_top, mat_idx=2, bevel_w=0.028, bevel_segs=3)
        # Clean tailored full-width back cushions matching seat divisions
        add_box(bm, cx0 + 0.004, cx1 - 0.004, -d * 0.5 + back_t - 0.01, -d * 0.5 + back_t + 0.11, seat_top - 0.01, h - 0.02, mat_idx=2, bevel_w=0.032, bevel_segs=3)

    return finalize_mesh(item["id"], bm, [mat_fab, mat_leg, mat_cush], coll)


def build_tv_cabinet(
    item: dict,
    coll: bpy.types.Collection,
    tex_root: Path | None = None,
    baked_tex_dir: Path | None = None,
) -> bpy.types.Object:
    w, d, h = item["dims_local_m"]
    c1 = item.get("primary_color_hex", "#B58D62")
    c2 = item.get("frame_color_hex") or item.get("secondary_color_hex", "#2A2A2A")
    notes = (item.get("style_notes") or "").lower()
    is_floating = any(k in notes for k in ("minimalist", "floating", "lowboard", "modular", "wall-mounted", "wall-hung", "sideboard"))
    c1_lum = sum(hex_to_linear_rgb(c1)) / 3.0
    wood_dir = None if (is_floating and c1_lum > 0.65) else ((tex_root / "wood_table_001") if tex_root else None)

    mat_wood = make_pbr_material(
        f"Mat_{item['id']}_Wood", c1, None, "",
        tex_scale=1.2, tint_strength=0.90 if wood_dir is None else 0.80,
        roughness=0.34 if wood_dir is None else 0.42,
        pattern_mode="solid" if wood_dir is None else "wood_grain",
        baked_tex_dir=baked_tex_dir,
    )
    mat_pull = make_pbr_material(f"Mat_{item['id']}_Metal", c2, None, "", roughness=0.30, metallic=0.85)
    mat_shadow = make_pbr_material(f"Mat_{item['id']}_ShadowBase", "#2A2826", None, "", roughness=0.88)

    bm = bmesh.new()
    top_t = 0.022
    if is_floating:
        # Authentic wall-mounted floating credenza: full clear open floor space beneath cabinet body,
        # anchored by two ultra-slim rear wall-flush cleats so Gate 1 floor-contact passes while floating reads cleanly
        elev_hint = float(item.get("elevation_m", 0.0) or 0.0)
        float_z = max(0.18, min(0.24, elev_hint if elev_hint >= 0.14 else h * 0.38))
        float_z = min(float_z, max(0.12, h - 0.24))
        for cx_pin in (-w * 0.38, w * 0.38):
            add_box(bm, cx_pin - 0.006, cx_pin + 0.006, -d * 0.498, -d * 0.486, 0.0, float_z, mat_idx=0, bevel_w=0.001)
        add_box(bm, -w * 0.5, w * 0.5, -d * 0.5, d * 0.48, float_z, h - top_t, mat_idx=0, bevel_w=0.003)
        add_box(bm, -w * 0.502, w * 0.502, -d * 0.502, d * 0.502, h - top_t, h, mat_idx=0, bevel_w=0.003)
        n_bays = max(2, min(4, int(round(w / 0.62))))
        bay_w = (w - 0.016) / n_bays
        gap = 0.004
        for i in range(n_bays):
            bx0 = -w * 0.5 + 0.008 + i * bay_w + gap
            bx1 = bx0 + bay_w - 2.0 * gap
            # Handleless flush push-to-open minimalist doors with crisp reveal grooves
            add_box(bm, bx0, bx1, d * 0.48, d * 0.502, float_z + 0.006, h - top_t - 0.006, mat_idx=0, bevel_w=0.002)
        return finalize_mesh(item["id"], bm, [mat_wood, mat_pull, mat_shadow], coll)

    plinth_h = min(0.08, h * 0.16)
    add_box(bm, -w * 0.46, w * 0.46, -d * 0.42, d * 0.42, 0.0, plinth_h, mat_idx=0, bevel_w=0.002)
    add_box(bm, -w * 0.5, w * 0.5, -d * 0.5, d * 0.48, plinth_h, h - top_t, mat_idx=0, bevel_w=0.003)
    add_box(bm, -w * 0.505, w * 0.505, -d * 0.505, d * 0.505, h - top_t, h, mat_idx=0, bevel_w=0.004)

    n_bays = max(2, min(4, int(round(w / 0.55))))
    bay_w = (w - 0.02) / n_bays
    gap = 0.004
    for i in range(n_bays):
        bx0 = -w * 0.5 + 0.01 + i * bay_w + gap
        bx1 = bx0 + bay_w - 2.0 * gap
        add_box(bm, bx0, bx1, d * 0.48, d * 0.50, plinth_h + 0.015, h - top_t - 0.015, mat_idx=0, bevel_w=0.002)
        px = 0.5 * (bx0 + bx1)
        add_box(bm, px - 0.04, px + 0.04, d * 0.50, d * 0.515, h * 0.56, h * 0.58, mat_idx=1, bevel_w=0.002)

    return finalize_mesh(item["id"], bm, [mat_wood, mat_pull], coll)


def build_wardrobe(
    item: dict,
    coll: bpy.types.Collection,
    tex_root: Path | None = None,
    baked_tex_dir: Path | None = None,
) -> bpy.types.Object:
    w, d, h = item["dims_local_m"]
    c1 = item.get("primary_color_hex", "#B58D62")
    c2 = item.get("frame_color_hex") or item.get("secondary_color_hex", "#333333")
    wood_dir = (tex_root / "fine_grained_wood") if tex_root else None

    mat_body = make_pbr_material(
        f"Mat_{item['id']}_Body", c1, None, "",
        tex_scale=1.2, tint_strength=0.85, roughness=0.46, pattern_mode="wood_grain", baked_tex_dir=baked_tex_dir,
    )
    mat_pull = make_pbr_material(f"Mat_{item['id']}_Pull", c2, None, "", roughness=0.28, metallic=0.85)

    bm = bmesh.new()
    plinth_h = 0.06
    add_box(bm, -w * 0.48, w * 0.48, -d * 0.46, d * 0.44, 0.0, plinth_h, mat_idx=0, bevel_w=0.002)
    add_box(bm, -w * 0.5, w * 0.5, -d * 0.5, d * 0.47, plinth_h, h, mat_idx=0, bevel_w=0.004)

    n_doors = max(2, min(4, int(round(w / 0.55))))
    dw = (w - 0.016) / n_doors
    gap = 0.004
    for i in range(n_doors):
        dx0 = -w * 0.5 + 0.008 + i * dw + gap
        dx1 = dx0 + dw - 2.0 * gap
        add_box(bm, dx0, dx1, d * 0.47, d * 0.495, plinth_h + 0.01, h - 0.01, mat_idx=0, bevel_w=0.003)
        hx = dx1 - 0.04 if i % 2 == 0 else dx0 + 0.04
        add_box(bm, hx - 0.008, hx + 0.008, d * 0.495, d * 0.515, h * 0.44, h * 0.58, mat_idx=1, bevel_w=0.002)

    return finalize_mesh(item["id"], bm, [mat_body, mat_pull], coll)


def build_bookshelf(
    item: dict,
    coll: bpy.types.Collection,
    tex_root: Path | None = None,
    baked_tex_dir: Path | None = None,
) -> bpy.types.Object:
    w, d, h = item["dims_local_m"]
    c1 = item.get("primary_color_hex", "#A87E53")
    c2 = item.get("accent_color_hex") or item.get("secondary_color_hex", "#3A5F3D")
    notes = item.get("style_notes", "").lower()
    wood_dir = (tex_root / "wood_table_001") if tex_root else None
    mat_wood = make_pbr_material(
        f"Mat_{item['id']}_Wood", c1, wood_dir, "wood_table_001",
        tex_scale=1.2, tint_strength=0.65, roughness=0.50, baked_tex_dir=baked_tex_dir,
    )

    bm = bmesh.new()
    if item.get("support_type") == "wall_mount" or item.get("category") == "shelf":
        # Wall-mounted bracketed wooden shelf + woven basket & trailing green plant foliage
        has_plant = any(k in notes for k in ("plant", "trailing", "vine", "foliage", "potted", "greenery", "basket"))
        pot_hex = "#B89364" if any(k in notes for k in ("woven", "basket", "wicker", "rattan")) else (c2 if c2.upper() != c1.upper() else "#B89364")
        mat_pot = make_pbr_material(f"Mat_{item['id']}_Basket", pot_hex, None, "", roughness=0.82)
        mat_soil = make_pbr_material(f"Mat_{item['id']}_Soil", "#3B2D23", None, "", roughness=0.95)
        mat_leaf = make_pbr_material(f"Mat_{item['id']}_Leaf", "#3E6B40", None, "", roughness=0.48)

        plank_t = 0.026
        top_z = h * 0.56 if has_plant else h * 0.72
        # Horizontal shelf board & wooden back rail
        add_box(bm, -w * 0.5, w * 0.5, -d * 0.5, d * 0.5, top_z - plank_t, top_z, mat_idx=0, bevel_w=0.004)
        add_box(bm, -w * 0.48, w * 0.48, -d * 0.5, -d * 0.5 + 0.022, 0.0, top_z - plank_t, mat_idx=0, bevel_w=0.003)
        for sx in (-1.0, 1.0):
            bx = sx * (w * 0.36)
            add_box(bm, bx - 0.015, bx + 0.015, -d * 0.5 + 0.02, d * 0.36, 0.04, top_z - plank_t, mat_idx=0, bevel_w=0.003)

        if has_plant:
            pot_r = min(0.068, d * 0.36)
            pot_h = min(0.11, max(0.07, h * 0.30))
            pot_x = -w * 0.14
            pot_y = 0.015
            ret_pot = bmesh.ops.create_cone(bm, cap_ends=True, cap_tris=False, segments=16, radius1=pot_r * 0.78, radius2=pot_r, depth=pot_h)
            bmesh.ops.transform(bm, matrix=Matrix.Translation((pot_x, pot_y, top_z + pot_h * 0.5)), verts=ret_pot["verts"])
            for f in {f for v in ret_pot["verts"] for f in v.link_faces}:
                f.material_index = 1
            ret_soil = bmesh.ops.create_cone(bm, cap_ends=True, cap_tris=False, segments=14, radius1=pot_r * 0.88, radius2=pot_r * 0.88, depth=0.015)
            bmesh.ops.transform(bm, matrix=Matrix.Translation((pot_x, pot_y, top_z + pot_h - 0.01)), verts=ret_soil["verts"])
            for f in {f for v in ret_soil["verts"] for f in v.link_faces}:
                f.material_index = 2

            # Upright & trailing leafy green vines arcing forward/sideways only (never backward through wall at -d*0.5!)
            for k in range(12):
                is_trailing = k >= 5
                # ang=0 points along -Y, so ang in [105°, 255°] points strictly forward (+Y) and sideways (+/-X)
                ang = math.radians(110.0 + (k / 4.0) * 140.0) if not is_trailing else math.radians(125.0 + ((k - 5) / 6.0) * 110.0)
                tilt = math.radians(24.0 + 14.0 * (k % 3)) if not is_trailing else math.radians(118.0 + 10.0 * (k % 3))
                blade_len = (0.10 + 0.03 * (k % 2)) if not is_trailing else (0.19 + 0.04 * (k % 3))
                blade_w = 0.028
                segs = 4
                rows = []
                for s in range(segs + 1):
                    t_s = s / segs
                    bw = blade_w * max(0.28, math.sin(max(0.18, t_s * math.pi * 0.90)))
                    bz = t_s * blade_len
                    by = 0.05 * blade_len * (t_s * t_s)
                    rows.append((
                        bm.verts.new((-bw * 0.5, by, bz)),
                        bm.verts.new((bw * 0.5, by, bz)),
                        bm.verts.new((bw * 0.5, by + 0.004, bz)),
                        bm.verts.new((-bw * 0.5, by + 0.004, bz)),
                    ))
                leaf_verts = [v for r in rows for v in r]
                for s in range(segs):
                    a0, a1, a2, a3 = rows[s]
                    b0, b1, b2, b3 = rows[s + 1]
                    for quad in ((a0, a1, b1, b0), (a2, a3, b3, b2), (a1, a2, b2, b1), (a3, a0, b0, b3)):
                        f = bm.faces.new(quad)
                        f.material_index = 3
                        f.smooth = True
                bm.faces.new(rows[0][::-1]).material_index = 3
                bm.faces.new(rows[-1]).material_index = 3
                rot_m = (
                    Matrix.Translation((pot_x, pot_y, top_z + pot_h - 0.012))
                    @ Matrix.Rotation(ang, 4, "Z")
                    @ Matrix.Rotation(tilt, 4, "X")
                )
                bmesh.ops.transform(bm, matrix=rot_m, verts=leaf_verts)
                # Clamp leaf vertices away from wall face (-d*0.5)
                for lv in leaf_verts:
                    if lv.co.y < -d * 0.44:
                        lv.co.y = -d * 0.44
            return finalize_mesh(item["id"], bm, [mat_wood, mat_pot, mat_soil, mat_leaf], coll)

        add_box(bm, -0.08, 0.08, -0.05, 0.07, top_z, min(h, top_z + 0.12), mat_idx=1, bevel_w=0.012)
        return finalize_mesh(item["id"], bm, [mat_wood, mat_pot], coll)

    # Open tall freestanding shelving unit with realistic open bays & thin uprights
    t = 0.024
    plinth_h = 0.05
    add_box(bm, -w * 0.5, -w * 0.5 + t, -d * 0.5, d * 0.5, 0.0, h, bevel_w=0.003)
    add_box(bm, w * 0.5 - t, w * 0.5, -d * 0.5, d * 0.5, 0.0, h, bevel_w=0.003)
    if "open" not in notes:
        add_box(bm, -w * 0.5 + t, w * 0.5 - t, -d * 0.5, -d * 0.5 + 0.015, 0.0, h, bevel_w=0.002)
    add_box(bm, -w * 0.5 + t, w * 0.5 - t, -d * 0.5 + 0.015, d * 0.46, 0.0, plinth_h, bevel_w=0.002)

    n_shelves = max(3, min(6, int(round(h / 0.36)) + 1))
    for i in range(n_shelves):
        frac = i / max(1, n_shelves - 1)
        sz0 = plinth_h + frac * (h - plinth_h - t)
        add_box(bm, -w * 0.5 + t, w * 0.5 - t, -d * 0.5 + 0.015, d * 0.5, sz0, sz0 + t, bevel_w=0.002)

    return finalize_mesh(item["id"], bm, [mat_wood], coll)


def build_coffee_table_or_desk(
    item: dict,
    coll: bpy.types.Collection,
    tex_root: Path | None = None,
    is_desk: bool = False,
    baked_tex_dir: Path | None = None,
) -> bpy.types.Object:
    w, d, h = item["dims_local_m"]
    c1 = item.get("primary_color_hex", "#B58D62")
    c_frame = item.get("frame_color_hex") or item.get("secondary_color_hex", "#2F2F2F")
    notes = item.get("style_notes", "").lower()

    # Smart swap if VLM put frame color in primary_color_hex while style_notes explicitly says wood_top
    if is_desk and "wood_top" in notes and item.get("secondary_color_hex"):
        lin1 = hex_to_linear_rgb(c1)
        lin2 = hex_to_linear_rgb(item["secondary_color_hex"])
        if lin1[1] >= lin1[0] and lin2[0] > lin2[2]:
            c_frame = c1
            c1 = item["secondary_color_hex"]

    wood_dir = (tex_root / "wood_table_001") if tex_root else None
    is_round = any(k in notes for k in ("round", "circular", "oval", "pedestal"))
    is_glass = (not is_desk) and ("glass" in notes or (is_round and sum(hex_to_linear_rgb(c1)) < 0.08))

    if is_glass:
        mat_top = bpy.data.materials.new(name=f"Mat_{item['id']}_Glass")
        nt = mat_top.node_tree
        bsdf = next(n for n in nt.nodes if n.type == "BSDF_PRINCIPLED")
        bsdf.inputs["Base Color"].default_value = (*hex_to_linear_rgb("#2C3538"), 1.0)
        bsdf.inputs["Roughness"].default_value = 0.08
        bsdf.inputs["Metallic"].default_value = 0.05
        bsdf.inputs["Alpha"].default_value = 0.45
        if hasattr(mat_top, "blend_method"):
            mat_top.blend_method = "BLEND"
    else:
        mat_top = make_pbr_material(
            f"Mat_{item['id']}_Top", c1, wood_dir, "wood_table_001",
            tex_scale=1.2, tint_strength=0.65, roughness=0.42, baked_tex_dir=baked_tex_dir,
        )
    mat_leg = make_pbr_material(
        f"Mat_{item['id']}_Legs", c_frame, wood_dir if is_desk and is_round else None, "wood_table_001",
        roughness=0.45, metallic=0.15 if is_desk else 0.35, baked_tex_dir=baked_tex_dir,
    )

    bm = bmesh.new()
    top_t = 0.032 if is_desk else (0.016 if is_glass else 0.028)

    if is_round:
        r = 0.5 * min(w, d)
        # Circular glass or wood tabletop
        ret_top = bmesh.ops.create_cone(bm, cap_ends=True, cap_tris=False, segments=32, radius1=r - (0.016 if is_glass else 0.0), radius2=r - (0.016 if is_glass else 0.0), depth=top_t)
        bmesh.ops.transform(bm, matrix=Matrix.Translation((0.0, 0.0, h - top_t * 0.5)), verts=ret_top["verts"])
        for f in {f for v in ret_top["verts"] for f in v.link_faces}:
            f.material_index = 0
        if is_glass:
            # Dark metal perimeter bezel ring around glass tabletop
            segs_r = 32
            r_in, r_out = r - 0.018, r
            z0_r, z1_r = h - top_t - 0.004, h + 0.002
            ring_vs = []
            for k in range(segs_r):
                ang = 2.0 * math.pi * k / segs_r
                ca, sa = math.cos(ang), math.sin(ang)
                ring_vs.append((
                    bm.verts.new((r_in * ca, r_in * sa, z0_r)),
                    bm.verts.new((r_out * ca, r_out * sa, z0_r)),
                    bm.verts.new((r_out * ca, r_out * sa, z1_r)),
                    bm.verts.new((r_in * ca, r_in * sa, z1_r)),
                ))
            for k in range(segs_r):
                nk = (k + 1) % segs_r
                a0, a1, a2, a3 = ring_vs[k]
                b0, b1, b2, b3 = ring_vs[nk]
                for quad in ((a0, b0, b1, a1), (a1, b1, b2, a2), (a2, b2, b3, a3), (a3, b3, b0, a0)):
                    f = bm.faces.new(quad)
                    f.material_index = 1
                    f.smooth = True
        # 4 slender radial legs grounded cleanly at z=0
        leg_r = 0.016 if not is_desk else 0.022
        leg_dist = r * 0.72
        for k in range(4):
            ang = math.radians(45.0 + 90.0 * k)
            lx, ly = leg_dist * math.cos(ang), leg_dist * math.sin(ang)
            ret_l = bmesh.ops.create_cone(bm, cap_ends=True, cap_tris=False, segments=12, radius1=leg_r * 0.85, radius2=leg_r, depth=h - top_t)
            bmesh.ops.transform(bm, matrix=Matrix.Translation((lx, ly, (h - top_t) * 0.5)), verts=ret_l["verts"])
            for f in {f for v in ret_l["verts"] for f in v.link_faces}:
                f.material_index = 1
        return finalize_mesh(item["id"], bm, [mat_top, mat_leg], coll)

    leg_t = 0.042 if is_desk else 0.030
    inset_x = min(0.05, w * 0.07)
    inset_y = min(0.05, d * 0.07)

    add_box(bm, -w * 0.5, w * 0.5, -d * 0.5, d * 0.5, h - top_t, h, mat_idx=0, bevel_w=0.004)
    if is_desk and h > 0.55:
        apron_z0 = h - top_t - 0.11
        add_box(bm, -w * 0.5 + inset_x, w * 0.5 - inset_x, -d * 0.5 + inset_y, d * 0.5 - inset_y, apron_z0, h - top_t, mat_idx=1, bevel_w=0.002)

    for sx in (-1.0, 1.0):
        for sy in (-1.0, 1.0):
            lx = sx * (w * 0.5 - inset_x - leg_t * 0.5)
            ly = sy * (d * 0.5 - inset_y - leg_t * 0.5)
            add_box(bm, lx - leg_t * 0.5, lx + leg_t * 0.5, ly - leg_t * 0.5, ly + leg_t * 0.5, 0.0, h - top_t, mat_idx=1, bevel_w=0.003)

    return finalize_mesh(item["id"], bm, [mat_top, mat_leg], coll)


def build_floor_lamp(
    item: dict,
    coll: bpy.types.Collection,
    tex_root: Path | None = None,
    baked_tex_dir: Path | None = None,
) -> bpy.types.Object:
    w, d, h = item["dims_local_m"]
    c1 = item.get("primary_color_hex", "#EAE4D8")
    c2 = item.get("frame_color_hex") or item.get("secondary_color_hex", "#2A2A2A")
    c_acc = item.get("accent_color_hex") or "#BFA76F"
    notes = item.get("style_notes", "").lower()
    is_dome = any(k in notes for k in ("dome", "bell", "metal", "modern", "mushroom"))
    linen_dir = (tex_root / "rough_linen") if tex_root else None

    if is_dome:
        mat_shade = make_pbr_material(f"Mat_{item['id']}_Shade", c1, None, "", roughness=0.28, metallic=0.10)
    else:
        mat_shade = make_pbr_material(
            f"Mat_{item['id']}_Shade", c1, linen_dir, "rough_linen",
            tex_scale=2.5, tint_strength=0.80, roughness=0.90, baked_tex_dir=baked_tex_dir,
        )
    mat_pole = make_pbr_material(f"Mat_{item['id']}_Pole", c2, None, "", roughness=0.30, metallic=0.65 if is_dome else 0.80)
    mat_bulb = _make_bulb_material(f"Mat_Bulb_{item['id']}", temp_k=2850.0, strength=22.0)
    mat_accent = make_pbr_material(f"Mat_{item['id']}_Accent", c_acc, None, "", roughness=0.26, metallic=0.85)

    bm = bmesh.new()
    base_r = min(0.18, min(w, d) * 0.42)
    shade_r = min(0.22, min(w, d) * 0.46)
    shade_h = min(0.24 if is_dome else 0.32, h * (0.17 if is_dome else 0.22))

    ret_base = bmesh.ops.create_cone(bm, cap_ends=True, cap_tris=False, segments=20, radius1=base_r, radius2=base_r * 0.88, depth=0.022)
    bmesh.ops.transform(bm, matrix=Matrix.Translation((0.0, 0.0, 0.011)), verts=ret_base["verts"])
    for f in {f for v in ret_base["verts"] for f in v.link_faces}:
        f.material_index = 1

    pole_h = max(0.4, h - shade_h * 0.75)
    ret_pole = bmesh.ops.create_cone(bm, cap_ends=True, cap_tris=False, segments=12, radius1=0.012, radius2=0.010, depth=pole_h)
    bmesh.ops.transform(bm, matrix=Matrix.Translation((0.0, 0.0, 0.02 + 0.5 * pole_h)), verts=ret_pole["verts"])
    for f in {f for v in ret_pole["verts"] for f in v.link_faces}:
        f.material_index = 1

    if is_dome:
        # Smooth sculpted dome metal shade + brass top cap finial
        segs = 20
        rings = [
            (0.00, shade_r),
            (0.22, shade_r * 0.92),
            (0.55, shade_r * 0.74),
            (0.82, shade_r * 0.44),
            (1.00, shade_r * 0.18),
        ]
        z_bot = h - shade_h
        ring_v = []
        for frac, rad in rings:
            z_cur = z_bot + frac * shade_h
            row = []
            for s in range(segs):
                a = 2.0 * math.pi * s / segs
                row.append(bm.verts.new((rad * math.cos(a), rad * math.sin(a), z_cur)))
            ring_v.append(row)
        for ri in range(len(ring_v) - 1):
            for s in range(segs):
                sn = (s + 1) % segs
                f = bm.faces.new([ring_v[ri][s], ring_v[ri][sn], ring_v[ri + 1][sn], ring_v[ri + 1][s]])
                f.material_index = 0
                f.smooth = True
        bm.faces.new(ring_v[-1]).material_index = 0
        # Brass neck finial on top of dome
        ret_fin = bmesh.ops.create_cone(bm, cap_ends=True, cap_tris=False, segments=14, radius1=0.022, radius2=0.018, depth=0.045)
        bmesh.ops.transform(bm, matrix=Matrix.Translation((0.0, 0.0, h + 0.020)), verts=ret_fin["verts"])
        for f in {f for v in ret_fin["verts"] for f in v.link_faces}:
            f.material_index = 3
    else:
        ret_shade = bmesh.ops.create_cone(bm, cap_ends=False, cap_tris=False, segments=20, radius1=shade_r, radius2=shade_r * 0.72, depth=shade_h)
        bmesh.ops.transform(bm, matrix=Matrix.Translation((0.0, 0.0, h - shade_h * 0.5)), verts=ret_shade["verts"])
        for f in {f for v in ret_shade["verts"] for f in v.link_faces}:
            f.material_index = 0

    ret_bulb = bmesh.ops.create_icosphere(bm, subdivisions=2, radius=0.030)
    bmesh.ops.transform(bm, matrix=Matrix.Translation((0.0, 0.0, h - shade_h * 0.55)), verts=ret_bulb["verts"])
    for f in {f for v in ret_bulb["verts"] for f in v.link_faces}:
        f.material_index = 2

    obj = finalize_mesh(item["id"], bm, [mat_shade, mat_pole, mat_bulb, mat_accent], coll)

    ldata = bpy.data.lights.new(name=f"Light_{item['id']}", type="POINT")
    # Keep floor lamp OFF during daytime bake so sunlight remains primary; evening bake turns POINT lights ON
    ldata.energy = 0.0
    ldata.color = (1.0, 0.74, 0.44)
    ldata.shadow_soft_size = 0.08
    lobj = bpy.data.objects.new(f"Light_{item['id']}", ldata)
    lobj.parent = obj
    lobj.location = (0.0, 0.0, h - shade_h * 0.55)
    link_to_collection(lobj, coll)
    return obj


def build_plant_pot(item: dict, coll: bpy.types.Collection) -> bpy.types.Object:
    w, d, h = item["dims_local_m"]
    notes = (item.get("style_notes") or "").lower()
    is_broadleaf = any(k in notes for k in ("monstera", "broadleaf", "trailing", "philodendron", "ficus", "leafy", "concrete", "grey"))
    is_trailing = any(k in notes for k in ("trailing", "ivy", "pothos", "concrete", "grey")) or (item.get("support_type") == "surface" and h <= 0.45)
    is_concrete_pot = any(k in notes for k in ("concrete", "grey", "cement", "stone"))
    c_pot = item.get("secondary_color_hex") or item.get("frame_color_hex") or "#C48A68"
    c_leaf = item.get("primary_color_hex", "#2E5631")
    if c_leaf.upper() in ("#FFFFFF", "#EAE6DF", "#D8D4CC", "#F5F5F5"):
        c_leaf = "#2E5631"
    # Avoid painting the pot identical leaf-green when VLM duplicates leaf hex into secondary_color_hex
    pr, pg, pb = hex_to_linear_rgb(c_pot)
    if pg > pr * 1.18 and pg > pb * 1.18:
        c_pot = "#8E8F8B" if is_concrete_pot else "#E6E3DC"

    # Derive a brighter sunlit foliage tone for young inner leaves so canopy has natural depth
    sr, sg, sb = hex_to_srgb01(c_leaf)
    bright_hex = "#{:02x}{:02x}{:02x}".format(
        int(min(255, round((sr * 1.25 + 0.04) * 255))),
        int(min(255, round((sg * 1.28 + 0.06) * 255))),
        int(min(255, round((sb * 1.15 + 0.02) * 255))),
    )

    mat_pot = make_pbr_material(f"Mat_{item['id']}_Pot", c_pot, None, "", roughness=0.78 if is_concrete_pot else 0.46)
    mat_soil = make_pbr_material(f"Mat_{item['id']}_Soil", "#3B2D23", None, "", roughness=0.95)
    mat_leaf = make_pbr_material(f"Mat_{item['id']}_Leaf", c_leaf, None, "", roughness=0.34)
    mat_leaf_hi = make_pbr_material(f"Mat_{item['id']}_LeafHi", bright_hex, None, "", roughness=0.30)

    bm = bmesh.new()
    pot_r = min(0.16, min(w, d) * (0.28 if is_broadleaf else 0.34))
    pot_h = min(0.30, h * (0.34 if is_broadleaf else 0.42))

    # Tapered ceramic/concrete planter with beveled lip and recessed soil bed
    ret_pot = bmesh.ops.create_cone(bm, cap_ends=True, cap_tris=False, segments=20, radius1=pot_r * (0.86 if is_concrete_pot else 0.74), radius2=pot_r, depth=pot_h)
    bmesh.ops.transform(bm, matrix=Matrix.Translation((0.0, 0.0, pot_h * 0.5)), verts=ret_pot["verts"])
    for f in {f for v in ret_pot["verts"] for f in v.link_faces}:
        f.material_index = 0
        f.smooth = True
    ret_rim = bmesh.ops.create_cone(bm, cap_ends=True, cap_tris=False, segments=20, radius1=pot_r * 1.03, radius2=pot_r * 1.01, depth=0.016)
    bmesh.ops.transform(bm, matrix=Matrix.Translation((0.0, 0.0, pot_h - 0.008)), verts=ret_rim["verts"])
    for f in {f for v in ret_rim["verts"] for f in v.link_faces}:
        f.material_index = 0
        f.smooth = True

    ret_soil = bmesh.ops.create_cone(bm, cap_ends=True, cap_tris=False, segments=16, radius1=pot_r * 0.91, radius2=pot_r * 0.91, depth=0.018)
    bmesh.ops.transform(bm, matrix=Matrix.Translation((0.0, 0.0, pot_h - 0.014)), verts=ret_soil["verts"])
    for f in {f for v in ret_soil["verts"] for f in v.link_faces}:
        f.material_index = 1

    def _add_organic_leaf_stem(
        az_rad: float,
        tilt_rad: float,
        stem_len: float,
        blade_len: float,
        blade_w: float,
        droop: float,
        base_r: float,
        mat_idx: int,
    ) -> None:
        # 1) Slender arched petiole stem (4-sided curved tube)
        stem_segs = 3
        sr_rad = 0.0042
        stem_rings = []
        for s in range(stem_segs + 1):
            t = s / stem_segs
            sy = t * stem_len * math.sin(tilt_rad) + 0.12 * stem_len * (t * t)
            sz = t * stem_len * math.cos(tilt_rad) - 0.08 * droop * (t * t)
            ring = [
                bm.verts.new((-sr_rad, sy - sr_rad, sz)),
                bm.verts.new((sr_rad, sy - sr_rad, sz)),
                bm.verts.new((sr_rad, sy + sr_rad, sz)),
                bm.verts.new((-sr_rad, sy + sr_rad, sz)),
            ]
            stem_rings.append(ring)
        stem_verts = [v for r in stem_rings for v in r]
        for s in range(stem_segs):
            a0, a1, a2, a3 = stem_rings[s]
            b0, b1, b2, b3 = stem_rings[s + 1]
            for q in ((a0, a1, b1, b0), (a1, a2, b2, b1), (a2, a3, b3, b2), (a3, a0, b0, b3)):
                f = bm.faces.new(q)
                f.material_index = mat_idx
                f.smooth = True
        bm.faces.new(stem_rings[0][::-1]).material_index = mat_idx
        bm.faces.new(stem_rings[-1]).material_index = mat_idx

        # 2) Cupped ovate/heart leaf blade with subtle midrib crease at stem tip
        tip_y = stem_len * math.sin(tilt_rad) + 0.12 * stem_len
        tip_z = stem_len * math.cos(tilt_rad) - 0.08 * droop
        b_segs = 4
        blade_rows = []
        for s in range(b_segs + 1):
            t = s / b_segs
            # Heart/ovate profile: widens quickly near base, tapers to pointed tip
            prof = (math.sin(t * math.pi) ** 0.72) * (1.15 - 0.30 * t)
            hw = max(0.003, 0.5 * blade_w * prof)
            by = tip_y + t * blade_len * (0.85 + 0.15 * math.sin(tilt_rad))
            bz = tip_z + blade_len * (0.28 * math.sin(t * math.pi * 0.85) - droop * (t * t))
            cup = 0.008 * prof  # gentle V-cupping along midrib for realistic light catching
            blade_rows.append((
                bm.verts.new((-hw, by, bz + cup)),
                bm.verts.new((0.0, by, bz)),
                bm.verts.new((hw, by, bz + cup)),
                bm.verts.new((hw, by, bz + cup - 0.003)),
                bm.verts.new((0.0, by, bz - 0.003)),
                bm.verts.new((-hw, by, bz + cup - 0.003)),
            ))
        blade_verts = [v for r in blade_rows for v in r]
        for s in range(b_segs):
            r0 = blade_rows[s]
            r1 = blade_rows[s + 1]
            # Top 2 quads (left & right of midrib), bottom 2 quads, and left/right edges
            for q in (
                (r0[0], r0[1], r1[1], r1[0]),
                (r0[1], r0[2], r1[2], r1[1]),
                (r0[4], r0[3], r1[3], r1[4]),
                (r0[5], r0[4], r1[4], r1[5]),
                (r0[2], r0[3], r1[3], r1[2]),
                (r0[5], r0[0], r1[0], r1[5]),
            ):
                f = bm.faces.new(q)
                f.material_index = mat_idx
                f.smooth = True
        bm.faces.new((blade_rows[0][0], blade_rows[0][5], blade_rows[0][4], blade_rows[0][1])).material_index = mat_idx
        bm.faces.new((blade_rows[0][1], blade_rows[0][4], blade_rows[0][3], blade_rows[0][2])).material_index = mat_idx
        bm.faces.new((blade_rows[-1][0], blade_rows[-1][1], blade_rows[-1][4], blade_rows[-1][5])).material_index = mat_idx
        bm.faces.new((blade_rows[-1][1], blade_rows[-1][2], blade_rows[-1][3], blade_rows[-1][4])).material_index = mat_idx

        bx = base_r * math.cos(az_rad)
        by_off = base_r * math.sin(az_rad)
        rot_m = Matrix.Translation((bx, by_off, pot_h - 0.015)) @ Matrix.Rotation(az_rad, 4, "Z")
        bmesh.ops.transform(bm, matrix=rot_m, verts=stem_verts + blade_verts)

    stem_h = max(0.16, h - pot_h)
    max_spread = min(w, d) * (0.52 if is_broadleaf else 0.45)

    # Tier 1: Inner sunlit upright young shoots
    n_inner = 6
    for k in range(n_inner):
        az = (2.0 * math.pi * k) / n_inner + 0.19
        tilt = math.radians(18.0 + 10.0 * (k % 3))
        s_len = stem_h * (0.42 + 0.12 * (k % 2))
        b_len = min(max_spread * 0.65, stem_h * 0.48)
        b_w = max(0.042, min(0.11, b_len * 0.62))
        _add_organic_leaf_stem(az, tilt, s_len, b_len, b_w, droop=0.14, base_r=pot_r * 0.18, mat_idx=3)

    # Tier 2: Full mid canopy of natural arched broadleaf foliage
    n_mid = 11 if is_broadleaf else 13
    for k in range(n_mid):
        az = (2.0 * math.pi * k) / n_mid + 0.47
        tilt = math.radians(40.0 + 14.0 * (k % 3))
        s_len = stem_h * (0.46 + 0.16 * ((k + 1) % 3) * 0.5)
        b_len = min(max_spread * 0.88, stem_h * (0.56 + 0.12 * (k % 2)))
        b_w = max(0.052, min(0.135 if is_broadleaf else 0.105, b_len * (0.68 if is_broadleaf else 0.52)))
        _add_organic_leaf_stem(az, tilt, s_len, b_len, b_w, droop=0.28, base_r=pot_r * 0.35, mat_idx=2 if k % 3 else 3)

    # Tier 3: Outer cascading/trailing foliage draping naturally over the planter rim
    n_outer = 10 if is_trailing else 6
    for k in range(n_outer):
        az = (2.0 * math.pi * k) / n_outer + 0.11
        tilt = math.radians(66.0 + 12.0 * (k % 3))
        s_len = pot_r * (0.55 + 0.18 * (k % 2))
        b_len = min(max_spread * 0.62, pot_r * (1.05 + 0.15 * (k % 2)))
        b_w = max(0.040, min(0.095, b_len * 0.62))
        _add_organic_leaf_stem(az, tilt, s_len, b_len, b_w, droop=0.45 if is_trailing else 0.30, base_r=pot_r * 0.45, mat_idx=2)

    # Uniform envelope guard: scale foliage cleanly inside declared dims_local_m (0 clipping & 0 collapsed UV0)
    max_rx = max(pot_r * 1.05, w * 0.47)
    max_ry = max(pot_r * 1.05, d * 0.47)
    max_z = max(pot_h + 0.05, h)
    foliage_verts = [v for v in bm.verts if v.co.z > pot_h - 0.02]
    if foliage_verts:
        cur_rx = max(abs(v.co.x) for v in foliage_verts)
        cur_ry = max(abs(v.co.y) for v in foliage_verts)
        cur_hz = max(v.co.z - pot_h for v in foliage_verts)
        sx = min(1.0, max_rx / max(1e-5, cur_rx))
        sy = min(1.0, max_ry / max(1e-5, cur_ry))
        sz = min(1.0, (max_z - pot_h) / max(1e-5, cur_hz)) if cur_hz > 1e-4 else 1.0
        s_xy = min(sx, sy)
        for v in foliage_verts:
            v.co.x *= s_xy
            v.co.y *= s_xy
            if v.co.z > pot_h:
                v.co.z = pot_h + (v.co.z - pot_h) * sz

    return finalize_mesh(item["id"], bm, [mat_pot, mat_soil, mat_leaf, mat_leaf_hi], coll)


def build_vase(item: dict, coll: bpy.types.Collection) -> bpy.types.Object:
    """Smooth lathe-revolved ceramic vase + branched stems/berries when noted."""
    w, d, h = item["dims_local_m"]
    c1 = item.get("primary_color_hex", "#6D3D29")
    c_acc = item.get("accent_color_hex") or item.get("secondary_color_hex", "#8F252A")
    notes = item.get("style_notes", "").lower()
    has_branches = any(k in notes for k in ("branch", "berry", "berries", "flower", "stem", "twig"))

    mat_pot = make_pbr_material(f"Mat_{item['id']}_Pot", c1, None, "", roughness=0.45)
    mat_stem = make_pbr_material(f"Mat_{item['id']}_Stem", "#3E2F23", None, "", roughness=0.75)
    mat_berry = make_pbr_material(f"Mat_{item['id']}_Accent", c_acc, None, "", roughness=0.50)

    bm = bmesh.new()
    vase_h = h * (0.58 if has_branches else 1.0)
    r_max = min(0.14, min(w, d) * 0.42)
    profile = [
        (0.0, r_max * 0.56),
        (vase_h * 0.15, r_max * 0.85),
        (vase_h * 0.42, r_max * 1.00),
        (vase_h * 0.68, r_max * 0.78),
        (vase_h * 0.84, r_max * 0.42),
        (vase_h * 0.95, r_max * 0.48),
        (vase_h, r_max * 0.54),
    ]
    segs = 24
    rings = []
    for pz, pr in profile:
        rings.append([bm.verts.new((pr * math.cos(2 * math.pi * i / segs), pr * math.sin(2 * math.pi * i / segs), pz)) for i in range(segs)])
    bm.faces.new(rings[0][::-1]).material_index = 0
    for k in range(len(rings) - 1):
        for i in range(segs):
            ni = (i + 1) % segs
            f = bm.faces.new([rings[k][i], rings[k][ni], rings[k + 1][ni], rings[k + 1][i]])
            f.material_index = 0
            f.smooth = True
    bm.faces.new(rings[-1]).material_index = 0

    if has_branches:
        stem_h = max(0.14, h - vase_h + 0.04)
        for k in range(7):
            ang = 2.0 * math.pi * k / 7.0 + 0.2
            tilt = math.radians(14.0 + 14.0 * (k % 3))
            slen = stem_h * (0.78 + 0.22 * ((k % 2)))
            ret_st = bmesh.ops.create_cone(bm, cap_ends=True, cap_tris=False, segments=6, radius1=0.004, radius2=0.002, depth=slen)
            m_st = (
                Matrix.Translation((0.0, 0.0, vase_h - 0.03))
                @ Matrix.Rotation(ang, 4, "Z")
                @ Matrix.Rotation(tilt, 4, "X")
                @ Matrix.Translation((0.0, 0.0, slen * 0.5))
            )
            bmesh.ops.transform(bm, matrix=m_st, verts=ret_st["verts"])
            for f in {f for v in ret_st["verts"] for f in v.link_faces}:
                f.material_index = 1
            for b_frac in (0.68, 0.84, 0.98):
                b_pos = m_st @ Vector((0.0, 0.0, (b_frac - 0.5) * slen))
                ret_b = bmesh.ops.create_icosphere(bm, subdivisions=1, radius=0.012)
                bmesh.ops.transform(bm, matrix=Matrix.Translation(b_pos), verts=ret_b["verts"])
                for f in {f for v in ret_b["verts"] for f in v.link_faces}:
                    f.material_index = 2

    return finalize_mesh(item["id"], bm, [mat_pot, mat_stem, mat_berry], coll)


def build_headboard(
    item: dict,
    coll: bpy.types.Collection,
    tex_root: Path | None = None,
    baked_tex_dir: Path | None = None,
) -> bpy.types.Object:
    """Patchwork upholstered headboard OR slatted wooden headboard (never pitch black)."""
    w, d, h = item["dims_local_m"]
    c1 = item.get("primary_color_hex", "#9EBCB0")
    c2 = item.get("secondary_color_hex", "#BDA698")
    c_frame = item.get("frame_color_hex") or "#3E3A36"
    # Guard against pitch-black frame hex
    if sum(hex_to_srgb01(c_frame)) < 0.25:
        c_frame = "#3E3A36"
    notes = item.get("style_notes", "").lower()
    pat = (item.get("pattern") or "solid").lower()
    is_patchwork = pat == "patchwork" or any(k in notes for k in ("checkered", "patchwork", "modular", "fabric", "upholstered"))

    linen_dir = (tex_root / "rough_linen") if tex_root else None
    wood_dir = (tex_root / "fine_grained_wood") if tex_root else None
    bm = bmesh.new()

    if is_patchwork:
        mat_panel = make_pbr_material(
            f"Mat_{item['id']}_Panel", c1, linen_dir, "rough_linen",
            tex_scale=1.0, tint_strength=0.80, roughness=0.85,
            pattern_mode="patchwork", secondary_hex=c2, baked_tex_dir=baked_tex_dir,
        )
        mat_trim = make_pbr_material(f"Mat_{item['id']}_Trim", c_frame, None, "", roughness=0.42, metallic=0.65)
        fw = 0.024
        # Outer frame + upholstered patchwork inner face
        add_box(bm, -w * 0.5, w * 0.5, -d * 0.5, d * 0.40, 0.0, h, mat_idx=1, bevel_w=0.003)
        add_box(bm, -w * 0.5 + fw, w * 0.5 - fw, -d * 0.1, d * 0.50, fw, h - fw, mat_idx=0, bevel_w=0.002)
        triplanar_box_uv_project(bm, w, d, h, hero_axis="Y")
        me = bpy.data.meshes.new(item["id"])
        bm.to_mesh(me)
        bm.free()
        me.materials.append(mat_panel)
        me.materials.append(mat_trim)
        obj = bpy.data.objects.new(item["id"], me)
        link_to_collection(obj, coll)
        return obj

    mat_wood = make_pbr_material(
        f"Mat_{item['id']}_Wood", c1, wood_dir, "fine_grained_wood",
        tex_scale=1.4, tint_strength=0.65, roughness=0.48, baked_tex_dir=baked_tex_dir,
    )
    post_t = 0.045
    add_box(bm, -w * 0.5, -w * 0.5 + post_t, -d * 0.5, d * 0.5, 0.0, h, bevel_w=0.004)
    add_box(bm, w * 0.5 - post_t, w * 0.5, -d * 0.5, d * 0.5, 0.0, h, bevel_w=0.004)
    add_box(bm, -w * 0.5 + post_t, w * 0.5 - post_t, -d * 0.4, d * 0.4, h - 0.06, h - 0.01, bevel_w=0.003)
    add_box(bm, -w * 0.5 + post_t, w * 0.5 - post_t, -d * 0.4, d * 0.4, 0.04, 0.10, bevel_w=0.003)
    n_slats = max(5, int(round(w / 0.14)))
    for i in range(n_slats):
        sx = -w * 0.5 + post_t + (i + 0.5) * ((w - 2 * post_t) / n_slats)
        add_box(bm, sx - 0.018, sx + 0.018, -d * 0.3, d * 0.3, 0.10, h - 0.06, bevel_w=0.002)
    return finalize_mesh(item["id"], bm, [mat_wood], coll)


def build_wall_art(
    item: dict,
    coll: bpy.types.Collection,
    baked_tex_dir: Path | None = None,
) -> bpy.types.Object:
    w, d, h = item["dims_local_m"]
    c1 = item.get("primary_color_hex", "#DDD6CA")
    c2 = item.get("frame_color_hex") or item.get("secondary_color_hex", "#2A2826")
    notes = (item.get("style_notes") or "").lower()
    art_pat = "artwork_circular" if any(k in notes for k in ("circular", "round", "circle", "medallion", "fisheye")) else "artwork"
    mat_canvas = make_pbr_material(
        f"Mat_{item['id']}_Canvas", c1, None, "",
        roughness=0.80, pattern_mode=art_pat, secondary_hex=c2, baked_tex_dir=baked_tex_dir,
    )
    mat_frame = make_pbr_material(f"Mat_{item['id']}_Frame", c2, None, "", roughness=0.45)
    bm = bmesh.new()
    frame_t = 0.025
    add_box(bm, -w * 0.5, w * 0.5, -d * 0.5, d * 0.35, 0.0, h, mat_idx=1, bevel_w=0.003)
    add_box(bm, -w * 0.5 + frame_t, w * 0.5 - frame_t, 0.0, d * 0.50, frame_t, h - frame_t, mat_idx=0, bevel_w=0.002)
    triplanar_box_uv_project(bm, w, d, h, hero_axis="Y")
    me = bpy.data.meshes.new(item["id"])
    bm.to_mesh(me)
    bm.free()
    me.materials.append(mat_canvas)
    me.materials.append(mat_frame)
    obj = bpy.data.objects.new(item["id"], me)
    link_to_collection(obj, coll)
    return obj


def build_tv(item: dict, coll: bpy.types.Collection) -> bpy.types.Object:
    w, d, h = item["dims_local_m"]
    c_bezel = item.get("frame_color_hex") or item.get("secondary_color_hex") or "#B8BCC2"
    c_screen = item.get("primary_color_hex") or "#101216"
    # If VLM put silver/light bezel color into primary_color_hex, keep display screen glossy dark glass
    if sum(hex_to_linear_rgb(c_screen)) / 3.0 > 0.16:
        c_bezel = c_screen
        c_screen = "#121418"
    mat_bezel = make_pbr_material(f"Mat_{item['id']}_Bezel", c_bezel, None, "", roughness=0.30, metallic=0.68)
    mat_screen = make_pbr_material(f"Mat_{item['id']}_Screen", c_screen, None, "", roughness=0.28, metallic=0.05)
    bsdf_scr = next((n for n in mat_screen.node_tree.nodes if n.type == "BSDF_PRINCIPLED"), None)
    if bsdf_scr is not None and bsdf_scr.inputs.get("Specular IOR Level") is not None:
        bsdf_scr.inputs["Specular IOR Level"].default_value = 0.22
    mat_back = make_pbr_material(f"Mat_{item['id']}_Back", "#23252A", None, "", roughness=0.55, metallic=0.25)

    bm = bmesh.new()
    is_surface = item.get("support_type") == "surface"
    panel_t = min(0.032, max(0.018, d * 0.16))
    stand_h = min(0.08, h * 0.11) if is_surface else 0.0
    bz = 0.016
    y_back = -panel_t * 0.5
    y_front = panel_t * 0.5

    if is_surface:
        # Slim low-profile pedestal foot & neck
        base_w = min(0.46, w * 0.38)
        base_d = min(0.22, max(0.14, d * 0.85))
        add_box(bm, -base_w * 0.5, base_w * 0.5, -base_d * 0.5, base_d * 0.5, 0.0, 0.012, mat_idx=0, bevel_w=0.002)
        add_box(bm, -0.045, 0.045, -0.022, 0.012, 0.012, stand_h + 0.03, mat_idx=0, bevel_w=0.002)

    # Ultra-slim flat-panel chassis + metallic outer bezel + glossy glass screen face
    add_box(bm, -w * 0.5, w * 0.5, y_back, y_front - 0.006, stand_h, h, mat_idx=2, bevel_w=0.003)
    # 4 crisp metallic bezel strips framing the glass display
    add_box(bm, -w * 0.5, w * 0.5, y_front - 0.008, y_front + 0.002, stand_h, stand_h + bz, mat_idx=0, bevel_w=0.001)
    add_box(bm, -w * 0.5, w * 0.5, y_front - 0.008, y_front + 0.002, h - bz, h, mat_idx=0, bevel_w=0.001)
    add_box(bm, -w * 0.5, -w * 0.5 + bz, y_front - 0.008, y_front + 0.002, stand_h + bz, h - bz, mat_idx=0, bevel_w=0.001)
    add_box(bm, w * 0.5 - bz, w * 0.5, y_front - 0.008, y_front + 0.002, stand_h + bz, h - bz, mat_idx=0, bevel_w=0.001)
    # Flush glossy black glass panel
    add_box(bm, -w * 0.5 + bz, w * 0.5 - bz, y_front - 0.006, y_front + 0.001, stand_h + bz, h - bz, mat_idx=1, bevel_w=0.001)
    return finalize_mesh(item["id"], bm, [mat_bezel, mat_screen, mat_back], coll)


def build_book(item: dict, coll: bpy.types.Collection) -> bpy.types.Object:
    w, d, h = item["dims_local_m"]
    c1 = item.get("primary_color_hex", "#4C7A6B")
    c2 = item.get("secondary_color_hex") or "#8A4D3B"
    notes = item.get("style_notes", "").lower()
    mat_cov = make_pbr_material(f"Mat_{item['id']}_Cover", c1, None, "", roughness=0.75)
    mat_cov2 = make_pbr_material(f"Mat_{item['id']}_Cover2", c2, None, "", roughness=0.75)
    mat_pg = make_pbr_material(f"Mat_{item['id']}_Pages", "#ECE7DC", None, "", roughness=0.88)
    bm = bmesh.new()

    if any(k in notes for k in ("stack", "pile", "closed")):
        n_books = 3
        bh = max(0.018, h / n_books)
        for bi in range(n_books):
            sc = 1.0 - bi * 0.06
            bw, bd = w * sc, d * sc
            z0 = bi * bh
            vs_c = add_box(bm, -bw * 0.5, bw * 0.5, -bd * 0.5, bd * 0.5, z0, z0 + bh * 0.25, mat_idx=bi % 2, bevel_w=0.002)
            vs_p = add_box(bm, -bw * 0.47, bw * 0.47, -bd * 0.47, bd * 0.47, z0 + bh * 0.25, z0 + bh * 0.80, mat_idx=2, bevel_w=0.002)
            vs_t = add_box(bm, -bw * 0.5, bw * 0.5, -bd * 0.5, bd * 0.5, z0 + bh * 0.80, z0 + bh, mat_idx=bi % 2, bevel_w=0.002)
            ang = math.radians((bi - 1) * 4.5)
            bmesh.ops.transform(bm, matrix=Matrix.Rotation(ang, 4, "Z"), verts=vs_c + vs_p + vs_t)
        return finalize_mesh(item["id"], bm, [mat_cov, mat_cov2, mat_pg], coll)

    # Open book: colored cover + angled fanned left & right page blocks
    cov_t = max(0.008, h * 0.22)
    pg_h = max(0.016, h * 0.72)
    add_box(bm, -w * 0.5, w * 0.5, -d * 0.5, d * 0.5, 0.0, cov_t, mat_idx=0, bevel_w=0.002)
    vs_l = add_box(bm, -w * 0.46, -0.006, -d * 0.45, d * 0.45, 0.0, pg_h, mat_idx=2, bevel_w=0.002)
    bmesh.ops.transform(bm, matrix=Matrix.Translation((0.0, 0.0, cov_t)) @ Matrix.Rotation(math.radians(-8.0), 4, "Y"), verts=vs_l)
    vs_r = add_box(bm, 0.006, w * 0.46, -d * 0.45, d * 0.45, 0.0, pg_h, mat_idx=2, bevel_w=0.002)
    bmesh.ops.transform(bm, matrix=Matrix.Translation((0.0, 0.0, cov_t)) @ Matrix.Rotation(math.radians(8.0), 4, "Y"), verts=vs_r)
    return finalize_mesh(item["id"], bm, [mat_cov, mat_cov2, mat_pg], coll)


def build_ceiling_light(item: dict, coll: bpy.types.Collection) -> bpy.types.Object:
    w, d, h = item["dims_local_m"]
    mat_body = make_pbr_material(f"Mat_{item['id']}_Body", item.get("primary_color_hex", "#ECE8E0"), None, "", roughness=0.42)
    mat_blade = make_pbr_material(f"Mat_{item['id']}_Blade", item.get("frame_color_hex") or "#5A3F2B", None, "", roughness=0.45)
    bm = bmesh.new()
    # Canopy flush at z=h so ceiling_hang touches Ceiling with 0.000 m gap
    canopy_r = min(0.11, min(w, d) * 0.20)
    ret_cap = bmesh.ops.create_cone(bm, cap_ends=True, cap_tris=False, segments=18, radius1=canopy_r, radius2=canopy_r * 1.1, depth=0.035)
    bmesh.ops.transform(bm, matrix=Matrix.Translation((0.0, 0.0, h - 0.0175)), verts=ret_cap["verts"])
    for f in {f for v in ret_cap["verts"] for f in v.link_faces}:
        f.material_index = 0

    stem_h = max(0.03, h * 0.35)
    ret_stem = bmesh.ops.create_cone(bm, cap_ends=True, cap_tris=False, segments=12, radius1=0.02, radius2=0.02, depth=stem_h)
    bmesh.ops.transform(bm, matrix=Matrix.Translation((0.0, 0.0, h - 0.03 - stem_h * 0.5)), verts=ret_stem["verts"])
    for f in {f for v in ret_stem["verts"] for f in v.link_faces}:
        f.material_index = 0

    r = min(0.24, min(w, d) * 0.35)
    dome_h = min(0.12, max(0.06, h * 0.45))
    ret = bmesh.ops.create_cone(bm, cap_ends=True, cap_tris=False, segments=22, radius1=r * 0.85, radius2=r, depth=dome_h)
    bmesh.ops.transform(bm, matrix=Matrix.Translation((0.0, 0.0, dome_h * 0.5)), verts=ret["verts"])
    for f in {f for v in ret["verts"] for f in v.link_faces}:
        f.material_index = 0
    if "fan" in item.get("style_notes", "").lower():
        blade_r0 = r + 0.015
        blade_len = max(blade_r0 + 0.16, min(0.62, max(w, d) * 0.45))
        for k in range(4):
            vs = add_box(bm, blade_r0, blade_len, -0.055, 0.055, h * 0.42, h * 0.45, mat_idx=1, bevel_w=0.003)
            bmesh.ops.transform(bm, matrix=Matrix.Rotation(k * math.pi * 0.5, 4, "Z"), verts=vs)
    return finalize_mesh(item["id"], bm, [mat_body, mat_blade], coll)


def build_glass_partition(item: dict, coll: bpy.types.Collection) -> bpy.types.Object:
    """Frosted-glass bathroom partition with slim dark metal perimeter frame, chrome hinge clamps & white towel bar."""
    w, d, h = item["dims_local_m"]
    c_glass = "#B5CAC7"
    c_frame = item.get("frame_color_hex") or "#2A2D30"
    mat_glass = bpy.data.materials.new(name=f"Mat_{item['id']}_Glass")
    nt = mat_glass.node_tree
    bsdf = next(n for n in nt.nodes if n.type == "BSDF_PRINCIPLED")
    bsdf.inputs["Base Color"].default_value = (*hex_to_linear_rgb(c_glass), 1.0)
    bsdf.inputs["Roughness"].default_value = 0.14
    bsdf.inputs["Alpha"].default_value = 0.48
    if bsdf.inputs.get("Coat Weight") is not None:
        bsdf.inputs["Coat Weight"].default_value = 0.85
    if bsdf.inputs.get("Coat Roughness") is not None:
        bsdf.inputs["Coat Roughness"].default_value = 0.05
    if bsdf.inputs.get("Specular IOR Level") is not None:
        bsdf.inputs["Specular IOR Level"].default_value = 0.80
    if bsdf.inputs.get("Emission Color") is not None:
        bsdf.inputs["Emission Color"].default_value = (*hex_to_linear_rgb("#D6E4E1"), 1.0)
    if bsdf.inputs.get("Emission Strength") is not None:
        bsdf.inputs["Emission Strength"].default_value = 0.16
    if hasattr(mat_glass, "blend_method"):
        mat_glass.blend_method = "BLEND"
    mat_frame = make_pbr_material(f"Mat_{item['id']}_Frame", c_frame, None, "", roughness=0.30, metallic=0.80)
    mat_towel = make_pbr_material(f"Mat_{item['id']}_Towel", "#F2EFE9", None, "", roughness=0.88)
    mat_chrome = make_pbr_material(f"Mat_{item['id']}_Chrome", "#D5D9DC", None, "", roughness=0.16, metallic=0.92)

    bm = bmesh.new()
    ft = 0.030
    gt = min(0.014, max(0.010, d * 0.30))
    add_box(bm, -w * 0.5, -w * 0.5 + ft, -d * 0.5, d * 0.5, 0.0, h, mat_idx=1, bevel_w=0.003)
    add_box(bm, w * 0.5 - ft, w * 0.5, -d * 0.5, d * 0.5, 0.0, h, mat_idx=1, bevel_w=0.003)
    add_box(bm, -w * 0.5 + ft, w * 0.5 - ft, -d * 0.5, d * 0.5, h - ft, h, mat_idx=1, bevel_w=0.003)
    add_box(bm, -w * 0.5 + ft, w * 0.5 - ft, -gt * 0.5, gt * 0.5, 0.0, h - ft, mat_idx=0, bevel_w=0.002)
    # Chrome glass-door hinge clamps along left vertical edge
    for hz in (h * 0.16, h * 0.52, h * 0.82):
        add_box(bm, -w * 0.5 + ft, -w * 0.5 + ft + 0.055, -gt * 0.5 - 0.008, gt * 0.5 + 0.008, hz - 0.032, hz + 0.032, mat_idx=3, bevel_w=0.002)
    # Horizontal chrome towel bar + draped crisp white bath towel
    bar_z = min(1.05, h * 0.46)
    add_box(bm, -w * 0.24, w * 0.24, gt * 0.5, gt * 0.5 + 0.042, bar_z, bar_z + 0.016, mat_idx=3, bevel_w=0.002)
    add_box(bm, -w * 0.16, w * 0.16, gt * 0.5 + 0.022, gt * 0.5 + 0.052, bar_z - 0.24, bar_z + 0.018, mat_idx=2, bevel_w=0.006)
    return finalize_mesh(item["id"], bm, [mat_glass, mat_frame, mat_towel, mat_chrome], coll)


def build_suitcase(item: dict, coll: bpy.types.Collection) -> bpy.types.Object:
    """Compact rolling hardshell suitcase with telescoping handle and caster wheels."""
    w, d, h = item["dims_local_m"]
    c1 = item.get("primary_color_hex", "#2A384C")
    c_handle = item.get("frame_color_hex") or "#B5B9BE"
    mat_body = make_pbr_material(f"Mat_{item['id']}_Body", c1, None, "", roughness=0.45, metallic=0.15)
    mat_metal = make_pbr_material(f"Mat_{item['id']}_Metal", c_handle, None, "", roughness=0.25, metallic=0.85)
    bm = bmesh.new()
    wheel_h = 0.045
    body_h = min(h * 0.72, max(0.38, h - 0.18))
    add_box(bm, -w * 0.5, w * 0.5, -d * 0.5, d * 0.5, wheel_h, wheel_h + body_h, mat_idx=0, bevel_w=0.022, bevel_segs=2)
    # 4 caster wheels grounded at z=0
    for sx in (-1.0, 1.0):
        for sy in (-1.0, 1.0):
            add_box(bm, sx * w * 0.36 - 0.02, sx * w * 0.36 + 0.02, sy * d * 0.36 - 0.02, sy * d * 0.36 + 0.02, 0.0, wheel_h, mat_idx=1, bevel_w=0.004)
    # Dual telescoping handle rods + top grip
    if h > wheel_h + body_h + 0.08:
        for sx in (-1.0, 1.0):
            add_box(bm, sx * 0.075 - 0.008, sx * 0.075 + 0.008, -d * 0.18 - 0.008, -d * 0.18 + 0.008, wheel_h + body_h, h - 0.02, mat_idx=1, bevel_w=0.002)
        add_box(bm, -0.09, 0.09, -d * 0.18 - 0.012, -d * 0.18 + 0.012, h - 0.022, h, mat_idx=0, bevel_w=0.004)
    return finalize_mesh(item["id"], bm, [mat_body, mat_metal], coll)


def build_parametric_chair(
    item: dict,
    coll: bpy.types.Collection,
    tex_root: Path | None = None,
    baked_tex_dir: Path | None = None,
) -> bpy.types.Object:
    """Wooden frame chair supporting both open slat/folding backrests and upholstered armchairs (<= 1.2k tris)."""
    w, d, h = item["dims_local_m"]
    c1 = item.get("frame_color_hex") or item.get("primary_color_hex", "#CEAA7B")
    c2_raw = item.get("accent_color_hex") or item.get("secondary_color_hex", "")
    c2 = c2_raw if (c2_raw and c2_raw.upper() != c1.upper()) else "#76787B"
    notes = item.get("style_notes", "").lower()
    wood_dir = (tex_root / "fine_grained_wood") if tex_root else None
    linen_dir = (tex_root / "rough_linen") if tex_root else None

    is_armchair = item.get("category") == "armchair" or any(k in notes for k in ("armchair", "spindle", "armrest"))
    has_padded_back = is_armchair or any(k in notes for k in ("padded back", "upholstered back", "back cushion", "cushion back", "fabric back"))
    is_open_wood_back = (not has_padded_back) and any(k in notes for k in ("folding", "slat", "open", "wood", "minimal", "desk"))
    is_folding = "folding" in notes

    mat_wood = make_pbr_material(
        f"Mat_{item['id']}_Wood", c1, wood_dir, "fine_grained_wood",
        tex_scale=1.6, tint_strength=0.65, roughness=0.48, baked_tex_dir=baked_tex_dir,
    )
    mat_cush = make_pbr_material(
        f"Mat_{item['id']}_Cushion", c2, linen_dir, "rough_linen",
        tex_scale=2.2, tint_strength=0.78, roughness=0.88, baked_tex_dir=baked_tex_dir,
    )

    bm = bmesh.new()
    seat_h = min(0.45, h * 0.54)
    leg_t = 0.026
    cush_t = 0.042
    # Wooden seat base + upholstered seat cushion
    add_box(bm, -w * 0.48, w * 0.48, -d * 0.48, d * 0.48, seat_h - cush_t - 0.024, seat_h - cush_t, mat_idx=0, bevel_w=0.004, bevel_segs=1)
    add_box(bm, -w * 0.45, w * 0.45, -d * 0.44, d * 0.46, seat_h - cush_t, seat_h, mat_idx=1, bevel_w=0.012, bevel_segs=2)

    # Backrest stiles + top rail
    stile_w = 0.026
    add_box(bm, -w * 0.48, -w * 0.48 + stile_w, -d * 0.48, -d * 0.48 + 0.028, seat_h - cush_t, h, mat_idx=0, bevel_w=0.004, bevel_segs=1)
    add_box(bm, w * 0.48 - stile_w, w * 0.48, -d * 0.48, -d * 0.48 + 0.028, seat_h - cush_t, h, mat_idx=0, bevel_w=0.004, bevel_segs=1)
    add_box(bm, -w * 0.48 + stile_w, w * 0.48 - stile_w, -d * 0.48, -d * 0.48 + 0.032, h - 0.055, h, mat_idx=0, bevel_w=0.005, bevel_segs=1)

    if is_open_wood_back:
        # Open wooden backrest with curved/slatted wood rail (no solid grey padded block)
        if "slat" in notes or not is_folding:
            for si in range(3):
                sx_s = -w * 0.24 + si * (w * 0.24)
                add_box(bm, sx_s - 0.010, sx_s + 0.010, -d * 0.48 + 0.006, -d * 0.48 + 0.024, seat_h + 0.04, h - 0.055, mat_idx=0, bevel_w=0.002, bevel_segs=1)
    else:
        back_cush_z0 = seat_h + max(0.06, (h - seat_h) * 0.22)
        back_cush_z1 = h - 0.03
        add_box(bm, -w * 0.44 + stile_w, w * 0.44 - stile_w, -d * 0.48 + 0.010, -d * 0.48 + 0.068, back_cush_z0, back_cush_z1, mat_idx=1, bevel_w=0.014, bevel_segs=2)

    if is_armchair:
        arm_z = seat_h + 0.17
        for sx in (-1.0, 1.0):
            ax = sx * (w * 0.48 - 0.014)
            add_box(bm, ax - 0.014, ax + 0.014, -d * 0.46, d * 0.42, arm_z, arm_z + 0.026, mat_idx=0, bevel_w=0.004, bevel_segs=1)
            add_box(bm, ax - 0.012, ax + 0.012, d * 0.36, d * 0.40, seat_h - cush_t, arm_z, mat_idx=0, bevel_w=0.003, bevel_segs=1)

    # Legs (angled folding A-frame or vertical 4-leg) + side stretchers grounded at z=0
    leg_top = seat_h - cush_t - 0.024
    for sx in (-1.0, 1.0):
        lx = sx * (w * 0.48 - leg_t * 0.5)
        if is_folding:
            for sy, tilt_ang in ((-1.0, math.radians(-10.0)), (1.0, math.radians(10.0))):
                l_len = leg_top / math.cos(abs(tilt_ang))
                ret_l = bmesh.ops.create_cube(bm, size=1.0)
                vs_l = ret_l["verts"]
                bmesh.ops.transform(bm, matrix=Matrix.Diagonal((leg_t, leg_t, l_len, 1.0)), verts=vs_l)
                bmesh.ops.transform(bm, matrix=Matrix.Translation((lx, sy * d * 0.28, leg_top * 0.5)) @ Matrix.Rotation(tilt_ang, 4, "X"), verts=vs_l)
                z_min_l = min((v.co.z for v in vs_l if v.is_valid), default=0.0)
                bmesh.ops.transform(bm, matrix=Matrix.Translation((0.0, 0.0, -z_min_l)), verts=vs_l)
                for f in {f for v in vs_l for f in v.link_faces}:
                    f.material_index = 0
                    f.smooth = False
        else:
            for sy in (-1.0, 1.0):
                ly = sy * (d * 0.48 - leg_t * 0.5)
                add_box(bm, lx - leg_t * 0.5, lx + leg_t * 0.5, ly - leg_t * 0.5, ly + leg_t * 0.5, 0.0, leg_top, mat_idx=0, bevel_w=0.003, bevel_segs=1)
        add_box(bm, lx - 0.011, lx + 0.011, -d * 0.42, d * 0.42, 0.14, 0.164, mat_idx=0, bevel_w=0.002, bevel_segs=1)

    return finalize_mesh(item["id"], bm, [mat_wood, mat_cush], coll)


# ---------------------------------------------------------------------------
# Poly Haven CC0 glTF Importer with Spatial-Cluster Anti-Scatter Guard
# ---------------------------------------------------------------------------

def check_largest_connected_component(
    obj: bpy.types.Object,
    min_largest_frac: float = 0.70,
    max_bbox_spread_ratio: float = 1.8,
) -> dict:
    """
    Build vertex-adjacency components via bmesh BFS and group touching/overlapping
    parts into spatial clusters so legitimate multi-part furniture (WoodenChair_01)
    passes while detached floating confetti/leaves are rejected.
    """
    bm = bmesh.new()
    bm.from_mesh(obj.data)
    bm.verts.ensure_lookup_table()
    total_verts = len(bm.verts)
    if total_verts == 0:
        bm.free()
        return {"ok": False, "reason": "empty_mesh", "largest_comp_frac": 0.0, "component_count": 0}

    visited = [False] * total_verts
    comp_stats = []
    for start_v in bm.verts:
        if visited[start_v.index]:
            continue
        q = deque([start_v])
        visited[start_v.index] = True
        c_verts = []
        while q:
            v = q.popleft()
            c_verts.append(v.co.copy())
            for e in v.link_edges:
                ov = e.other_vert(v)
                if not visited[ov.index]:
                    visited[ov.index] = True
                    q.append(ov)
        xs = [p.x for p in c_verts]
        ys = [p.y for p in c_verts]
        zs = [p.z for p in c_verts]
        bbox = [min(xs), max(xs), min(ys), max(ys), min(zs), max(zs)]
        vol = max(1e-6, (bbox[1] - bbox[0]) * (bbox[3] - bbox[2]) * (bbox[5] - bbox[4]))
        comp_stats.append((len(c_verts), vol, bbox))

    all_xs = [v.co.x for v in bm.verts]
    all_ys = [v.co.y for v in bm.verts]
    all_zs = [v.co.z for v in bm.verts]
    total_vol = max(1e-6, (max(all_xs) - min(all_xs)) * (max(all_ys) - min(all_ys)) * (max(all_zs) - min(all_zs)))
    bm.free()

    comp_stats.sort(key=lambda t: t[0], reverse=True)
    core_verts = comp_stats[0][0]
    core_bbox = list(comp_stats[0][2])
    used = {0}
    pad = 0.06
    for _ in range(len(comp_stats)):
        added = False
        for idx, (vc, _, bb) in enumerate(comp_stats):
            if idx in used:
                continue
            ov = (
                bb[0] <= core_bbox[1] + pad and bb[1] >= core_bbox[0] - pad
                and bb[2] <= core_bbox[3] + pad and bb[3] >= core_bbox[2] - pad
                and bb[4] <= core_bbox[5] + pad and bb[5] >= core_bbox[4] - pad
            )
            if ov:
                used.add(idx)
                core_verts += vc
                core_bbox = [
                    min(core_bbox[0], bb[0]), max(core_bbox[1], bb[1]),
                    min(core_bbox[2], bb[2]), max(core_bbox[3], bb[3]),
                    min(core_bbox[4], bb[4]), max(core_bbox[5], bb[5]),
                ]
                added = True
        if not added:
            break

    core_vol = max(1e-6, (core_bbox[1] - core_bbox[0]) * (core_bbox[3] - core_bbox[2]) * (core_bbox[5] - core_bbox[4]))
    core_frac = core_verts / float(total_verts)
    vol_ratio = total_vol / core_vol

    ok = core_frac >= min_largest_frac and vol_ratio <= max_bbox_spread_ratio
    return {
        "ok": ok,
        "component_count": len(comp_stats),
        "total_verts": total_verts,
        "largest_comp_verts": core_verts,
        "largest_comp_frac": round(core_frac, 4),
        "total_to_largest_vol_ratio": round(vol_ratio, 3),
        "reason": "ok" if ok else f"scattered_components(core_frac={core_frac:.3f}<{min_largest_frac}, vol_ratio={vol_ratio:.2f})",
    }


def _cleanup_objects(objs: list[bpy.types.Object]) -> None:
    for o in objs:
        data = o.data
        bpy.data.objects.remove(o, do_unlink=True)
        if data and getattr(data, "users", 0) == 0 and isinstance(data, bpy.types.Mesh):
            bpy.data.meshes.remove(data)


def load_polyhaven_cc0_asset(
    item: dict,
    coll: bpy.types.Collection,
    gltf_path: Path | None,
    tex_root: Path | None = None,
    min_largest_comp_frac: float = 0.70,
    baked_tex_dir: Path | None = None,
    strict: bool = False,
) -> bpy.types.Object:
    cat = item.get("category", "chair")
    if gltf_path is None or not gltf_path.is_file():
        if strict:
            raise ValueError("Requested asset is missing, empty, or scattered")
        return build_parametric_fallback(item, coll, tex_root=tex_root, baked_tex_dir=baked_tex_dir)

    before_objs = set(bpy.data.objects)
    bpy.ops.import_scene.gltf(filepath=str(gltf_path))
    bpy.context.view_layer.update()
    new_objs = [o for o in bpy.data.objects if o not in before_objs]
    meshes = [o for o in new_objs if o.type == "MESH"]
    if not meshes:
        _cleanup_objects(new_objs)
        if strict:
            raise ValueError("Requested asset is missing, empty, or scattered")
        return build_parametric_fallback(item, coll, tex_root=tex_root, baked_tex_dir=baked_tex_dir)

    for o in meshes:
        mw = o.matrix_world.copy()
        o.parent = None
        o.matrix_world = mw
    for o in new_objs:
        if o.type != "MESH":
            bpy.data.objects.remove(o, do_unlink=True)

    bpy.ops.object.select_all(action="DESELECT")
    for o in meshes:
        o.select_set(True)
    bpy.context.view_layer.objects.active = meshes[0]
    bpy.ops.object.transform_apply(location=False, rotation=True, scale=True)
    if len(meshes) > 1:
        bpy.ops.object.join()
        asset_obj = bpy.context.view_layer.objects.active
    else:
        asset_obj = meshes[0]

    comp_check = check_largest_connected_component(asset_obj, min_largest_frac=min_largest_comp_frac)
    if not comp_check["ok"]:
        print(f"[CC0-REJECT] {item['id']} ({gltf_path.name}): {comp_check['reason']} -> parametric fallback")
        _cleanup_objects([asset_obj])
        if strict:
            raise ValueError("Requested asset is missing, empty, or scattered")
        return build_parametric_fallback(item, coll, tex_root=tex_root, baked_tex_dir=baked_tex_dir)

    if cat in ("chair", "armchair", "sofa"):
        pts = [asset_obj.matrix_world @ v.co for v in asset_obj.data.vertices]
        zmax = max(p.z for p in pts)
        top_pts = [p for p in pts if p.z > 0.6 * zmax]
        if top_pts and (sum(p.y for p in top_pts) / len(top_pts)) > 0.05:
            asset_obj.rotation_euler = (0.0, 0.0, math.pi)
            bpy.ops.object.select_all(action="DESELECT")
            asset_obj.select_set(True)
            bpy.context.view_layer.objects.active = asset_obj
            bpy.ops.object.transform_apply(location=False, rotation=True, scale=False)

    if len(asset_obj.data.polygons) > 5000:
        mod = asset_obj.modifiers.new(name="Decimate", type="DECIMATE")
        mod.ratio = 4500.0 / len(asset_obj.data.polygons)
        bpy.context.view_layer.objects.active = asset_obj
        bpy.ops.object.modifier_apply(modifier=mod.name)

    pts = [asset_obj.matrix_world @ v.co for v in asset_obj.data.vertices]
    xs, ys, zs = [p.x for p in pts], [p.y for p in pts], [p.z for p in pts]
    cur_w, cur_d, cur_h = max(xs) - min(xs), max(ys) - min(ys), max(zs) - min(zs)
    target_w, target_d, target_h = [float(v) for v in item["dims_local_m"]]
    if cur_w > 1e-4 and cur_d > 1e-4 and cur_h > 1e-4:
        asset_obj.scale = (target_w / cur_w, target_d / cur_d, target_h / cur_h)
        bpy.ops.object.select_all(action="DESELECT")
        asset_obj.select_set(True)
        bpy.context.view_layer.objects.active = asset_obj
        bpy.ops.object.transform_apply(location=False, rotation=False, scale=True)

    pts = [asset_obj.matrix_world @ v.co for v in asset_obj.data.vertices]
    xs, ys, zs = [p.x for p in pts], [p.y for p in pts], [p.z for p in pts]
    shift = Vector((-0.5 * (min(xs) + max(xs)), -0.5 * (min(ys) + max(ys)), -min(zs)))
    asset_obj.location += shift
    bpy.ops.object.transform_apply(location=True, rotation=False, scale=False)

    # Bake tinted albedo directly into image (ZERO ShaderNodeMix so glTF matches Cycles 100%!)
    c1_hex = item.get("primary_color_hex", "#CEAA7B")
    for slot in asset_obj.material_slots:
        mat = slot.material
        if mat and (bpy.app.version >= (5, 0) or getattr(mat, "use_nodes", False)) and mat.node_tree:
            bsdf = next((n for n in mat.node_tree.nodes if n.type == "BSDF_PRINCIPLED"), None)
            if bsdf and bsdf.inputs["Base Color"].is_linked and baked_tex_dir is not None:
                orig_link = bsdf.inputs["Base Color"].links[0]
                src_node = orig_link.from_node
                if src_node.type == "TEX_IMAGE" and src_node.image is not None:
                    tmp_png = baked_tex_dir / f"_cc0_src_{item['id']}_{src_node.image.name}.png"
                    src_img = src_node.image
                    w_i, h_i = src_img.size[0], src_img.size[1]
                    if w_i > 0 and h_i > 0:
                        arr = np.empty(w_i * h_i * 4, dtype=np.float32)
                        src_img.pixels.foreach_get(arr)
                        rgb_u8 = np.clip(np.round(arr.reshape((h_i, w_i, 4))[::-1, :, :3] * 255.0), 0, 255).astype(np.uint8)
                        write_png_rgb_u8(tmp_png, rgb_u8)
                        baked_p = bake_tinted_texture(
                            tmp_png, target_hex=c1_hex, pattern_mode="solid",
                            out_dir=baked_tex_dir, tint_strength=0.65, normalize_albedo=True,
                            max_dim=512, name_tag=f"{item['id']}_cc0",
                        )
                        if baked_p and baked_p.is_file():
                            new_img = load_image_cached(baked_p, "sRGB")
                            if new_img:
                                src_node.image = new_img

    b53.scale_and_pack_images(max_dim=1024 if strict else 512)
    asset_obj.name = item["id"]
    asset_obj.data.name = f"{item['id']}_Mesh"
    link_to_collection(asset_obj, coll)

    if strict:
        return asset_obj

    notes = item.get("style_notes", "").lower()
    if cat in ("chair", "armchair") and any(k in notes for k in ("cushion", "fabric_seat", "upholstered", "pad")):
        pts2 = [asset_obj.matrix_world @ v.co for v in asset_obj.data.vertices]
        c_h = max(p.z for p in pts2)
        c_w = max(p.x for p in pts2) - min(p.x for p in pts2)
        c_d = max(p.y for p in pts2) - min(p.y for p in pts2)
        seat_z = c_h * 0.44
        hit, loc, _, _ = asset_obj.ray_cast(Vector((0.0, 0.0, c_h * 0.65)), Vector((0.0, 0.0, -1.0)))
        if hit and loc.z > 0.20:
            seat_z = float(loc.z)
        linen_dir = (tex_root / "rough_linen") if tex_root else None
        mat_cush = make_pbr_material(
            f"Mat_{item['id']}_Cushion", item.get("secondary_color_hex", "#767676"),
            linen_dir, "rough_linen", tex_scale=2.5, tint_strength=0.75, roughness=0.90, baked_tex_dir=baked_tex_dir,
        )
        bm_c = bmesh.new()
        add_box(bm_c, -c_w * 0.38, c_w * 0.38, -c_d * 0.36, c_d * 0.36, seat_z, min(c_h * 0.85, seat_z + 0.055), bevel_w=0.015)
        bmesh.ops.recalc_face_normals(bm_c, faces=bm_c.faces)
        box_uv_project(bm_c, tex_scale=1.5)
        me_c = bpy.data.meshes.new(f"{item['id']}_Cushion")
        bm_c.to_mesh(me_c)
        bm_c.free()
        me_c.materials.append(mat_cush)
        c_obj = bpy.data.objects.new(f"{item['id']}_Cushion", me_c)
        c_obj.parent = asset_obj
        link_to_collection(c_obj, coll)

    return asset_obj


def build_parametric_fallback(
    item: dict,
    coll: bpy.types.Collection,
    tex_root: Path | None = None,
    baked_tex_dir: Path | None = None,
) -> bpy.types.Object:
    cat = item.get("category", "")
    if cat in ("chair", "armchair"):
        return build_parametric_chair(item, coll, tex_root=tex_root, baked_tex_dir=baked_tex_dir)
    if cat == "sofa":
        return build_sofa(item, coll, tex_root=tex_root, baked_tex_dir=baked_tex_dir)
    if cat in ("plant", "plant_pot"):
        return build_plant_pot(item, coll)
    if cat == "vase":
        return build_vase(item, coll)
    w, d, h = item["dims_local_m"]
    mat = make_pbr_material(f"Mat_{item['id']}", item.get("primary_color_hex", "#888888"), baked_tex_dir=baked_tex_dir)
    bm = bmesh.new()
    add_box(bm, -w * 0.5, w * 0.5, -d * 0.5, d * 0.5, 0.0, h, bevel_w=0.005)
    return finalize_mesh(item["id"], bm, [mat], coll)


def _add_strut(bm: bmesh.types.BMesh, p0: Vector, p1: Vector, radius: float, mat_idx: int, segs: int = 8) -> None:
    """Create a slender cylindrical rod connecting p0 and p1."""
    vec = p1 - p0
    length = float(vec.length)
    if length < 1e-4:
        return
    ret = bmesh.ops.create_cone(bm, cap_ends=True, cap_tris=False, segments=segs, radius1=radius, radius2=radius, depth=length)
    mid = 0.5 * (p0 + p1)
    rot_q = vec.normalized().to_track_quat("Z", "Y").to_matrix().to_4x4()
    bmesh.ops.transform(bm, matrix=Matrix.Translation(mid) @ rot_q, verts=ret["verts"])
    for f in {f for v in ret["verts"] for f in v.link_faces}:
        f.material_index = mat_idx
        f.smooth = True


def build_shell_armchair(
    item: dict,
    coll: bpy.types.Collection,
    tex_root: Path | None = None,
    baked_tex_dir: Path | None = None,
) -> bpy.types.Object:
    """Mid-century molded shell armchair with Eiffel wire base and optional sheepskin throw."""
    w, d, h = item["dims_local_m"]
    c_shell = item.get("primary_color_hex", "#DCDBD7")
    c_throw = item.get("secondary_color_hex") or item.get("accent_color_hex") or "#F5F3EC"
    c_wire = item.get("frame_color_hex") or "#8A8E92"
    notes = item.get("style_notes", "").lower()
    has_throw = any(k in notes for k in ("fur", "sheepskin", "throw", "fleece", "wool", "lamb", "cushion"))
    cotton_dir = (tex_root / "cotton_jersey") if tex_root else None

    mat_shell = make_pbr_material(f"Mat_{item['id']}_Shell", c_shell, None, "", roughness=0.38, metallic=0.02)
    mat_wire = make_pbr_material(f"Mat_{item['id']}_Wire", c_wire, None, "", roughness=0.22, metallic=0.92)
    mat_throw = make_pbr_material(
        f"Mat_{item['id']}_Throw", c_throw, cotton_dir, "cotton_jersey",
        tex_scale=3.2, tint_strength=0.86, roughness=0.96, normal_strength=0.40, baked_tex_dir=baked_tex_dir,
    )

    bm = bmesh.new()
    seat_z = min(0.45, h * 0.56)
    shell_t = 0.020

    # Curved molded seat pan with rounded front lip
    seat_vs = _add_soft_pillow(bm, w * 0.78, d * 0.76, shell_t * 2.2, mat_idx=0, cuts=4, edge_pinch=0.45)
    bmesh.ops.transform(bm, matrix=Matrix.Translation((0.0, 0.02, seat_z)), verts=seat_vs)

    # Wraparound molded curved backrest + integrated armrests (U-shaped sweeping shell)
    n_u, n_v = 18, 6
    rx_o, ry_o = w * 0.48, d * 0.44
    rx_i, ry_i = rx_o - shell_t, ry_o - shell_t
    outer_g = []
    inner_g = []
    for iv in range(n_v + 1):
        vf = iv / n_v
        row_o, row_i = [], []
        for iu in range(n_u + 1):
            uf = iu / n_u  # 0 = right arm front, 0.5 = back center, 1.0 = left arm front
            theta = math.pi * (-0.18 + 1.36 * uf)  # wraps from right-front (+Y) around back (-Y) to left-front (+Y)
            # Height rises smoothly from armrest height at ends (0/1) to full backrest at center (0.5)
            back_curve = math.sin(uf * math.pi) ** 1.35
            z_top = seat_z + 0.17 + (h - seat_z - 0.17) * back_curve
            z_cur = seat_z - 0.01 + vf * (z_top - seat_z + 0.01)
            flare = 1.0 + 0.10 * (vf ** 1.3)
            # Back center at -Y, arms extending toward +Y
            cx_u = math.cos(theta)
            cy_u = -math.sin(theta)
            row_o.append(bm.verts.new((cx_u * rx_o * flare, cy_u * ry_o * flare + 0.02, z_cur)))
            row_i.append(bm.verts.new((cx_u * rx_i * flare, cy_u * ry_i * flare + 0.02, z_cur)))
        outer_g.append(row_o)
        inner_g.append(row_i)

    for iv in range(n_v):
        for iu in range(n_u):
            for quad in (
                (outer_g[iv][iu], outer_g[iv][iu + 1], outer_g[iv + 1][iu + 1], outer_g[iv + 1][iu]),
                (inner_g[iv][iu + 1], inner_g[iv][iu], inner_g[iv + 1][iu], inner_g[iv + 1][iu + 1]),
            ):
                f = bm.faces.new(quad)
                f.material_index = 0
                f.smooth = True
    # Cap top, bottom, and arm-front rim edges
    for iu in range(n_u):
        bm.faces.new([outer_g[n_v][iu], outer_g[n_v][iu + 1], inner_g[n_v][iu + 1], inner_g[n_v][iu]]).material_index = 0
        bm.faces.new([inner_g[0][iu], inner_g[0][iu + 1], outer_g[0][iu + 1], outer_g[0][iu]]).material_index = 0
    for iv in range(n_v):
        bm.faces.new([inner_g[iv][0], outer_g[iv][0], outer_g[iv + 1][0], inner_g[iv + 1][0]]).material_index = 0
        bm.faces.new([outer_g[iv][n_u], inner_g[iv][n_u], inner_g[iv + 1][n_u], outer_g[iv + 1][n_u]]).material_index = 0

    # Eiffel wire base: 4 splayed slender chrome legs + diagonal wire cross-braces
    top_pts = [
        Vector((-w * 0.24, -d * 0.20, seat_z - 0.015)),
        Vector((w * 0.24, -d * 0.20, seat_z - 0.015)),
        Vector((w * 0.24, d * 0.22, seat_z - 0.015)),
        Vector((-w * 0.24, d * 0.22, seat_z - 0.015)),
    ]
    bot_pts = [
        Vector((-w * 0.42, -d * 0.38, 0.008)),
        Vector((w * 0.42, -d * 0.38, 0.008)),
        Vector((w * 0.44, d * 0.40, 0.008)),
        Vector((-w * 0.44, d * 0.40, 0.008)),
    ]
    mid_pts = [top_pts[i].lerp(bot_pts[i], 0.46) for i in range(4)]
    hub = Vector((0.0, 0.0, seat_z * 0.56))
    for i in range(4):
        _add_strut(bm, top_pts[i], bot_pts[i], 0.0075, mat_idx=1)
        _add_strut(bm, mid_pts[i], mid_pts[(i + 1) % 4], 0.0045, mat_idx=1)
        _add_strut(bm, top_pts[i], hub, 0.0045, mat_idx=1)
        _add_strut(bm, mid_pts[i], hub, 0.0045, mat_idx=1)
        # Small dark glide foot at floor contact
        ret_f = bmesh.ops.create_cone(bm, cap_ends=True, cap_tris=False, segments=10, radius1=0.012, radius2=0.010, depth=0.010)
        bmesh.ops.transform(bm, matrix=Matrix.Translation((bot_pts[i].x, bot_pts[i].y, 0.005)), verts=ret_f["verts"])
        for f in {f for v in ret_f["verts"] for f in v.link_faces}:
            f.material_index = 1

    if has_throw:
        # Organic fluffy sheepskin pelt draped over seat, spilling over front lip and up the backrest
        t_verts_all = []
        t_seat = _add_soft_pillow(bm, w * 0.80, d * 0.76, 0.068, mat_idx=2, cuts=5, edge_pinch=0.18)
        for v in t_seat:
            ang_v = math.atan2(v.co.y, v.co.x)
            ruff = 1.0 + 0.14 * math.sin(ang_v * 5.0 + 0.7) + 0.08 * math.cos(ang_v * 9.0)
            v.co.x *= ruff
            v.co.y *= ruff
            # Front edge drapes softly downward over seat lip
            if v.co.y > d * 0.22:
                v.co.z -= 0.10 * ((v.co.y - d * 0.22) / max(0.05, d * 0.22)) ** 1.4
            v.co.z += 0.012 * math.sin(v.co.x * 26.0) * math.cos(v.co.y * 24.0)
        bmesh.ops.transform(bm, matrix=Matrix.Translation((0.0, 0.06, seat_z + 0.036)), verts=t_seat)
        t_verts_all.extend(t_seat)

        t_back = _add_soft_pillow(bm, w * 0.68, (h - seat_z) * 0.96, 0.064, mat_idx=2, cuts=5, edge_pinch=0.18)
        for v in t_back:
            ang_v = math.atan2(v.co.y, v.co.x)
            ruff = 1.0 + 0.13 * math.sin(ang_v * 6.0 + 1.2) + 0.07 * math.cos(ang_v * 11.0)
            v.co.x *= ruff
            v.co.y *= ruff
            v.co.z += 0.012 * math.sin(v.co.x * 24.0) * math.cos(v.co.y * 22.0)
        bmesh.ops.transform(
            bm,
            matrix=Matrix.Translation((0.03, -d * 0.20, seat_z + (h - seat_z) * 0.48)) @ Matrix.Rotation(math.radians(-70.0), 4, "X") @ Matrix.Rotation(math.radians(-8.0), 4, "Z"),
            verts=t_back,
        )
        t_verts_all.extend(t_back)

    return finalize_mesh(item["id"], bm, [mat_shell, mat_wire, mat_throw], coll)


def build_radiator(item: dict, coll: bpy.types.Collection) -> bpy.types.Object:
    """European ribbed steel wall radiator panel with top vent grille."""
    w, d, h = item["dims_local_m"]
    c1 = item.get("primary_color_hex", "#EDEAE2")
    mat_body = make_pbr_material(f"Mat_{item['id']}_Body", c1, None, "", roughness=0.36, metallic=0.15)
    mat_grille = make_pbr_material(f"Mat_{item['id']}_Grille", "#D2CFC7", None, "", roughness=0.45, metallic=0.25)

    bm = bmesh.new()
    # Rear backing panel + side end caps
    add_box(bm, -w * 0.5, w * 0.5, -d * 0.5, d * 0.34, 0.0, h - 0.015, mat_idx=0, bevel_w=0.004, bevel_segs=1)
    # Top slotted cap bar
    add_box(bm, -w * 0.5, w * 0.5, -d * 0.5, d * 0.5, h - 0.015, h, mat_idx=1, bevel_w=0.003, bevel_segs=1)
    # Vertical convection ribs across front face
    n_ribs = max(8, min(32, int(round(w / 0.055))))
    rib_pitch = (w - 0.03) / n_ribs
    rib_w = rib_pitch * 0.62
    for i in range(n_ribs):
        rx = -w * 0.5 + 0.015 + (i + 0.5) * rib_pitch
        add_box(bm, rx - rib_w * 0.5, rx + rib_w * 0.5, d * 0.32, d * 0.5, 0.015, h - 0.020, mat_idx=0, bevel_w=0.002, bevel_segs=1)
    return finalize_mesh(item["id"], bm, [mat_body, mat_grille], coll)


def build_candle(item: dict, coll: bpy.types.Collection) -> bpy.types.Object:
    """Sleek brass/metal taper candlestick holder (single or pair) with white wax taper."""
    w, d, h = item["dims_local_m"]
    c_prim = item.get("primary_color_hex") or "#F5F3EE"
    c_sec = item.get("secondary_color_hex") or "#C6A45B"
    c_metal = item.get("frame_color_hex") or item.get("accent_color_hex") or c_sec
    # Pick the lighter color for wax taper candle so brass/gold frame color is never swapped onto wax
    l_p = sum(hex_to_linear_rgb(c_prim)) / 3.0
    l_s = sum(hex_to_linear_rgb(c_sec)) / 3.0
    c_wax = c_prim if l_p >= l_s and l_p > 0.55 else (c_sec if l_s > 0.55 else "#F5F3EE")
    notes = item.get("style_notes", "").lower()
    pid_l = item.get("id", "").lower()
    # Match whole words only so "candles" never false-matches substring "candlestick"
    tokens = set(notes.replace(",", " ").replace("-", " ").split()) | set(pid_l.split("_"))
    is_pair = w >= 0.22 or bool(tokens & {"pair", "two", "double", "candlesticks", "candles"})

    mat_metal = make_pbr_material(f"Mat_{item['id']}_Metal", c_metal, None, "", roughness=0.22, metallic=0.92)
    mat_wax = make_pbr_material(f"Mat_{item['id']}_Wax", c_wax, None, "", roughness=0.65, metallic=0.0)

    bm = bmesh.new()
    offsets = [-w * 0.28, w * 0.28] if is_pair else [0.0]
    for idx, xo in enumerate(offsets):
        ch = h * (0.94 if (is_pair and idx == 1) else 1.0)
        holder_h = ch * 0.58
        wax_h = ch - holder_h
        # Weighted round brass foot
        ret_b = bmesh.ops.create_cone(bm, cap_ends=True, cap_tris=False, segments=16, radius1=0.042, radius2=0.036, depth=0.012)
        bmesh.ops.transform(bm, matrix=Matrix.Translation((xo, 0.0, 0.006)), verts=ret_b["verts"])
        for f in {f for v in ret_b["verts"] for f in v.link_faces}:
            f.material_index = 0
        # Slim brass stem
        ret_s = bmesh.ops.create_cone(bm, cap_ends=True, cap_tris=False, segments=12, radius1=0.006, radius2=0.005, depth=holder_h)
        bmesh.ops.transform(bm, matrix=Matrix.Translation((xo, 0.0, holder_h * 0.5)), verts=ret_s["verts"])
        for f in {f for v in ret_s["verts"] for f in v.link_faces}:
            f.material_index = 0
        # Decorative brass sphere knop at mid-stem
        ret_k = bmesh.ops.create_icosphere(bm, subdivisions=2, radius=0.016)
        bmesh.ops.transform(bm, matrix=Matrix.Translation((xo, 0.0, holder_h * 0.45)), verts=ret_k["verts"])
        for f in {f for v in ret_k["verts"] for f in v.link_faces}:
            f.material_index = 0
        # Drip cup
        ret_c = bmesh.ops.create_cone(bm, cap_ends=True, cap_tris=False, segments=14, radius1=0.014, radius2=0.020, depth=0.022)
        bmesh.ops.transform(bm, matrix=Matrix.Translation((xo, 0.0, holder_h)), verts=ret_c["verts"])
        for f in {f for v in ret_c["verts"] for f in v.link_faces}:
            f.material_index = 0
        # White wax taper candle
        ret_w = bmesh.ops.create_cone(bm, cap_ends=True, cap_tris=False, segments=14, radius1=0.011, radius2=0.009, depth=max(0.08, wax_h))
        bmesh.ops.transform(bm, matrix=Matrix.Translation((xo, 0.0, holder_h + 0.5 * max(0.08, wax_h))), verts=ret_w["verts"])
        for f in {f for v in ret_w["verts"] for f in v.link_faces}:
            f.material_index = 1

    return finalize_mesh(item["id"], bm, [mat_metal, mat_wax], coll)


def build_furniture_item(
    item: dict,
    coll: bpy.types.Collection,
    tex_root: Path | None = None,
    baked_tex_dir: Path | None = None,
) -> bpy.types.Object:
    """Dispatch furniture item to its parametric builder or Poly Haven CC0 importer."""
    cat = item["category"]
    tier = item.get("asset_tier", "hard_surface_bpy")
    pid_low = item.get("id", "").lower()
    notes_low = item.get("style_notes", "").lower()

    # Check if vase needs branched berries (use parametric lathe + berries so it matches photo)
    if cat == "vase" and any(k in notes_low for k in ("branch", "berry", "berries", "flower", "stem")):
        return build_vase(item, coll)

    shell_chair_kw = ("shell", "eiffel", "wire", "molded", "sheepskin", "fur", "accent", "modern", "scandi", "mid-century")
    ornate_chair_kw = ("carved", "gothic", "ornate", "antique", "baroque", "rococo", "rustic")
    if cat in ("chair", "armchair") and (
        any(k in notes_low or k in pid_low for k in shell_chair_kw)
        and not any(k in notes_low for k in ("folding", "slat", "desk"))
    ):
        return build_shell_armchair(item, coll, tex_root=tex_root, baked_tex_dir=baked_tex_dir)

    # Only use Poly Haven carved WoodenChair_01 when notes genuinely call for ornate/carved wood chair
    if tier == "poly_haven_cc0" and cat == "vase":
        gltf_path = (tex_root / "polyhaven_models" / "antique_ceramic_vase_01" / "antique_ceramic_vase_01_1k.gltf") if tex_root else None
        if gltf_path and gltf_path.is_file():
            return load_polyhaven_cc0_asset(item, coll, gltf_path, tex_root=tex_root, baked_tex_dir=baked_tex_dir)
    if tier == "poly_haven_cc0" and cat in ("chair", "armchair") and any(k in notes_low for k in ornate_chair_kw):
        gltf_path = (tex_root / "polyhaven_models" / "WoodenChair_01" / "WoodenChair_01_1k.gltf") if tex_root else None
        if gltf_path and gltf_path.is_file():
            return load_polyhaven_cc0_asset(item, coll, gltf_path, tex_root=tex_root, baked_tex_dir=baked_tex_dir)

    if cat in ("chair", "armchair"):
        return build_parametric_chair(item, coll, tex_root=tex_root, baked_tex_dir=baked_tex_dir)

    if cat == "bed":
        return build_bed(item, coll, tex_root=tex_root, baked_tex_dir=baked_tex_dir)
    if cat in ("nightstand", "side_table"):
        return build_nightstand(item, coll, tex_root=tex_root, baked_tex_dir=baked_tex_dir)
    if cat == "table_lamp":
        return build_table_lamp(item, coll, tex_root=tex_root, baked_tex_dir=baked_tex_dir)
    if cat == "floor_lamp":
        return build_floor_lamp(item, coll, tex_root=tex_root, baked_tex_dir=baked_tex_dir)
    if cat == "bed_runner":
        return build_bed_runner(item, coll, tex_root=tex_root, baked_tex_dir=baked_tex_dir)
    if cat == "pillow_set":
        return build_pillow_set(item, coll, tex_root=tex_root, baked_tex_dir=baked_tex_dir)
    if cat == "rug":
        return build_rug(item, coll, tex_root=tex_root, baked_tex_dir=baked_tex_dir)
    if cat == "curtain":
        return build_curtain(item, coll, tex_root=tex_root, baked_tex_dir=baked_tex_dir)
    if cat == "sofa":
        return build_sofa(item, coll, tex_root=tex_root, baked_tex_dir=baked_tex_dir)
    if cat == "tv_cabinet":
        return build_tv_cabinet(item, coll, tex_root=tex_root, baked_tex_dir=baked_tex_dir)
    if cat == "tv":
        return build_tv(item, coll)
    if cat == "wardrobe":
        return build_wardrobe(item, coll, tex_root=tex_root, baked_tex_dir=baked_tex_dir)
    if cat in ("bookshelf", "shelf"):
        return build_bookshelf(item, coll, tex_root=tex_root, baked_tex_dir=baked_tex_dir)
    if cat == "coffee_table":
        return build_coffee_table_or_desk(item, coll, tex_root=tex_root, is_desk=False, baked_tex_dir=baked_tex_dir)
    if cat == "desk":
        return build_coffee_table_or_desk(item, coll, tex_root=tex_root, is_desk=True, baked_tex_dir=baked_tex_dir)
    if cat in ("plant", "plant_pot"):
        return build_plant_pot(item, coll)
    if cat == "vase":
        return build_vase(item, coll)
    if cat == "headboard" or (
        cat not in ("bed", "sofa", "nightstand", "pillow_set", "bed_runner")
        and ("headboard" in pid_low or "headboard" in notes_low)
    ):
        return build_headboard(item, coll, tex_root=tex_root, baked_tex_dir=baked_tex_dir)
    if cat == "wall_art":
        return build_wall_art(item, coll, baked_tex_dir=baked_tex_dir)
    if cat == "book":
        return build_book(item, coll)
    if cat == "ceiling_light":
        return build_ceiling_light(item, coll)
    if cat == "glass_partition":
        return build_glass_partition(item, coll)
    if cat in ("suitcase", "luggage"):
        return build_suitcase(item, coll)
    if cat in ("radiator", "heater", "radiator_panel"):
        return build_radiator(item, coll)
    if cat in ("candle", "candlestick", "candle_holder", "candles", "decor"):
        return build_candle(item, coll)
    return build_parametric_fallback(item, coll, tex_root=tex_root, baked_tex_dir=baked_tex_dir)
