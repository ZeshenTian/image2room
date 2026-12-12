#!/usr/bin/env python3
"""
Step 2 (Multi-View Frontend): 2D Occupancy-Grid Manhattan Polygon Extractor
with GeoCalib(weights="distorted") Joint Gravity Alignment, Multi-View Ray-Projected Opening Voting,
3-Tier Scale Calibration Priority, 2-Column U-Notch Closure, and Mixed-Aspect Center-Crop Compensation.
"""

from __future__ import annotations

import argparse
import json
import math
import os
import time
from pathlib import Path

os.environ.setdefault("HF_HUB_DISABLE_XET", "1")
os.environ.setdefault("KMP_DUPLICATE_LIB_OK", "TRUE")


def rot_z(theta: float):
    import numpy as np

    c, s = math.cos(theta), math.sin(theta)
    return np.array([[c, -s, 0.0], [s, c, 0.0], [0.0, 0.0, 1.0]], dtype=np.float64)


def get_exif_k_auth(image_path: Path, orig_w: int, orig_h: int) -> dict | None:
    from PIL import Image

    with Image.open(image_path) as im:
        exif = im.getexif()
        equiv = exif.get_ifd(34665).get(41989) if exif else None
    if equiv and 8.0 <= float(equiv) <= 200.0:
        equiv_f = float(equiv)
        hfov_rad = 2.0 * math.atan(
            orig_w * math.hypot(36.0, 24.0) / (2.0 * equiv_f * math.hypot(orig_w, orig_h))
        )
        fx = orig_w / (2.0 * math.tan(hfov_rad / 2.0))
        return {
            "fx_px": float(fx),
            "fy_px": float(fx),
            "cx_px": float(orig_w * 0.5),
            "cy_px": float(orig_h * 0.5),
            "hfov_deg": float(math.degrees(hfov_rad)),
            "focal_source": f"EXIF_35mm_eq_{equiv_f:g}mm",
        }
    return None


def extract_geocalib_per_view(
    image_paths: list[Path], device_str: str = "mps", weights: str = "distorted"
) -> list[dict]:
    import numpy as np
    from PIL import Image
    import torch
    from geocalib import GeoCalib

    device = torch.device(device_str)
    gc = GeoCalib(weights=weights).to(device)
    out_list = []
    for p in image_paths:
        with Image.open(p) as im:
            orig_w, orig_h = im.size
        img_t = gc.load_image(p).to(device)
        if device_str == "mps":
            torch.mps.synchronize()
        t0 = time.perf_counter()
        res = gc.calibrate(img_t, camera_model="radial")
        if device_str == "mps":
            torch.mps.synchronize()
        dt = time.perf_counter() - t0

        cam = res["camera"]
        grav = res["gravity"]
        fx_geo = float(cam.f[0, 0].cpu())
        fy_geo = float(cam.f[0, 1].cpu())
        cx_geo = float(cam.c[0, 0].cpu())
        cy_geo = float(cam.c[0, 1].cpu())
        hfov_geo = math.degrees(float(cam.hfov[0].cpu()))
        k1 = float(cam.k1[0].cpu()) if hasattr(cam, "k1") else 0.0
        k2 = float(cam.dist[0, 1].cpu()) if hasattr(cam, "dist") and cam.dist.shape[-1] > 1 else 0.0
        g_vec = grav.vec3d[0].cpu().numpy().astype(np.float64)
        g_vec /= max(1e-8, np.linalg.norm(g_vec))
        if g_vec[1] > 0:
            g_vec = -g_vec

        exif_k = get_exif_k_auth(p, orig_w, orig_h)
        k_auth = exif_k if exif_k is not None else {
            "fx_px": fx_geo,
            "fy_px": fy_geo,
            "cx_px": cx_geo,
            "cy_px": cy_geo,
            "hfov_deg": hfov_geo,
            "focal_source": f"GeoCalib({weights})",
        }
        out_list.append({
            "image": p.name,
            "path": str(p),
            "orig_size": [orig_w, orig_h],
            "k_auth": k_auth,
            "geocalib": {
                "fx_px": round(fx_geo, 2),
                "fy_px": round(fy_geo, 2),
                "cx_px": round(cx_geo, 2),
                "cy_px": round(cy_geo, 2),
                "hfov_deg": round(hfov_geo, 2),
                "k1": round(k1, 5),
                "k2": round(k2, 5),
                "focal_uncertainty": round(float(res["focal_uncertainty"][0].cpu()), 2),
                "gravity_vec_cam": [round(float(v), 6) for v in g_vec],
                "roll_deg": round(math.degrees(float(grav.roll[0].cpu())), 2),
                "pitch_deg": round(math.degrees(float(grav.pitch[0].cpu())), 2),
                "gravity_uncertainty_deg": round(math.degrees(float(res["gravity_uncertainty"][0].cpu())), 2),
                "infer_s": round(dt, 3),
            },
        })
    return out_list


def fit_planes(pts, voxel_size: float = 0.025, dist_thresh: float = 0.035, max_planes: int = 16) -> list[dict]:
    import numpy as np
    import open3d as o3d

    if len(pts) < 150:
        return []
    pcd = o3d.geometry.PointCloud()
    pcd.points = o3d.utility.Vector3dVector(pts)
    rem = pcd.voxel_down_sample(voxel_size=voxel_size)
    n_tot = len(rem.points)
    planes = []
    for idx in range(max_planes):
        if len(rem.points) < max(120, int(0.015 * n_tot)):
            break
        model, inl = rem.segment_plane(distance_threshold=dist_thresh, ransac_n=3, num_iterations=2000)
        if len(inl) < max(80, int(0.01 * n_tot)):
            break
        n = np.array(model[:3], dtype=np.float64)
        norm = np.linalg.norm(n)
        n /= norm
        in_pts = np.asarray(rem.select_by_index(inl).points)
        planes.append({
            "id": idx,
            "normal": n,
            "d": float(model[3] / norm),
            "inliers": int(len(inl)),
            "pts": in_pts,
            "median": np.median(in_pts, axis=0),
        })
        rem = rem.select_by_index(inl, invert=True)
    return planes


def align_with_geocalib_gravity(pts, c2ws: list, g_cams: list):
    import numpy as np

    up_worlds = []
    for c2w, g_cam in zip(c2ws, g_cams):
        uw = c2w[:3, :3] @ g_cam
        uw /= max(1e-8, np.linalg.norm(uw))
        up_worlds.append(uw)
    up_worlds_arr = np.array(up_worlds)
    up_geo = up_worlds_arr.mean(axis=0)
    up_geo /= max(1e-8, np.linalg.norm(up_geo))
    geo_spread_deg = [
        round(math.degrees(math.acos(np.clip(float(np.dot(u, up_geo)), -1.0, 1.0))), 2)
        for u in up_worlds_arr
    ]

    cam_y_up = np.mean([-c[:3, 1] for c in c2ws], axis=0)
    cam_y_up /= max(1e-8, np.linalg.norm(cam_y_up))
    geo_vs_naive_deg = math.degrees(math.acos(np.clip(float(np.dot(up_geo, cam_y_up)), -1.0, 1.0)))

    planes_raw = fit_planes(pts)
    up_final = up_geo.copy()
    horiz_cands = []
    for p in planes_raw:
        nv = p["normal"].copy()
        if np.dot(nv, up_geo) < 0:
            nv = -nv
        ang = math.degrees(math.acos(np.clip(float(np.dot(nv, up_geo)), -1.0, 1.0)))
        if ang <= 2.5:
            horiz_cands.append((p["inliers"], nv, ang))
    if horiz_cands:
        best_h = max(horiz_cands, key=lambda t: t[0])
        up_final = 0.70 * up_geo + 0.30 * best_h[1]
        up_final /= max(1e-8, np.linalg.norm(up_final))

    fwd0 = np.array([0.0, 0.0, 1.0], dtype=np.float64)
    fwd = fwd0 - np.dot(fwd0, up_final) * up_final
    if np.linalg.norm(fwd) < 1e-6:
        fwd = np.array([1.0, 0.0, 0.0], dtype=np.float64)
    fwd /= np.linalg.norm(fwd)
    right = np.cross(fwd, up_final)
    right /= np.linalg.norm(right)
    fwd = np.cross(up_final, right)
    R_zup = np.stack([right, fwd, up_final], axis=0)

    pts_zup = pts @ R_zup.T
    planes_zup = fit_planes(pts_zup)
    s_cos = s_sin = 0.0
    for p in planes_zup:
        n = p["normal"]
        if abs(n[2]) < 0.25:
            ang = math.atan2(n[1], n[0])
            w = float(p["inliers"])
            s_cos += w * math.cos(4.0 * ang)
            s_sin += w * math.sin(4.0 * ang)
    yaw = 0.25 * math.atan2(s_sin, s_cos)
    while yaw > math.pi / 4.0:
        yaw -= math.pi / 2.0
    while yaw < -math.pi / 4.0:
        yaw += math.pi / 2.0

    R_man = rot_z(-yaw) @ R_zup
    align_info = {
        "geocalib_up_spread_deg": geo_spread_deg,
        "geocalib_max_spread_deg": max(geo_spread_deg) if geo_spread_deg else 0.0,
        "geocalib_vs_naive_cam_up_deg": round(geo_vs_naive_deg, 2),
        "manhattan_yaw_deg": round(math.degrees(yaw), 2),
    }
    return R_man, align_info


def _cluster_coords(vals_with_weights: list[tuple[float, float]], merge_dist: float = 0.40) -> list[float]:
    if not vals_with_weights:
        return []
    items = sorted(vals_with_weights, key=lambda x: x[0])
    clusters: list[list[tuple[float, float]]] = [[items[0]]]
    for v, w in items[1:]:
        cur_mean = sum(x * wt for x, wt in clusters[-1]) / max(1e-8, sum(wt for _, wt in clusters[-1]))
        if abs(v - cur_mean) <= merge_dist:
            clusters[-1].append((v, w))
        else:
            clusters.append([(v, w)])
    return [sum(x * wt for x, wt in cl) / max(1e-8, sum(wt for _, wt in cl)) for cl in clusters]


def _extract_rectilinear_boundary_loop(occ, x_lines: list[float], y_lines: list[float]) -> list[list[float]]:
    nx, ny = occ.shape
    edges: dict[tuple[int, int], list[tuple[int, int]]] = {}

    def add_edge(a: tuple[int, int], b: tuple[int, int]) -> None:
        edges.setdefault(a, []).append(b)

    for ix in range(nx):
        for iy in range(ny):
            if not occ[ix, iy]:
                continue
            if iy == 0 or not occ[ix, iy - 1]:
                add_edge((ix, iy), (ix + 1, iy))
            if ix == nx - 1 or not occ[ix + 1, iy]:
                add_edge((ix + 1, iy), (ix + 1, iy + 1))
            if iy == ny - 1 or not occ[ix, iy + 1]:
                add_edge((ix + 1, iy + 1), (ix, iy + 1))
            if ix == 0 or not occ[ix - 1, iy]:
                add_edge((ix, iy + 1), (ix, iy))

    if not edges:
        return []

    loops: list[list[tuple[int, int]]] = []
    used = set()
    for start in list(edges.keys()):
        for nxt0 in edges[start]:
            if (start, nxt0) in used:
                continue
            loop = [start]
            cur = start
            nxt = nxt0
            used.add((cur, nxt))
            prev_dir = (nxt[0] - cur[0], nxt[1] - cur[1])
            while nxt != start:
                loop.append(nxt)
                cur = nxt
                cands = [cand for cand in edges.get(cur, []) if (cur, cand) not in used]
                if not cands:
                    break
                if len(cands) == 1:
                    nxt = cands[0]
                else:
                    dx, dy = prev_dir
                    right_dir = (dy, -dx)
                    chosen = next((cand for cand in cands if (cand[0] - cur[0], cand[1] - cur[1]) == right_dir), None)
                    nxt = chosen or cands[0]
                used.add((cur, nxt))
                prev_dir = (nxt[0] - cur[0], nxt[1] - cur[1])
            if len(loop) >= 4:
                loops.append(loop)

    def poly_area(pts_xy: list[tuple[float, float]]) -> float:
        a = 0.0
        for i in range(len(pts_xy)):
            x0, y0 = pts_xy[i]
            x1, y1 = pts_xy[(i + 1) % len(pts_xy)]
            a += x0 * y1 - x1 * y0
        return 0.5 * a

    best_poly = []
    best_abs_area = -1.0
    for lp in loops:
        coords = [(x_lines[ix], y_lines[iy]) for ix, iy in lp]
        ar = abs(poly_area(coords))
        if ar > best_abs_area:
            best_abs_area = ar
            best_poly = coords

    if not best_poly:
        return []
    if poly_area(best_poly) < 0:
        best_poly = list(reversed(best_poly))

    simplified = []
    m = len(best_poly)
    for i in range(m):
        p_prev = best_poly[(i - 1) % m]
        p_cur = best_poly[i]
        p_next = best_poly[(i + 1) % m]
        collinear_x = abs(p_prev[0] - p_cur[0]) < 1e-6 and abs(p_cur[0] - p_next[0]) < 1e-6
        collinear_y = abs(p_prev[1] - p_cur[1]) < 1e-6 and abs(p_cur[1] - p_next[1]) < 1e-6
        if not (collinear_x or collinear_y):
            simplified.append([round(p_cur[0], 4), round(p_cur[1], 4)])
    return simplified


def close_unwalled_u_notches(
    occ_grid,
    x_lines: list[float],
    y_lines: list[float],
    px_wall,
    py_wall,
    max_notch_cols: int = 2,
    max_notch_span_m: float = 2.4,
    wall_pts_thresh: int = 120,
) -> tuple[object, int]:
    """
    Close 1-cell and up to max_notch_cols (=2) column/row un-walled U-notches caused by
    bed/furniture occlusion, while preserving real walls (>= wall_pts_thresh) and wide alcoves.
    Checks wall points strictly along the interior flanking arms/core (excluding the outer edge)
    so a continuous back wall never blocks closing a furniture shadow gap.
    """
    rx, ry = occ_grid.shape
    closed_count = 0

    def interior_flank_wall_pts(xa: float, xb: float, ya: float, yb: float, orient: str) -> int:
        # orient: 'x_slot' (flanks along x=xa, x=xb; back wall may be at ya or yb)
        # or 'y_slot' (flanks along y=ya, y=yb) or 'core'
        if orient == "x_slot":
            ym0, ym1 = ya + 0.24, yb - 0.24
            if ym1 <= ym0:
                return 0
            m_y = (py_wall >= ym0) & (py_wall <= ym1)
            m_x = (px_wall >= xa - 0.16) & (px_wall <= xb + 0.16)
            return int((m_x & m_y).sum())
        if orient == "y_slot":
            xm0, xm1 = xa + 0.24, xb - 0.24
            if xm1 <= xm0:
                return 0
            m_x = (px_wall >= xm0) & (px_wall <= xm1)
            m_y = (py_wall >= ya - 0.16) & (py_wall <= yb + 0.16)
            return int((m_x & m_y).sum())
        xm0, xm1 = xa + 0.22, xb - 0.22
        ym0, ym1 = ya + 0.22, yb - 0.22
        if xm1 <= xm0 or ym1 <= ym0:
            return 0
        return int(((px_wall >= xm0) & (px_wall <= xm1) & (py_wall >= ym0) & (py_wall <= ym1)).sum())

    for _ in range(4):
        changed = False
        # 1) Single-cell U-notches (flanked on >= 3 sides)
        for ix in range(rx):
            for iy in range(ry):
                if occ_grid[ix, iy]:
                    continue
                l_occ = ix > 0 and occ_grid[ix - 1, iy]
                r_occ = ix + 1 < rx and occ_grid[ix + 1, iy]
                b_occ = iy > 0 and occ_grid[ix, iy - 1]
                t_occ = iy + 1 < ry and occ_grid[ix, iy + 1]
                n_occ = int(l_occ) + int(r_occ) + int(b_occ) + int(t_occ)
                if n_occ >= 3:
                    orient = "x_slot" if (l_occ and r_occ and not (b_occ and t_occ)) else (
                        "y_slot" if (b_occ and t_occ and not (l_occ and r_occ)) else "core"
                    )
                    span_w = (x_lines[ix + 1] - x_lines[ix]) if orient == "x_slot" else (y_lines[iy + 1] - y_lines[iy])
                    if span_w <= 1.25 and interior_flank_wall_pts(x_lines[ix], x_lines[ix + 1], y_lines[iy], y_lines[iy + 1], orient) < wall_pts_thresh:
                        occ_grid[ix, iy] = True
                        changed = True
                        closed_count += 1

        # 2) Up to max_notch_cols (default 2) consecutive horizontal or vertical un-walled U-notches
        if max_notch_cols >= 2:
            # Horizontal 2-column strip: (ix, iy) and (ix+1, iy)
            for ix in range(rx - 1):
                for iy in range(ry):
                    if occ_grid[ix, iy] or occ_grid[ix + 1, iy]:
                        continue
                    left_occ = ix > 0 and occ_grid[ix - 1, iy]
                    right_occ = ix + 2 < rx and occ_grid[ix + 2, iy]
                    bot_occ = iy > 0 and occ_grid[ix, iy - 1] and occ_grid[ix + 1, iy - 1]
                    top_occ = iy + 1 < ry and occ_grid[ix, iy + 1] and occ_grid[ix + 1, iy + 1]
                    span_x = x_lines[ix + 2] - x_lines[ix]
                    if left_occ and right_occ and (bot_occ or top_occ) and span_x <= max_notch_span_m:
                        if interior_flank_wall_pts(x_lines[ix], x_lines[ix + 2], y_lines[iy], y_lines[iy + 1], "x_slot") < wall_pts_thresh * 2:
                            occ_grid[ix, iy] = True
                            occ_grid[ix + 1, iy] = True
                            changed = True
                            closed_count += 2

            # Vertical 2-row strip: (ix, iy) and (ix, iy+1)
            for ix in range(rx):
                for iy in range(ry - 1):
                    if occ_grid[ix, iy] or occ_grid[ix, iy + 1]:
                        continue
                    bot_occ = iy > 0 and occ_grid[ix, iy - 1]
                    top_occ = iy + 2 < ry and occ_grid[ix, iy + 2]
                    left_occ = ix > 0 and occ_grid[ix - 1, iy] and occ_grid[ix - 1, iy + 1]
                    right_occ = ix + 1 < rx and occ_grid[ix + 1, iy] and occ_grid[ix + 1, iy + 1]
                    span_y = y_lines[iy + 2] - y_lines[iy]
                    if bot_occ and top_occ and (left_occ or right_occ) and span_y <= max_notch_span_m:
                        if interior_flank_wall_pts(x_lines[ix], x_lines[ix + 1], y_lines[iy], y_lines[iy + 2], "y_slot") < wall_pts_thresh * 2:
                            occ_grid[ix, iy] = True
                            occ_grid[ix, iy + 1] = True
                            changed = True
                            closed_count += 2

        if not changed:
            break

    return occ_grid, closed_count


def _simplify_collinear_poly(poly: list[list[float]], tol: float = 1e-4) -> list[list[float]]:
    pts = list(poly)
    for _ in range(3):
        if len(pts) < 4:
            break
        cleaned = []
        n = len(pts)
        for i in range(n):
            p0 = pts[(i - 1) % n]
            p1 = pts[i]
            p2 = pts[(i + 1) % n]
            if math.hypot(p1[0] - p0[0], p1[1] - p0[1]) < tol:
                continue
            dx1, dy1 = p1[0] - p0[0], p1[1] - p0[1]
            dx2, dy2 = p2[0] - p1[0], p2[1] - p1[1]
            l1 = max(1e-9, math.hypot(dx1, dy1))
            l2 = max(1e-9, math.hypot(dx2, dy2))
            cross = abs((dx1 * dy2 - dy1 * dx2) / (l1 * l2))
            dot = (dx1 * dx2 + dy1 * dy2) / (l1 * l2)
            if cross < 1e-3 and dot > 0.0:
                continue
            cleaned.append(p1)
        pts = cleaned
    return [[round(p[0], 4), round(p[1], 4)] for p in pts]


def prune_interior_spurs_and_peninsulas(
    poly_xy: list[list[float]],
    px_wall,
    py_wall,
    min_spur_width_m: float = 1.05,
) -> tuple[list[list[float]], int]:
    """
    Prune thin solid wall spurs/peninsulas (< min_spur_width_m wide) jutting into the
    CCW room interior (two consecutive reflex corners forming a U-intrusion) when they
    lack genuine opposing double-sided wall evidence along their flanks.
    """
    import numpy as np

    if len(poly_xy) < 6:
        return poly_xy, 0

    pts = [[float(p[0]), float(p[1])] for p in poly_xy]
    pruned = 0

    def flank_wall_count(pa: np.ndarray, pb: np.ndarray) -> int:
        d = pb - pa
        L = float(np.linalg.norm(d))
        if L <= 0.55:
            return 0
        t = d / L
        n = np.array([-t[1], t[0]], dtype=np.float64)
        u = (px_wall - pa[0]) * t[0] + (py_wall - pa[1]) * t[1]
        v = np.abs((px_wall - pa[0]) * n[0] + (py_wall - pa[1]) * n[1])
        return int(((u >= 0.25) & (u <= L - 0.25) & (v <= 0.20)).sum())

    for _ in range(6):
        n = len(pts)
        if n < 6:
            break
        changed = False
        for i in range(n):
            p_prev = np.array(pts[(i - 1) % n], dtype=np.float64)
            p_cur = np.array(pts[i], dtype=np.float64)
            p_tip = np.array(pts[(i + 1) % n], dtype=np.float64)
            p_next = np.array(pts[(i + 2) % n], dtype=np.float64)

            d1 = p_cur - p_prev
            d_tip = p_tip - p_cur
            d2 = p_next - p_tip
            l1 = float(np.linalg.norm(d1))
            l_tip = float(np.linalg.norm(d_tip))
            l2 = float(np.linalg.norm(d2))
            if min(l1, l_tip, l2) < 1e-4:
                continue
            t1, t_tip, t2 = d1 / l1, d_tip / l_tip, d2 / l2

            # Opposite-going parallel legs + two consecutive reflex (right-turn) corners in CCW
            if float(np.dot(t1, t2)) > -0.90:
                continue
            c1 = t1[0] * t_tip[1] - t1[1] * t_tip[0]
            c2 = t_tip[0] * t2[1] - t_tip[1] * t2[0]
            if c1 >= -0.5 or c2 >= -0.5:
                continue
            if l_tip >= min_spur_width_m:
                continue

            # Require opposing wall evidence on BOTH flanks to keep a narrow structural pier
            w_cnt1 = flank_wall_count(p_prev, p_cur)
            w_cnt2 = flank_wall_count(p_tip, p_next)
            req = max(60, int(round(90.0 * max(0.3, min(l1, l2) - 0.5))))
            if w_cnt1 >= req and w_cnt2 >= req:
                continue

            # Prune the spur cleanly by bridging at the shorter leg depth
            i_cur = i
            i_tip = (i + 1) % n
            if abs(l1 - l2) <= 0.08:
                keep = [pts[k] for k in range(n) if k not in (i_cur, i_tip)]
            elif l1 < l2:
                p_bridge = (p_tip + l1 * t2).tolist()
                pts[i_tip] = p_bridge
                keep = [pts[k] for k in range(n) if k != i_cur]
            else:
                p_bridge = (p_cur - l2 * t1).tolist()
                pts[i_cur] = p_bridge
                keep = [pts[k] for k in range(n) if k != i_tip]

            pts = _simplify_collinear_poly(keep)
            pruned += 1
            changed = True
            break
        if not changed:
            break

    return pts, pruned


def extract_occupancy_polygon(
    pts_man,
    cam_pos_man,
    z_floor_raw: float,
    z_ceil_raw: float,
    planes_man: list[dict],
    cell_m: float = 0.08,
    max_notch_cols: int = 2,
    plot_path: Path | None = None,
) -> tuple[list[list[float]], dict]:
    import cv2
    import numpy as np

    raw_h = max(0.2, z_ceil_raw - z_floor_raw)
    sc_pre = 2.70 / raw_h

    px = pts_man[:, 0] * sc_pre
    py = pts_man[:, 1] * sc_pre
    pz = (pts_man[:, 2] - z_floor_raw) * sc_pre
    cx = cam_pos_man[:, 0] * sc_pre
    cy = cam_pos_man[:, 1] * sc_pre

    pad = 0.40
    gx0 = float(min(px.min(), cx.min()) - pad)
    gx1 = float(max(px.max(), cx.max()) + pad)
    gy0 = float(min(py.min(), cy.min()) - pad)
    gy1 = float(max(py.max(), cy.max()) + pad)

    nx = max(16, int(math.ceil((gx1 - gx0) / cell_m)))
    ny = max(16, int(math.ceil((gy1 - gy0) / cell_m)))
    x_edges = np.linspace(gx0, gx0 + nx * cell_m, nx + 1)
    y_edges = np.linspace(gy0, gy0 + ny * cell_m, ny + 1)

    m_wall = (pz >= 1.45) & (pz <= 2.42)
    G_wall, _, _ = np.histogram2d(px[m_wall], py[m_wall], bins=[x_edges, y_edges])

    m_fc = ((pz >= -0.15) & (pz <= 0.45)) | ((pz >= 2.35) & (pz <= 2.90))
    G_fc, _, _ = np.histogram2d(px[m_fc], py[m_fc], bins=[x_edges, y_edges])

    M_raw = (G_fc >= 2).astype(np.uint8)
    for cam_x, cam_y in zip(cx, cy):
        ix_c = int((cam_x - gx0) / cell_m)
        iy_c = int((cam_y - gy0) / cell_m)
        rad = max(2, int(round(0.32 / cell_m)))
        for dx in range(-rad, rad + 1):
            for dy in range(-rad, rad + 1):
                if dx * dx + dy * dy <= rad * rad:
                    if 0 <= ix_c + dx < nx and 0 <= iy_c + dy < ny:
                        M_raw[ix_c + dx, iy_c + dy] = 1

    wall_barrier = G_wall >= max(10, int(np.percentile(G_wall[G_wall > 0], 75))) if (G_wall > 0).any() else np.zeros_like(G_wall, dtype=bool)
    fc_idx = np.where(m_fc)[0]
    if len(fc_idx) > 4000:
        fc_idx = fc_idx[:: max(1, len(fc_idx) // 4000)]
    for idx in fc_idx:
        tx, ty = px[idx], py[idx]
        dists = (cx - tx) ** 2 + (cy - ty) ** 2
        ci = int(np.argmin(dists))
        sx_c, sy_c = cx[ci], cy[ci]
        L = math.hypot(tx - sx_c, ty - sy_c)
        if L < 0.2 or L > 11.0:
            continue
        steps = max(2, int(L / (cell_m * 0.7)))
        for s_k in range(1, steps):
            frac = s_k / steps
            ix = int((sx_c + frac * (tx - sx_c) - gx0) / cell_m)
            iy = int((sy_c + frac * (ty - sy_c) - gy0) / cell_m)
            if 0 <= ix < nx and 0 <= iy < ny:
                if wall_barrier[ix, iy]:
                    break
                M_raw[ix, iy] = 1

    k3 = np.ones((3, 3), dtype=np.uint8)
    M_closed = cv2.morphologyEx(M_raw, cv2.MORPH_CLOSE, k3, iterations=2)
    M_closed = cv2.morphologyEx(M_closed, cv2.MORPH_OPEN, k3, iterations=1)

    _, labels = cv2.connectedComponents(M_closed, connectivity=4)
    keep_labels = set()
    for cam_x, cam_y in zip(cx, cy):
        ix_c = min(nx - 1, max(0, int((cam_x - gx0) / cell_m)))
        iy_c = min(ny - 1, max(0, int((cam_y - gy0) / cell_m)))
        lbl = int(labels[ix_c, iy_c])
        if lbl > 0:
            keep_labels.add(lbl)
    M_fine = np.isin(labels, list(keep_labels)).astype(np.uint8) if keep_labels else M_closed

    x_cands: list[tuple[float, float]] = []
    y_cands: list[tuple[float, float]] = []

    for p in planes_man:
        n = p["normal"]
        if abs(n[2]) > 0.25 or p["inliers"] < 120:
            continue
        if abs(n[0]) > 0.85:
            x_cands.append((float(p["median"][0] * sc_pre), float(p["inliers"]) * 0.05))
        elif abs(n[1]) > 0.85:
            y_cands.append((float(p["median"][1] * sc_pre), float(p["inliers"]) * 0.05))

    min_run = max(4, int(round(0.40 / cell_m)))
    for ix in range(nx + 1):
        if ix == 0:
            diff_col = M_fine[0, :] > 0
        elif ix == nx:
            diff_col = M_fine[nx - 1, :] > 0
        else:
            diff_col = M_fine[ix - 1, :] != M_fine[ix, :]
        run = 0
        for iy in range(ny + 1):
            if iy < ny and diff_col[iy]:
                run += 1
            else:
                if run >= min_run:
                    x_cands.append((float(x_edges[ix]), float(run) * 2.5))
                run = 0

    for iy in range(ny + 1):
        if iy == 0:
            diff_row = M_fine[:, 0] > 0
        elif iy == ny:
            diff_row = M_fine[:, ny - 1] > 0
        else:
            diff_row = M_fine[:, iy - 1] != M_fine[:, iy]
        run = 0
        for ix in range(nx + 1):
            if ix < nx and diff_row[ix]:
                run += 1
            else:
                if run >= min_run:
                    y_cands.append((float(y_edges[iy]), float(run) * 2.5))
                run = 0

    wall_x_prof = G_wall.sum(axis=1)
    wall_y_prof = G_wall.sum(axis=0)
    if wall_x_prof.max() > 0:
        for ix in range(1, nx - 1):
            if wall_x_prof[ix] >= 0.25 * wall_x_prof.max() and wall_x_prof[ix] >= wall_x_prof[ix - 1] and wall_x_prof[ix] >= wall_x_prof[ix + 1]:
                x_cands.append((float(0.5 * (x_edges[ix] + x_edges[ix + 1])), float(wall_x_prof[ix]) * 0.04))
    if wall_y_prof.max() > 0:
        for iy in range(1, ny - 1):
            if wall_y_prof[iy] >= 0.22 * wall_y_prof.max() and wall_y_prof[iy] >= wall_y_prof[iy - 1] and wall_y_prof[iy] >= wall_y_prof[iy + 1]:
                y_cands.append((float(0.5 * (y_edges[iy] + y_edges[iy + 1])), float(wall_y_prof[iy]) * 0.04))

    x_lines = _cluster_coords(x_cands, merge_dist=0.45)
    y_lines = _cluster_coords(y_cands, merge_dist=0.45)

    occ_ix, occ_iy = np.where(M_fine > 0)
    if len(occ_ix) > 0:
        xmin_m, xmax_m = float(x_edges[occ_ix.min()]), float(x_edges[occ_ix.max() + 1])
        ymin_m, ymax_m = float(y_edges[occ_iy.min()]), float(y_edges[occ_iy.max() + 1])
        if not x_lines or x_lines[0] > xmin_m + 0.45:
            x_lines = [xmin_m] + x_lines
        if x_lines[-1] < xmax_m - 0.45:
            x_lines = x_lines + [xmax_m]
        if not y_lines or y_lines[0] > ymin_m + 0.45:
            y_lines = [ymin_m] + y_lines
        if y_lines[-1] < ymax_m - 0.45:
            y_lines = y_lines + [ymax_m]

    def snap_to_ransac(lines: list[float], axis_idx: int) -> list[float]:
        snapped = []
        for coord in lines:
            best_c = coord
            best_inl = 0
            for p in planes_man:
                n = p["normal"]
                if abs(n[2]) > 0.25 or p["inliers"] < 150:
                    continue
                if abs(n[axis_idx]) > 0.88:
                    pc_m = float(p["median"][axis_idx] * sc_pre)
                    if abs(pc_m - coord) <= 0.28 and p["inliers"] > best_inl:
                        best_c = pc_m
                        best_inl = p["inliers"]
            snapped.append(best_c)
        out = []
        for v in sorted(snapped):
            if not out or abs(v - out[-1]) > 0.35:
                out.append(v)
        return out

    x_lines = snap_to_ransac(x_lines, 0)
    y_lines = snap_to_ransac(y_lines, 1)

    def has_wall_support_near(coord: float, axis_idx: int) -> bool:
        band = (np.abs(px[m_wall] - coord) <= 0.22) if axis_idx == 0 else (np.abs(py[m_wall] - coord) <= 0.22)
        return int(band.sum()) >= 80

    while len(y_lines) >= 3 and (y_lines[-1] - y_lines[-2]) < 0.70 and not has_wall_support_near(y_lines[-1], 1) and has_wall_support_near(y_lines[-2], 1):
        y_lines.pop()
    while len(y_lines) >= 3 and (y_lines[1] - y_lines[0]) < 0.70 and not has_wall_support_near(y_lines[0], 1) and has_wall_support_near(y_lines[1], 1):
        y_lines.pop(0)
    while len(x_lines) >= 3 and (x_lines[-1] - x_lines[-2]) < 0.70 and not has_wall_support_near(x_lines[-1], 0) and has_wall_support_near(x_lines[-2], 0):
        x_lines.pop()
    while len(x_lines) >= 3 and (x_lines[1] - x_lines[0]) < 0.70 and not has_wall_support_near(x_lines[0], 0) and has_wall_support_near(x_lines[1], 0):
        x_lines.pop(0)

    rx = max(1, len(x_lines) - 1)
    ry = max(1, len(y_lines) - 1)
    occ_grid = np.zeros((rx, ry), dtype=bool)
    for ix in range(rx):
        xa, xb = x_lines[ix], x_lines[ix + 1]
        i0 = max(0, int(math.floor((xa - gx0) / cell_m)))
        i1 = min(nx, int(math.ceil((xb - gx0) / cell_m)))
        for iy in range(ry):
            ya, yb = y_lines[iy], y_lines[iy + 1]
            j0 = max(0, int(math.floor((ya - gy0) / cell_m)))
            j1 = min(ny, int(math.ceil((yb - gy0) / cell_m)))
            sub = M_fine[i0:i1, j0:j1]
            fr = float(sub.mean()) if sub.size > 0 else 0.0
            has_cam = any((xa - 0.15 <= cam_x <= xb + 0.15) and (ya - 0.15 <= cam_y <= yb + 0.15) for cam_x, cam_y in zip(cx, cy))
            if fr >= 0.30 or has_cam:
                occ_grid[ix, iy] = True

    _, lbl2 = cv2.connectedComponents(occ_grid.astype(np.uint8), connectivity=4)
    cam_lbls = set()
    for cam_x, cam_y in zip(cx, cy):
        for ix in range(rx):
            for iy in range(ry):
                if x_lines[ix] - 0.2 <= cam_x <= x_lines[ix + 1] + 0.2 and y_lines[iy] - 0.2 <= cam_y <= y_lines[iy + 1] + 0.2:
                    if lbl2[ix, iy] > 0:
                        cam_lbls.add(int(lbl2[ix, iy]))
    if cam_lbls:
        occ_grid = np.isin(lbl2, list(cam_lbls))

    padded = np.zeros((rx + 2, ry + 2), dtype=np.uint8)
    padded[1:-1, 1:-1] = occ_grid.astype(np.uint8)
    _, ext_lbls = cv2.connectedComponents((1 - padded).astype(np.uint8), connectivity=4)
    occ_grid = ext_lbls[1:-1, 1:-1] != int(ext_lbls[0, 0])

    occ_grid, notch_cells_closed = close_unwalled_u_notches(
        occ_grid, x_lines, y_lines, px[m_wall], py[m_wall], max_notch_cols=max_notch_cols
    )

    poly_pre = _extract_rectilinear_boundary_loop(occ_grid, x_lines, y_lines)
    poly_pre, spurs_pruned = prune_interior_spurs_and_peninsulas(
        poly_pre, px[m_wall], py[m_wall], min_spur_width_m=1.05
    )

    if plot_path is not None:
        import matplotlib
        matplotlib.use("Agg")
        import matplotlib.pyplot as plt

        plot_path.parent.mkdir(parents=True, exist_ok=True)
        fig, ax = plt.subplots(figsize=(7, 8), dpi=140)
        ax.imshow(M_fine.T, origin="lower", extent=[x_edges[0], x_edges[-1], y_edges[0], y_edges[-1]], cmap="Blues", alpha=0.55)
        ax.scatter(px[m_wall][::8], py[m_wall][::8], s=1.2, c="dimgray", alpha=0.35, label="Wall pts [1.45-2.42m]")
        for xl in x_lines:
            ax.axvline(xl, color="orange", linestyle="--", linewidth=0.7, alpha=0.7)
        for yl in y_lines:
            ax.axhline(yl, color="orange", linestyle="--", linewidth=0.7, alpha=0.7)
        if poly_pre:
            px_loop = [p[0] for p in poly_pre] + [poly_pre[0][0]]
            py_loop = [p[1] for p in poly_pre] + [poly_pre[0][1]]
            ax.plot(px_loop, py_loop, "r-", linewidth=2.4, label=f"Extracted Polygon ({len(poly_pre)} verts)")
        ax.scatter(cx, cy, c="lime", edgecolors="black", s=55, zorder=5, label="Cameras")
        for i, (cam_x, cam_y) in enumerate(zip(cx, cy)):
            ax.text(cam_x + 0.08, cam_y + 0.08, f"C{i+1}", fontsize=8, fontweight="bold")
        ax.set_aspect("equal")
        ax.set_xlabel("X (m, prelim scale)")
        ax.set_ylabel("Y (m, prelim scale)")
        ax.set_title("2D Occupancy Grid (0.08m) & Manhattan Polygon")
        ax.legend(loc="upper right", fontsize=8)
        plt.tight_layout()
        plt.savefig(plot_path)
        plt.close(fig)

    poly_raw = [[round(p[0] / sc_pre, 6), round(p[1] / sc_pre, 6)] for p in poly_pre]
    diag = {
        "cell_m_prelim": cell_m,
        "grid_shape": [nx, ny],
        "x_lines_prelim_m": [round(v, 3) for v in x_lines],
        "y_lines_prelim_m": [round(v, 3) for v in y_lines],
        "occ_cells": int(occ_grid.sum()),
        "total_rect_cells": int(occ_grid.size),
        "notch_cells_closed": notch_cells_closed,
        "spurs_pruned": spurs_pruned,
        "max_notch_cols": max_notch_cols,
        "polygon_vertices_count": len(poly_raw),
        "is_rectangular": len(poly_raw) == 4,
    }
    return poly_raw, diag


def _point_to_segment_2d_cross(p0, p1, q0, q1) -> bool:
    d1 = p1 - p0
    d2 = q1 - q0
    denom = d1[0] * d2[1] - d1[1] * d2[0]
    if abs(denom) < 1e-9:
        return False
    diff = q0 - p0
    t = (diff[0] * d2[1] - diff[1] * d2[0]) / denom
    u = (diff[0] * d1[1] - diff[1] * d1[0]) / denom
    return 0.02 < t < 0.98 and 0.02 < u < 0.98


def _point_in_poly_2d(x: float, y: float, poly_xy: list) -> bool:
    n = len(poly_xy)
    inside = False
    j = n - 1
    for i in range(n):
        xi, yi = float(poly_xy[i][0]), float(poly_xy[i][1])
        xj, yj = float(poly_xy[j][0]), float(poly_xy[j][1])
        if ((yi > y) != (yj > y)) and (x < (xj - xi) * (y - yi) / ((yj - yi) if abs(yj - yi) > 1e-12 else 1e-12) + xi):
            inside = not inside
        j = i
    return inside


def _segment_is_exterior_boundary(
    wi: int,
    pa,
    pb,
    L: float,
    n_in,
    poly_pre: list,
    wall_segs_all: list,
) -> bool:
    """Return True iff wall segment faces exterior void (not a short spur or concave inner edge)."""
    import numpy as np

    if L < 1.20:
        return False
    n_out = -n_in
    for u_frac in (0.25, 0.50, 0.75):
        probe_base = pa + (pb - pa) * u_frac
        for step_d in (0.35, 0.90, 1.80, 2.80):
            pt = probe_base + step_d * n_out
            if _point_in_poly_2d(float(pt[0]), float(pt[1]), poly_pre):
                return False
        # Also check if an outward ray from the wall midpoint hits another wall of this polygon within 3.5m
        ray_end = probe_base + 3.5 * n_out
        ray_start = probe_base + 0.05 * n_out
        for owi, opa, opb, _, _, _ in wall_segs_all:
            if owi == wi:
                continue
            if _point_to_segment_2d_cross(ray_start, ray_end, opa, opb):
                return False
    return True


def detect_openings_multiview_voting(
    poly_raw: list[list[float]],
    z_floor_raw: float,
    z_ceil_raw: float,
    depths,
    intrinsics,
    c2ws: list,
    R_man,
    image_paths: list[Path],
) -> list[dict]:
    import cv2
    import numpy as np

    raw_h = max(0.2, z_ceil_raw - z_floor_raw)
    sc_pre = 2.70 / raw_h
    poly_pre = [np.array([p[0] * sc_pre, p[1] * sc_pre], dtype=np.float64) for p in poly_raw]
    m_verts = len(poly_pre)

    n_views, dh, dw = depths.shape
    uu, vv = np.meshgrid(np.arange(dw, dtype=np.float64), np.arange(dh, dtype=np.float64))

    view_data = []
    for k in range(n_views):
        img_bgr = cv2.imread(str(image_paths[k]), cv2.IMREAD_COLOR)
        if img_bgr is None:
            continue
        rgb_d = cv2.cvtColor(cv2.resize(img_bgr, (dw, dh), interpolation=cv2.INTER_AREA), cv2.COLOR_BGR2RGB)
        gray_d = cv2.cvtColor(rgb_d, cv2.COLOR_RGB2GRAY)
        luma = 0.299 * rgb_d[..., 0] + 0.587 * rgb_d[..., 1] + 0.114 * rgb_d[..., 2]
        edges_d = cv2.Canny(cv2.GaussianBlur(gray_d, (3, 3), 0.8), 45, 130) > 0

        c2w = c2ws[k]
        R_cam_to_man = R_man @ c2w[:3, :3]
        pos_raw = R_man @ c2w[:3, 3]
        pos_pre = np.array([pos_raw[0] * sc_pre, pos_raw[1] * sc_pre, (pos_raw[2] - z_floor_raw) * sc_pre])

        K = intrinsics[k].astype(np.float64)
        fx, fy, cx_p, cy_p = K[0, 0], K[1, 1], K[0, 2], K[1, 2]
        ray_cam = np.stack([(uu - cx_p) / fx, (vv - cy_p) / fy, np.ones_like(uu)], axis=-1)
        ray_norm = np.linalg.norm(ray_cam, axis=-1)
        ray_man = ray_cam @ R_cam_to_man.T
        dist_actual = depths[k].astype(np.float64) * sc_pre * ray_norm
        view_data.append({
            "idx": k,
            "name": image_paths[k].name,
            "pos": pos_pre,
            "ray_man": ray_man,
            "ray_norm": ray_norm,
            "dist_actual": dist_actual,
            "luma": luma,
            "edges": edges_d,
        })

    wall_segs = []
    for wi in range(m_verts):
        pa = poly_pre[wi]
        pb = poly_pre[(wi + 1) % m_verts]
        d = pb - pa
        L = float(np.linalg.norm(d))
        if L < 0.30:
            continue
        t_hat = d / L
        n_in = np.array([-t_hat[1], t_hat[0]], dtype=np.float64)
        wall_segs.append((wi, pa, pb, L, t_hat, n_in))

    openings_raw = []
    bin_m = 0.08
    for wi, pa, pb, L, t_hat, n_in in wall_segs:
        is_ext_wall = _segment_is_exterior_boundary(wi, pa, pb, L, n_in, poly_pre, wall_segs)
        nu = max(4, int(math.ceil(L / bin_m)))
        nz = max(4, int(math.ceil(2.70 / bin_m)))
        vote_through = np.zeros((nu, nz), dtype=np.float64)
        vote_daylight_glass = np.zeros((nu, nz), dtype=np.float64)
        vote_recess = np.zeros((nu, nz), dtype=np.float64)
        vote_recess_ddiff_sum = np.zeros((nu, nz), dtype=np.float64)
        vote_ddiff_sum = np.zeros((nu, nz), dtype=np.float64)
        vote_luma_sum = np.zeros((nu, nz), dtype=np.float64)
        vote_edge = np.zeros((nu, nz), dtype=np.float64)
        vote_obs = np.zeros((nu, nz), dtype=np.float64)
        view_seen_obs = np.zeros((nu, nz), dtype=np.int32)
        view_seen_through = np.zeros((nu, nz), dtype=np.int32)
        view_seen_glass = np.zeros((nu, nz), dtype=np.int32)
        view_seen_recess = np.zeros((nu, nz), dtype=np.int32)

        for vd in view_data:
            pos = vd["pos"]
            signed_dist = float(np.dot(pos[:2] - pa, n_in))
            if signed_dist < 0.25:
                continue

            ray_man = vd["ray_man"]
            denom = ray_man[..., 0] * n_in[0] + ray_man[..., 1] * n_in[1]
            valid_dir = denom < -0.15
            t_hit = np.where(valid_dir, -signed_dist / np.where(valid_dir, denom, -1.0), -1.0)
            xy_hit = pos[:2] + ray_man[..., :2] * t_hit[..., None]
            u_hit = (xy_hit[..., 0] - pa[0]) * t_hat[0] + (xy_hit[..., 1] - pa[1]) * t_hat[1]
            z_hit = pos[2] + ray_man[..., 2] * t_hit

            in_wall = (
                valid_dir
                & (t_hit > 0.25)
                & (u_hit >= 0.05)
                & (u_hit <= L - 0.05)
                & (z_hit >= 0.02)
                & (z_hit <= 2.65)
            )
            if in_wall.sum() < 80:
                continue

            ys_px, xs_px = np.where(in_wall)
            dist_wall = t_hit[ys_px, xs_px] * vd["ray_norm"][ys_px, xs_px]
            d_diff = vd["dist_actual"][ys_px, xs_px] - dist_wall
            u_sel = u_hit[ys_px, xs_px]
            z_sel = z_hit[ys_px, xs_px]

            unoccluded = np.ones(len(ys_px), dtype=bool)
            other_segs = [(oja, ojb) for owi, oja, ojb, _, _, _ in wall_segs if owi != wi]
            if other_segs:
                u_probe = np.linspace(0.05, L - 0.05, max(8, nu))
                u_ok = np.ones(len(u_probe), dtype=bool)
                for ui_p, up in enumerate(u_probe):
                    qp = pa + t_hat * up
                    for oja, ojb in other_segs:
                        if _point_to_segment_2d_cross(pos[:2], qp, oja, ojb):
                            u_ok[ui_p] = False
                            break
                idx_p = np.clip((u_sel / max(1e-6, L) * (len(u_probe) - 1)).astype(int), 0, len(u_probe) - 1)
                unoccluded = u_ok[idx_p]

            if unoccluded.sum() < 60:
                continue
            ys_px = ys_px[unoccluded]
            xs_px = xs_px[unoccluded]
            d_diff = d_diff[unoccluded]
            u_sel = u_sel[unoccluded]
            z_sel = z_sel[unoccluded]

            bu = np.clip((u_sel / bin_m).astype(int), 0, nu - 1)
            bz = np.clip((z_sel / bin_m).astype(int), 0, nz - 1)
            luma_sel = vd["luma"][ys_px, xs_px]
            edges_sel = vd["edges"][ys_px, xs_px]
            denom_sel = denom[ys_px, xs_px] / np.maximum(1e-6, vd["ray_norm"][ys_px, xs_px])

            # Reject shallow grazing-angle depth drift when marking void openings;
            # detect backlit sheer-curtain / exterior daylight glass separately via blown-out luma >= 232 near wall plane
            is_through = ((d_diff > 0.18) & (denom_sel < -0.35)) | ((d_diff > 0.08) & (luma_sel > 210) & (denom_sel < -0.30))
            is_daylight_glass = (luma_sel >= 232.0) & (d_diff >= -0.12) & (denom_sel < -0.35)
            is_recess = (d_diff > 0.18) & (d_diff <= 2.50)

            np.add.at(vote_obs, (bu, bz), 1.0)
            np.add.at(vote_ddiff_sum, (bu, bz), d_diff)
            np.add.at(vote_luma_sum, (bu, bz), luma_sel)
            seen_obs = np.zeros((nu, nz), dtype=bool)
            seen_obs[bu, bz] = True
            view_seen_obs += seen_obs.astype(np.int32)
            if is_through.any():
                np.add.at(vote_through, (bu[is_through], bz[is_through]), 1.0)
                seen_mask = np.zeros((nu, nz), dtype=bool)
                seen_mask[bu[is_through], bz[is_through]] = True
                view_seen_through += seen_mask.astype(np.int32)
            if is_daylight_glass.any():
                np.add.at(vote_daylight_glass, (bu[is_daylight_glass], bz[is_daylight_glass]), 1.0)
                seen_mask_g = np.zeros((nu, nz), dtype=bool)
                seen_mask_g[bu[is_daylight_glass], bz[is_daylight_glass]] = True
                view_seen_glass += seen_mask_g.astype(np.int32)
            if is_recess.any():
                np.add.at(vote_recess, (bu[is_recess], bz[is_recess]), 1.0)
                np.add.at(vote_recess_ddiff_sum, (bu[is_recess], bz[is_recess]), d_diff[is_recess])
                seen_mask_r = np.zeros((nu, nz), dtype=bool)
                seen_mask_r[bu[is_recess], bz[is_recess]] = True
                view_seen_recess += seen_mask_r.astype(np.int32)
            if edges_sel.any():
                np.add.at(vote_edge, (bu[edges_sel], bz[edges_sel]), 1.0)

        frac_through = vote_through / np.maximum(1.0, vote_obs)
        mask_through = ((frac_through >= 0.45) & (vote_obs >= 2.0)).astype(np.uint8)
        k_close = np.ones((3, 3), dtype=np.uint8)
        mask_through = cv2.morphologyEx(mask_through, cv2.MORPH_CLOSE, k_close)
        mask_through = cv2.morphologyEx(mask_through, cv2.MORPH_OPEN, k_close)

        n_lbl, lbls, _, _ = cv2.connectedComponentsWithStats(mask_through, connectivity=8)
        for lbl in range(1, n_lbl):
            comp = lbls == lbl
            if comp.sum() < 25:
                continue
            us, zs = np.where(comp)
            ou0 = float(us.min() * bin_m)
            ou1 = float((us.max() + 1) * bin_m)
            oz0 = float(zs.min() * bin_m)
            oz1 = float((zs.max() + 1) * bin_m)
            ow, oh = ou1 - ou0, oz1 - oz0
            ed_dens = float((vote_edge[comp] > 0).mean())
            mean_ddiff = float(vote_ddiff_sum[comp].sum() / max(1.0, vote_obs[comp].sum()))
            mean_luma = float(vote_luma_sum[comp].sum() / max(1.0, vote_obs[comp].sum()))
            n_obs_views = int(np.median(view_seen_obs[comp]))
            n_supporting_views = int(np.percentile(view_seen_through[comp], 85))
            # Require genuine outdoor brightness (>=208) or strong void (>=0.32m) for single-view daylight openings
            # so indoor off-white plaster walls behind furniture do not trigger false windows
            is_daylight_wide = (ow >= 1.35) and (mean_luma >= 208.0) and (mean_ddiff >= 0.24)
            req_views = 1 if is_daylight_wide else (2 if n_obs_views >= 2 else 1)
            min_ddiff = 0.14 if n_supporting_views >= 2 else (0.24 if is_daylight_wide else 0.55)
            if n_supporting_views == 1 and not is_daylight_wide and (ou0 < 0.18 or ou1 > L - 0.18) and ow < 1.3:
                continue
            if is_ext_wall and ow >= 0.50 and oh >= 0.70 and ed_dens >= 0.05 and mean_ddiff >= min_ddiff and n_supporting_views >= req_views:
                is_door = oz0 < 0.35
                openings_raw.append({
                    "wall_idx": wi,
                    "kind": "balcony_door" if is_door and ow >= 1.4 else ("door" if is_door else "window"),
                    "u_min": round(ou0 / sc_pre, 5),
                    "u_max": round(ou1 / sc_pre, 5),
                    "z_min": round(z_floor_raw if is_door else z_floor_raw + oz0 / sc_pre, 5),
                    "z_max": round(z_floor_raw + oz1 / sc_pre, 5),
                    "u_min_pre": round(ou0, 3),
                    "u_max_pre": round(ou1, 3),
                    "z_min_pre": 0.0 if is_door else round(oz0, 3),
                    "z_max_pre": round(oz1, 3),
                    "supporting_views": n_supporting_views,
                    "mean_depth_jump_m": round(mean_ddiff, 3),
                    "detection_mode": "ray_depth_void",
                })

        # Backlit exterior daylight glass / sheer-curtain balcony opening detection
        frac_glass = vote_daylight_glass / np.maximum(1.0, vote_obs)
        mask_glass = ((frac_glass >= 0.45) & (vote_obs >= 2.0)).astype(np.uint8)
        mask_glass = cv2.morphologyEx(mask_glass, cv2.MORPH_CLOSE, np.ones((5, 5), dtype=np.uint8))
        mask_glass = cv2.morphologyEx(mask_glass, cv2.MORPH_OPEN, k_close)
        n_lbl_g, lbls_g, _, _ = cv2.connectedComponentsWithStats(mask_glass, connectivity=8)
        for lbl in range(1, n_lbl_g):
            comp = lbls_g == lbl
            if comp.sum() < 45:
                continue
            us, zs = np.where(comp)
            ou0 = float(us.min() * bin_m)
            ou1 = float((us.max() + 1) * bin_m)
            oz0 = float(zs.min() * bin_m)
            oz1 = float((zs.max() + 1) * bin_m)
            ow, oh = ou1 - ou0, oz1 - oz0
            if any(op["wall_idx"] == wi and not (ou1 < op["u_min_pre"] or ou0 > op["u_max_pre"]) for op in openings_raw):
                continue
            mean_luma = float(vote_luma_sum[comp].sum() / max(1.0, vote_obs[comp].sum()))
            mean_ddiff = float(vote_ddiff_sum[comp].sum() / max(1.0, vote_obs[comp].sum()))
            n_sup_g = int(np.percentile(view_seen_glass[comp], 85))
            # Must span upper wall height (>=1.85m) and near-wall depth (>=-0.12m) so white bedsheets are excluded
            if is_ext_wall and ow >= 1.20 and oh >= 1.25 and oz1 >= 1.85 and mean_luma >= 220.0 and mean_ddiff >= -0.12 and n_sup_g >= 1:
                is_door = (oz0 < 0.35) or (oz0 < 0.65 and oz1 >= 2.30 and ow >= 1.80)
                openings_raw.append({
                    "wall_idx": wi,
                    "kind": "balcony_door" if is_door and ow >= 1.4 else ("door" if is_door else "window"),
                    "u_min": round(ou0 / sc_pre, 5),
                    "u_max": round(ou1 / sc_pre, 5),
                    "z_min": round(z_floor_raw if is_door else z_floor_raw + oz0 / sc_pre, 5),
                    "z_max": round(z_floor_raw + oz1 / sc_pre, 5),
                    "u_min_pre": round(ou0, 3),
                    "u_max_pre": round(ou1, 3),
                    "z_min_pre": 0.0 if is_door else round(oz0, 3),
                    "z_max_pre": round(oz1, 3),
                    "supporting_views": n_sup_g,
                    "mean_depth_jump_m": round(mean_ddiff, 3),
                    "detection_mode": "backlit_daylight_glass",
                })

        frac_recess = vote_recess / np.maximum(1.0, vote_obs)
        mask_recess = ((frac_recess >= 0.42) & (vote_obs >= 2.0)).astype(np.uint8)
        mask_recess = cv2.morphologyEx(mask_recess, cv2.MORPH_CLOSE, k_close)
        n_lbl_r, lbls_r, _, _ = cv2.connectedComponentsWithStats(mask_recess, connectivity=8)
        for lbl in range(1, n_lbl_r):
            comp = lbls_r == lbl
            if comp.sum() < 18:
                continue
            us, zs = np.where(comp)
            ou0 = float(us.min() * bin_m)
            ou1 = float((us.max() + 1) * bin_m)
            oz0 = float(zs.min() * bin_m)
            oz1 = min(2.22, float((zs.max() + 1) * bin_m))
            ow, oh = ou1 - ou0, oz1 - oz0
            if any(op["wall_idx"] == wi and not (ou1 < op["u_min_pre"] or ou0 > op["u_max_pre"]) for op in openings_raw):
                continue
            mean_luma = float(vote_luma_sum[comp].sum() / max(1.0, vote_obs[comp].sum()))
            mean_recess_depth = float(vote_recess_ddiff_sum[comp].sum() / max(1.0, vote_recess[comp].sum()))
            mean_obs_depth = float(vote_ddiff_sum[comp].sum() / max(1.0, vote_obs[comp].sum()))
            ed_dens = float((vote_edge[comp] > 0).mean())
            n_obs_views = int(np.median(view_seen_obs[comp]))
            n_supporting_views = int(np.percentile(view_seen_recess[comp], 85))
            req_views = 2 if n_obs_views >= 2 else 1
            if (
                oz0 < 0.35
                and oz1 >= 1.75
                and oh >= 1.45
                and 0.70 <= ow <= 1.25
                and mean_recess_depth > 0.35
                and mean_obs_depth > 0.20
                and ed_dens >= 0.04
                and mean_luma < 185.0
                and n_supporting_views >= req_views
            ):
                openings_raw.append({
                    "wall_idx": wi,
                    "kind": "interior_door",
                    "u_min": round(ou0 / sc_pre, 5),
                    "u_max": round(ou1 / sc_pre, 5),
                    "z_min": round(z_floor_raw, 5),
                    "z_max": round(z_floor_raw + oz1 / sc_pre, 5),
                    "u_min_pre": round(ou0, 3),
                    "u_max_pre": round(ou1, 3),
                    "z_min_pre": 0.0,
                    "z_max_pre": round(oz1, 3),
                    "supporting_views": n_supporting_views,
                    "mean_recess_depth_m": round(mean_recess_depth, 3),
                    "detection_mode": "ray_recess_door",
                })

    return openings_raw


def compute_3tier_scale_calibration(
    openings_raw: list[dict],
    cam_pos_man,
    z_floor_raw: float,
    z_ceil_raw: float,
    da3_depths,
    primary_image_path: Path,
    k_auth_primary: dict,
    device_str: str = "mps",
) -> tuple[float, str, dict]:
    import cv2
    import numpy as np
    from PIL import Image
    import torch

    raw_h = max(0.2, z_ceil_raw - z_floor_raw)
    scale_tier3_270 = 2.70 / raw_h

    interior_doors = [op for op in openings_raw if op["kind"] == "interior_door"]
    scale_door = None
    door_plausible = False
    if interior_doors:
        door_h_raw = max(0.1, interior_doors[0]["z_max"] - z_floor_raw)
        scale_door = 2.05 / door_h_raw
        door_plausible = 2.35 <= (raw_h * scale_door) <= 3.20

    cam_heights_raw = [float(p[2] - z_floor_raw) for p in cam_pos_man if p[2] > z_floor_raw + 0.1]
    scale_eye = None
    if cam_heights_raw:
        med_cam_h_raw = float(np.median(cam_heights_raw))
        scale_eye = 1.60 / max(0.1, med_cam_h_raw)

    scale_metric = None
    try:
        from depth_anything_3.api import DepthAnything3

        da3m = DepthAnything3.from_pretrained("depth-anything/DA3METRIC-LARGE").to(torch.device(device_str))
        if device_str == "mps":
            torch.mps.synchronize()
        pred_m = da3m.inference([str(primary_image_path)], process_res=504)
        if device_str == "mps":
            torch.mps.synchronize()
        raw_m = pred_m.depth[0]
        dh_m, dw_m = raw_m.shape
        with Image.open(primary_image_path) as im:
            ow, _ = im.size
        fx_d = k_auth_primary["fx_px"] * (dw_m / ow)
        metric_depth = raw_m * (fx_d / 300.0)
        base_d = cv2.resize(da3_depths[0], (dw_m, dh_m), interpolation=cv2.INTER_LINEAR)
        valid = np.isfinite(metric_depth) & np.isfinite(base_d) & (base_d > 0.05) & (metric_depth > 0.2) & (metric_depth < 15.0)
        if valid.sum() > 500:
            scale_metric = float(np.median(metric_depth[valid] / base_d[valid]))
    except Exception:
        scale_metric = None

    if scale_door is not None and door_plausible:
        chosen_scale = scale_door
        scale_source = "Tier1_door_2.05m"
    elif scale_eye is not None:
        chosen_scale = scale_eye
        scale_source = "Tier1_eye_height_1.60m"
    elif scale_metric is not None:
        chosen_scale = scale_metric
        scale_source = "Tier2_DA3METRIC_LARGE"
    else:
        chosen_scale = scale_tier3_270
        scale_source = "Tier3_fallback_2.70m"

    comparison = {
        "chosen_tier": scale_source,
        "chosen_scale": round(chosen_scale, 4),
        "chosen_ceiling_height_m": round(raw_h * chosen_scale, 3),
        "tier1_door_2.05m": {
            "available": scale_door is not None,
            "plausible": door_plausible,
            "scale": round(scale_door, 4) if scale_door else None,
            "implied_ceiling_h_m": round(raw_h * scale_door, 3) if scale_door else None,
        },
        "tier1_eye_1.60m": {
            "available": scale_eye is not None,
            "scale": round(scale_eye, 4) if scale_eye else None,
            "implied_ceiling_h_m": round(raw_h * scale_eye, 3) if scale_eye else None,
        },
        "tier2_da3metric": {
            "available": scale_metric is not None,
            "scale": round(scale_metric, 4) if scale_metric else None,
            "implied_ceiling_h_m": round(raw_h * scale_metric, 3) if scale_metric else None,
        },
        "tier3_forced_2.70m": {
            "scale": round(scale_tier3_270, 4),
            "ceiling_h_m": 2.70,
            "pct_diff_vs_chosen": round(100.0 * (2.70 - raw_h * chosen_scale) / max(0.1, raw_h * chosen_scale), 2),
        },
    }
    return chosen_scale, scale_source, comparison


def run_occupancy_shell_pipeline(
    image_dir: Path,
    out_dir: Path,
    device: str = "mps",
    process_res: int = 504,
    cell_m: float = 0.08,
    max_notch_cols: int = 2,
    save_plot: bool = True,
) -> dict:
    import numpy as np
    import open3d as o3d
    import torch
    from depth_anything_3.api import DepthAnything3

    out_dir.mkdir(parents=True, exist_ok=True)
    image_paths = sorted(image_dir.glob("view_*.jpg"))
    if not image_paths:
        image_paths = sorted(p for p in image_dir.iterdir() if p.suffix.lower() in (".jpg", ".jpeg", ".png"))
    if not image_paths:
        raise RuntimeError(f"No images found in {image_dir}")

    t_start = time.perf_counter()
    geo_views = extract_geocalib_per_view(image_paths, device_str=device, weights="distorted")
    g_cams = [np.array(v["geocalib"]["gravity_vec_cam"], dtype=np.float64) for v in geo_views]

    orientations = {"landscape" if v["orig_size"][0] >= v["orig_size"][1] else "portrait" for v in geo_views}
    warnings: list[str] = []
    if len(orientations) > 1:
        warnings.append(
            "MIXED_ORIENTATION_CENTER_CROP: Landscape and portrait images mixed; DA3-BASE triggered square (378x378) center-crop. "
            "Compensated via scale_proc = max(pw/orig_w, ph/orig_h), but uniform landscape inputs are recommended to maximize FOV."
        )

    dev = torch.device(device)
    t_da3_0 = time.perf_counter()
    da3 = DepthAnything3.from_pretrained("depth-anything/DA3-BASE").to(dev)
    if device == "mps":
        torch.mps.synchronize()
    pred = da3.inference([str(p) for p in image_paths], process_res=process_res, process_res_method="upper_bound_resize")
    if device == "mps":
        torch.mps.synchronize()
    t_da3 = time.perf_counter() - t_da3_0

    depths = pred.depth
    conf = pred.conf
    exts = pred.extrinsics
    ints = pred.intrinsics
    n, ph, pw = depths.shape

    c2ws = []
    for i in range(n):
        w2c = np.eye(4, dtype=np.float64)
        w2c[:3, :] = exts[i]
        c2ws.append(np.linalg.inv(w2c))

    uu, vv = np.meshgrid(np.arange(pw, dtype=np.float64), np.arange(ph, dtype=np.float64))
    thresh = float(np.percentile(conf, 10.0))
    all_pts = []
    all_cols = []
    proc_imgs = pred.processed_images
    for i in range(n):
        m = np.isfinite(depths[i]) & (depths[i] > 0.05) & (conf[i] >= thresh)
        K = ints[i].astype(np.float64)
        z = depths[i][m].astype(np.float64)
        pc = np.stack([(uu[m] - K[0, 2]) / K[0, 0] * z, (vv[m] - K[1, 2]) / K[1, 1] * z, z], axis=-1)
        pw_pts = pc @ c2ws[i][:3, :3].T + c2ws[i][:3, 3]
        all_pts.append(pw_pts)
        all_cols.append(proc_imgs[i][m].astype(np.float64) / 255.0)
    pts = np.vstack(all_pts)
    cols = np.vstack(all_cols)

    R_man, align_info = align_with_geocalib_gravity(pts, c2ws, g_cams)
    pts_man = pts @ R_man.T
    cam_pos_man = np.array([R_man @ c[:3, 3] for c in c2ws], dtype=np.float64)

    planes_man = fit_planes(pts_man)
    cam_z_med = float(np.median(cam_pos_man[:, 2]))
    horiz = [p for p in planes_man if abs(p["normal"][2]) > 0.85]
    floors = [p for p in horiz if p["median"][2] < cam_z_med - 0.10]
    ceils = [p for p in horiz if p["median"][2] > cam_z_med + 0.10]
    sloped_ceils = [
        {"normal_z": round(float(abs(p["normal"][2])), 3), "inliers": p["inliers"]}
        for p in planes_man
        if 0.35 < abs(p["normal"][2]) < 0.90 and p["median"][2] > cam_z_med
    ]
    wall_inliers = sum(p["inliers"] for p in planes_man if abs(p["normal"][2]) < 0.25)
    if wall_inliers < max(150, int(0.05 * len(pts_man) / 10)):
        warnings.append("LOW_VERTICAL_WALL_INLIERS: White-wall texture may be sparse; verify shell or fall back to single-view anchor.")

    major_floors = [p for p in floors if p["inliers"] >= 300]
    if major_floors or floors:
        fp = min(major_floors or floors, key=lambda p: float(p["median"][2]))
        z_floor_raw = float(fp["median"][2])
    else:
        z_floor_raw = float(np.percentile(pts_man[:, 2], 2.0))

    if ceils:
        cp = max(ceils, key=lambda p: p["inliers"])
        z_ceil_raw = float(cp["median"][2])
    else:
        z_ceil_raw = float(np.percentile(pts_man[:, 2], 99.0))

    plot_path = (out_dir / "occupancy_grid_floorplan.png") if save_plot else None
    poly_raw, occ_diag = extract_occupancy_polygon(
        pts_man, cam_pos_man, z_floor_raw, z_ceil_raw, planes_man,
        cell_m=cell_m, max_notch_cols=max_notch_cols, plot_path=plot_path,
    )

    openings_raw = detect_openings_multiview_voting(
        poly_raw, z_floor_raw, z_ceil_raw, depths, ints, c2ws, R_man, image_paths
    )

    primary_idx = 1 if len(image_paths) > 1 else 0
    scale, scale_source, scale_cmp = compute_3tier_scale_calibration(
        openings_raw,
        cam_pos_man,
        z_floor_raw,
        z_ceil_raw,
        depths,
        image_paths[primary_idx],
        geo_views[primary_idx]["k_auth"],
        device_str=device,
    )

    poly_m = [[round(p[0] * scale, 4), round(p[1] * scale, 4)] for p in poly_raw]
    z_max_m = round((z_ceil_raw - z_floor_raw) * scale, 4)

    openings_m = []
    for op in openings_raw:
        z0_m = round(max(0.0, (op["z_min"] - z_floor_raw) * scale), 4)
        z1_m = round(min(z_max_m - 0.04, (op["z_max"] - z_floor_raw) * scale), 4)
        u0_m = round(op["u_min"] * scale, 4)
        u1_m = round(op["u_max"] * scale, 4)
        openings_m.append({
            "wall_idx": op["wall_idx"],
            "kind": op["kind"],
            "u_min": u0_m,
            "u_max": u1_m,
            "z_min": z0_m,
            "z_max": z1_m,
            "width_m": round(u1_m - u0_m, 3),
            "height_m": round(z1_m - z0_m, 3),
            "supporting_views": op["supporting_views"],
            "detection_mode": op["detection_mode"],
        })

    cameras_out = {}
    for i, p in enumerate(image_paths):
        orig_w, orig_h = geo_views[i]["orig_size"]
        # Mixed landscape/portrait DA3-BASE triggers (378x378) center-crop; max() compensates focal properly
        scale_proc = max(pw / orig_w, ph / orig_h)
        K_p = ints[i].astype(np.float64)
        fx_orig = float(K_p[0, 0] / scale_proc)
        fy_orig = float(K_p[1, 1] / scale_proc)
        cx_orig = float(orig_w * 0.5 + (K_p[0, 2] - pw * 0.5) / scale_proc)
        cy_orig = float(orig_h * 0.5 + (K_p[1, 2] - ph * 0.5) / scale_proc)
        hfov_deg = round(math.degrees(2.0 * math.atan(orig_w / (2.0 * fx_orig))), 2)
        lens_mm_36 = round(fx_orig * 36.0 / orig_w, 2)

        pos_raw = R_man @ c2ws[i][:3, 3]
        pos_m = np.array([pos_raw[0] * scale, pos_raw[1] * scale, (pos_raw[2] - z_floor_raw) * scale], dtype=np.float64)
        R_blender = R_man @ c2ws[i][:3, :3] @ np.diag([1.0, -1.0, -1.0])
        mat = np.eye(4, dtype=np.float64)
        mat[:3, :3] = R_blender
        mat[:3, 3] = pos_m
        cameras_out[p.name] = {
            "name": p.stem,
            "view_index": i,
            "source_image": p.name,
            "image_width": orig_w,
            "image_height": orig_h,
            "fx_px": round(fx_orig, 2),
            "fy_px": round(fy_orig, 2),
            "cx_px": round(cx_orig, 2),
            "cy_px": round(cy_orig, 2),
            "hfov_deg": hfov_deg,
            "lens_mm_36": lens_mm_36,
            "sensor_width_mm": 36.0,
            "da3_processed_shape": [int(ph), int(pw)],
            "da3_scale_proc": round(scale_proc, 6),
            "k_auth": geo_views[i]["k_auth"],
            "geocalib": geo_views[i]["geocalib"],
            "matrix_world": [[round(float(v), 6) for v in row] for row in mat],
        }

    # Save scaled depth stack (N, H, W) AND primary_depth.npy for Step 2.5 multi-view back-projection
    depths_m = (depths.astype(np.float64) * scale).astype(np.float32)
    np.save(out_dir / "depths.npy", depths_m)
    np.save(out_dir / "primary_depth.npy", depths_m[0])

    pts_m = np.column_stack([pts_man[:, 0] * scale, pts_man[:, 1] * scale, (pts_man[:, 2] - z_floor_raw) * scale])
    pcd_out = o3d.geometry.PointCloud()
    pcd_out.points = o3d.utility.Vector3dVector(pts_m)
    pcd_out.colors = o3d.utility.Vector3dVector(cols)
    pcd_out = pcd_out.voxel_down_sample(0.025)
    ply_path = out_dir / "anchored_cloud.ply"
    o3d.io.write_point_cloud(str(ply_path), pcd_out)

    pxs = [p[0] for p in poly_m]
    pys = [p[1] for p in poly_m]
    poly_area_m2 = 0.0
    for i in range(len(poly_m)):
        x0, y0 = poly_m[i]
        x1, y1 = poly_m[(i + 1) % len(poly_m)]
        poly_area_m2 += 0.5 * (x0 * y1 - x1 * y0)

    layout_spec = {
        "source_route": "DA3-BASE+GeoCalib(distorted)",
        "polygon_xy_m": poly_m,
        "z_min": 0.0,
        "z_max": z_max_m,
        "bounds": {
            "x_min": min(pxs),
            "x_max": max(pxs),
            "y_min": min(pys),
            "y_max": max(pys),
            "z_min": 0.0,
            "z_max": z_max_m,
        },
        "floor_area_m2": round(abs(poly_area_m2), 3),
        "wall_thickness": 0.14,
        "floor_thickness": 0.12,
        "ceiling_thickness": 0.12,
        "scale_factor": round(scale, 4),
        "scale_source": scale_source,
        "scale_comparison": scale_cmp,
        "alignment": align_info,
        "occupancy_diagnostics": occ_diag,
        "sloped_ceiling_planes": sloped_ceils,
        "openings": openings_m,
        "warnings": warnings,
        "ply_anchored": str(ply_path),
        "timing_s": {
            "da3_base_s": round(t_da3, 3),
            "total_s": round(time.perf_counter() - t_start, 3),
        },
    }

    (out_dir / "layout_spec.json").write_text(json.dumps(layout_spec, indent=2), encoding="utf-8")
    (out_dir / "cameras.json").write_text(json.dumps(cameras_out, indent=2), encoding="utf-8")
    return {"layout_spec": layout_spec, "cameras_count": len(cameras_out), "warnings": warnings}


def main() -> None:
    parser = argparse.ArgumentParser(description="Multi-view 2D occupancy-grid Manhattan polygon shell extractor.")
    parser.add_argument("--image-dir", required=True)
    parser.add_argument("--out-dir", required=True)
    parser.add_argument("--device", default="mps")
    parser.add_argument("--process-res", type=int, default=504)
    parser.add_argument("--cell-m", type=float, default=0.08)
    parser.add_argument("--max-notch-cols", type=int, default=2)
    args = parser.parse_args()

    res = run_occupancy_shell_pipeline(
        Path(args.image_dir),
        Path(args.out_dir),
        device=args.device,
        process_res=args.process_res,
        cell_m=args.cell_m,
        max_notch_cols=args.max_notch_cols,
    )
    print(json.dumps(res, indent=2))


if __name__ == "__main__":
    main()
