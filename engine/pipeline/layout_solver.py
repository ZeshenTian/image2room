#!/usr/bin/env python3
"""
Step 2.5 Stage B: Room-Agnostic, Polygon-Aware Deterministic 3D Furniture Layout Solver.

Accepts BOTH rectangular `bounds` AND non-rectangular `polygon_xy_m` rooms.
ZERO hardcoded room coordinates. Solves world placements purely from:
  - layout_spec.json (polygon_xy_m / bounds + openings)
  - camera_auth.json or cameras.json (K_auth + matrix_world)
  - optional metric depth map (depth_metric.npy / primary_depth.npy)
  - vlm_proposals.json (normalized 2D anchor_uv / bbox_uv, estimated dims, support/wall hints)

Enforces:
  1. Polygon wall segment projection, inward normal facing, and ray-polygon-wall intersection
  2. 2D Jordan point-in-polygon & inward wall-gap (0.015 m) clamping
  3. Wall snapping + doorway 0.85 m inward clearance
  4. Multi-tier support stacking (surface / bed_top at parent.z_max, bed height cap <= 0.50 m)
  5. Iterative collision separation + camera spawn clearance (0.40 m)
  6. Polygon-aware walkability precheck (walkable_area >= 1.5 m^2, longest_path >= 1.0 m)
"""

from __future__ import annotations

import argparse
import json
import math
from collections import deque
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import numpy as np


def _sanitize_uv(uv: list[float]) -> tuple[float, float]:
    u, v = float(uv[0]), float(uv[1])
    if u > 1.0:
        u /= 1000.0
    if v > 1.0:
        v /= 1000.0
    return (max(0.001, min(0.999, u)), max(0.001, min(0.999, v)))


def _sanitize_bbox(bbox: list[float]) -> tuple[float, float, float, float]:
    if not bbox or len(bbox) < 4:
        return (0.0, 0.0, 0.0, 0.0)
    raw = [float(x) for x in bbox[:4]]
    u0, v0, u1, v1 = [max(0.0, min(1.0, x / 1000.0 if x > 1.5 else x)) for x in raw]
    return (min(u0, u1), min(v0, v1), max(u0, u1), max(v0, v1))


def _poly_signed_area(poly_xy: list[list[float]]) -> float:
    a = 0.0
    n = len(poly_xy)
    for i in range(n):
        x0, y0 = poly_xy[i]
        x1, y1 = poly_xy[(i + 1) % n]
        a += x0 * y1 - x1 * y0
    return 0.5 * a


def _ensure_ccw_polygon(layout_spec: dict[str, Any]) -> list[list[float]]:
    poly = layout_spec.get("polygon_xy_m")
    if poly and len(poly) >= 3:
        pts = [[float(p[0]), float(p[1])] for p in poly]
        if _poly_signed_area(pts) < 0.0:
            pts = list(reversed(pts))
        return pts
    b = layout_spec["bounds"]
    return [
        [float(b["x_min"]), float(b["y_min"])],
        [float(b["x_max"]), float(b["y_min"])],
        [float(b["x_max"]), float(b["y_max"])],
        [float(b["x_min"]), float(b["y_max"])],
    ]


def _poly_wall_segments(layout_spec: dict[str, Any]) -> tuple[list[list[float]], list[dict[str, Any]]]:
    poly_xy = _ensure_ccw_polygon(layout_spec)
    n = len(poly_xy)
    segs: list[dict[str, Any]] = []
    for wi in range(n):
        pa = np.array(poly_xy[wi], dtype=np.float64)
        pb = np.array(poly_xy[(wi + 1) % n], dtype=np.float64)
        d = pb - pa
        L = float(np.linalg.norm(d))
        if L < 1e-4:
            continue
        t_hat = d / L
        # CCW polygon -> inward normal is left normal (-ty, tx)
        n_in = np.array([-t_hat[1], t_hat[0]], dtype=np.float64)
        cardinal = None
        if n_in[1] < -0.7:
            cardinal = "north"
        elif n_in[1] > 0.7:
            cardinal = "south"
        elif n_in[0] < -0.7:
            cardinal = "east"
        elif n_in[0] > 0.7:
            cardinal = "west"
        segs.append({
            "wall_idx": wi,
            "pa": pa,
            "pb": pb,
            "length": L,
            "t_hat": t_hat,
            "n_in": n_in,
            "cardinal": cardinal,
        })
    return poly_xy, segs


def _point_in_poly(x: float, y: float, poly_xy: list[list[float]]) -> bool:
    """Standard ray-casting Jordan point-in-polygon test."""
    n = len(poly_xy)
    inside = False
    j = n - 1
    for i in range(n):
        xi, yi = poly_xy[i]
        xj, yj = poly_xy[j]
        if ((yi > y) != (yj > y)) and (x < (xj - xi) * (y - yi) / ((yj - yi) if abs(yj - yi) > 1e-12 else 1e-12) + xi):
            inside = not inside
        j = i
    return inside


def _dist_point_to_segment(px: float, py: float, seg: dict[str, Any]) -> tuple[float, float, float, np.ndarray]:
    pa = seg["pa"]
    t_hat = seg["t_hat"]
    L = seg["length"]
    rel_x = px - float(pa[0])
    rel_y = py - float(pa[1])
    u_raw = rel_x * float(t_hat[0]) + rel_y * float(t_hat[1])
    u_clamped = max(0.0, min(L, u_raw))
    closest = pa + u_clamped * t_hat
    dist = math.hypot(px - float(closest[0]), py - float(closest[1]))
    return dist, u_clamped, u_raw, closest


def _ray_world_from_uv(u_norm: float, v_norm: float, cam_spec: dict[str, Any]) -> tuple[np.ndarray, np.ndarray]:
    w, h = float(cam_spec["image_width"]), float(cam_spec["image_height"])
    fx, fy = float(cam_spec["fx_px"]), float(cam_spec["fy_px"])
    cx, cy = float(cam_spec["cx_px"]), float(cam_spec["cy_px"])
    mw = np.asarray(cam_spec["matrix_world"], dtype=np.float64)
    R_bl = mw[:3, :3]
    origin = mw[:3, 3]
    ray_cam_bl = np.array([(u_norm * w - cx) / fx, -(v_norm * h - cy) / fy, -1.0], dtype=np.float64)
    ray_w = R_bl @ ray_cam_bl
    ray_w /= max(1e-9, np.linalg.norm(ray_w))
    return origin, ray_w


def _ray_first_wall_hit(
    origin: np.ndarray,
    ray_w: np.ndarray,
    wall_segs: list[dict[str, Any]],
    z_min: float,
    z_max: float,
) -> tuple[int | None, np.ndarray | None]:
    best_t = float("inf")
    best_wi: int | None = None
    best_pt: np.ndarray | None = None
    for seg in wall_segs:
        pa = seg["pa"]
        t_hat = seg["t_hat"]
        n_in = seg["n_in"]
        L = seg["length"]
        denom = float(ray_w[0] * n_in[0] + ray_w[1] * n_in[1])
        if denom >= -1e-4:
            continue
        signed_d = float((origin[0] - pa[0]) * n_in[0] + (origin[1] - pa[1]) * n_in[1])
        if signed_d <= 0.02:
            continue
        t = -signed_d / denom
        if t <= 0.1 or t >= best_t:
            continue
        pt = origin + t * ray_w
        if pt[2] < z_min - 0.5 or pt[2] > z_max + 0.5:
            continue
        u = float((pt[0] - pa[0]) * t_hat[0] + (pt[1] - pa[1]) * t_hat[1])
        if u < -0.05 or u > L + 0.05:
            continue
        best_t = t
        best_wi = int(seg["wall_idx"])
        best_pt = pt
    return best_wi, best_pt


def resolve_surfaces(
    vlm_data: dict[str, Any],
    cameras_list: list[dict[str, Any]],
    wall_segs: list[dict[str, Any]],
    z_min: float,
    z_max: float,
) -> dict[str, dict[str, str]]:
    """Map image-relative VLM surfaces across 1..N views onto polygon wall_<idx> segments."""
    vlm_surfaces = vlm_data.get("surfaces", {})
    views_surfaces = vlm_data.get("views_surfaces", [])
    probes = {
        "left_wall": [(0.15, 0.30), (0.25, 0.35)],
        "right_wall": [(0.75, 0.30), (0.85, 0.35)],
        "back_wall": [(0.45, 0.28), (0.55, 0.32)],
    }
    wall_votes: dict[int, list[dict[str, str]]] = {int(s["wall_idx"]): [] for s in wall_segs}

    view_surf_entries = []
    if views_surfaces:
        for vs in views_surfaces:
            vi = int(vs.get("view_index", 0))
            if 0 <= vi < len(cameras_list):
                view_surf_entries.append((cameras_list[vi], vs))
    if not view_surf_entries and cameras_list:
        view_surf_entries.append((cameras_list[0], vlm_surfaces))

    for cam_spec, vs in view_surf_entries:
        for img_side, uvs in probes.items():
            surf_val = vs.get(img_side)
            if not isinstance(surf_val, dict):
                continue
            for u, v in uvs:
                origin, ray_w = _ray_world_from_uv(u, v, cam_spec)
                hit_wi, _ = _ray_first_wall_hit(origin, ray_w, wall_segs, z_min, z_max)
                if hit_wi is not None and hit_wi in wall_votes:
                    wall_votes[hit_wi].append(surf_val)

    resolved: dict[str, dict[str, str]] = {}
    default_wall = (
        (vlm_surfaces.get("back_wall") if isinstance(vlm_surfaces.get("back_wall"), dict) else None)
        or (vlm_surfaces.get("right_wall") if isinstance(vlm_surfaces.get("right_wall"), dict) else None)
        or {"material_kind": "white_plaster", "color_hex": "#EAE6DF"}
    )
    for seg in wall_segs:
        wi = int(seg["wall_idx"])
        votes = [v for v in wall_votes.get(wi, []) if isinstance(v, dict)]
        if votes:
            # Vote by (material_kind, color_hex) frequency
            keys = [(v.get("material_kind", "white_plaster"), v.get("color_hex", "#EAE6DF")) for v in votes]
            win_k = max(set(keys), key=keys.count)
            mat_spec = {"material_kind": win_k[0], "color_hex": win_k[1]}
        else:
            mat_spec = dict(default_wall)
        resolved[f"wall_{wi}"] = mat_spec
        if seg["cardinal"]:
            resolved.setdefault(f"wall_{seg['cardinal']}", mat_spec)

    fl = vlm_surfaces.get("floor")
    ce = vlm_surfaces.get("ceiling")
    resolved["floor"] = dict(fl) if isinstance(fl, dict) else {"material_kind": "concrete", "color_hex": "#C5C5BE"}
    resolved["ceiling"] = dict(ce) if isinstance(ce, dict) else {"material_kind": "white_plaster", "color_hex": "#F2F0EC"}
    if vlm_data.get("window_features"):
        resolved["window_frame"] = dict(vlm_data["window_features"])
    return resolved


def _sample_depth_patch(depth_map: np.ndarray, u_norm: float, v_norm: float, radius: int = 3) -> float:
    dh, dw = depth_map.shape
    ud = int(np.clip(round(u_norm * dw), 0, dw - 1))
    vd = int(np.clip(round(v_norm * dh), 0, dh - 1))
    u0, u1 = max(0, ud - radius), min(dw, ud + radius + 1)
    v0, v1 = max(0, vd - radius), min(dh, vd + radius + 1)
    patch = depth_map[v0:v1, u0:u1]
    valid = patch[np.isfinite(patch) & (patch > 0.15) & (patch < 20.0)]
    if valid.size == 0:
        return 2.5
    return float(np.median(valid))


def backproject_point(
    u_norm: float,
    v_norm: float,
    depth_map: np.ndarray | None,
    cam_spec: dict[str, Any],
    wall_segs: list[dict[str, Any]],
    floor_z: float,
    z_max: float,
    ground_uv: tuple[float, float] | None = None,
    prefer_ground_plane: bool = False,
) -> tuple[np.ndarray, float]:
    w, h = float(cam_spec["image_width"]), float(cam_spec["image_height"])
    fx, fy = float(cam_spec["fx_px"]), float(cam_spec["fy_px"])
    cx, cy = float(cam_spec["cx_px"]), float(cam_spec["cy_px"])
    mw = np.asarray(cam_spec["matrix_world"], dtype=np.float64)
    R_bl = mw[:3, :3]
    t_bl = mw[:3, 3]

    if depth_map is not None:
        d = _sample_depth_patch(depth_map, u_norm, v_norm, radius=3)
        x_c = (u_norm * w - cx) / fx * d
        y_c = (v_norm * h - cy) / fy * d
        p_world = R_bl @ np.array([x_c, -y_c, -d], dtype=np.float64) + t_bl
        return p_world, d

    # In Lite mode (no metric depth), intersect visible floor contact ground_uv with z = floor_z
    # so freestanding floor items land at true room depth instead of being pasted onto the back wall.
    if prefer_ground_plane and ground_uv is not None:
        gu, gv = ground_uv
        origin_g, ray_g = _ray_world_from_uv(gu, gv, cam_spec)
        if ray_g[2] < -0.04:
            # Blend eye-level camera height with realistic seated/interior shot height (~1.20m)
            eff_cam_z = min(float(origin_g[2]), floor_z + 1.25)
            t_ground = (floor_z - eff_cam_z) / float(ray_g[2])
            _, wall_pt_g = _ray_first_wall_hit(origin_g, ray_g, wall_segs, floor_z, z_max)
            t_wall_g = float(np.linalg.norm(wall_pt_g - origin_g)) if wall_pt_g is not None else 999.0
            if 0.45 <= t_ground <= 16.0:
                t_hit_g = min(t_ground, max(0.45, t_wall_g - 0.35))
                p_world_g = origin_g + t_hit_g * ray_g
                p_world_g[2] = floor_z
                return p_world_g, float(t_hit_g)

    # Fallback when depth_map is omitted: intersect camera ray with floor plane or polygon walls
    origin, ray_w = _ray_world_from_uv(u_norm, v_norm, cam_spec)
    t_floor = (floor_z + 0.35 - origin[2]) / ray_w[2] if ray_w[2] < -0.05 else 999.0
    _, wall_pt = _ray_first_wall_hit(origin, ray_w, wall_segs, floor_z, z_max)
    t_wall = float(np.linalg.norm(wall_pt - origin)) if wall_pt is not None else 999.0
    t_hit = min(t_floor if t_floor > 0.2 else 999.0, max(0.3, t_wall - 0.35))
    if t_hit > 50.0:
        t_hit = 2.5
    p_world = origin + t_hit * ray_w
    return p_world, float(t_hit)


@dataclass
class SolvedItem:
    id: str
    category: str
    asset_tier: str
    support_type: str
    support_target_id: str | None
    dims_local: list[float]  # [width_x, depth_y, height_z]
    center: list[float]      # [x, y, z_min]
    yaw_deg: float
    snapped_wall: str | None
    primary_color_hex: str
    secondary_color_hex: str
    style_notes: str
    raw_anchor_world: list[float]
    raw_depth_m: float
    bbox_uv: list[float]
    frame_color_hex: str = ""
    accent_color_hex: str = ""
    pattern: str = "solid"
    parted_sides: bool = False
    pillow_count: int = 2
    elevation_m: float = 0.0
    opening_width_m: float | None = None
    curtain_flanks_m: list[float] | None = None
    view_index: int = 0
    constraints_applied: list[str] = field(default_factory=list)

    def world_xy_half_extents(self) -> tuple[float, float]:
        w, d, _ = self.dims_local
        ang = math.radians(self.yaw_deg)
        c, s = abs(math.cos(ang)), abs(math.sin(ang))
        return (0.5 * (w * c + d * s), 0.5 * (w * s + d * c))

    def obb_corners_xy(self) -> list[tuple[float, float]]:
        w, d, _ = self.dims_local
        hw, hd = 0.5 * w, 0.5 * d
        ang = math.radians(self.yaw_deg)
        ca, sa = math.cos(ang), math.sin(ang)
        cx, cy = self.center[0], self.center[1]
        corners = []
        for lx, ly in ((-hw, -hd), (hw, -hd), (hw, hd), (-hw, hd)):
            corners.append((cx + lx * ca - ly * sa, cy + lx * sa + ly * ca))
        return corners

    def aabb_xy(self) -> tuple[float, float, float, float]:
        hx, hy = self.world_xy_half_extents()
        return (self.center[0] - hx, self.center[0] + hx, self.center[1] - hy, self.center[1] + hy)


def _clamp_inside_polygon(
    item: SolvedItem,
    poly_xy: list[list[float]],
    wall_segs: list[dict[str, Any]],
    wall_gap: float = 0.015,
) -> None:
    """Keep item center and all 4 OBB corners strictly inside polygon_xy_m with >= wall_gap clearance."""
    # 1. Pull center inside polygon first if needed
    if not _point_in_poly(item.center[0], item.center[1], poly_xy):
        best_seg = None
        best_d = float("inf")
        best_cl = None
        for seg in wall_segs:
            d, _, _, cl = _dist_point_to_segment(item.center[0], item.center[1], seg)
            if d < best_d:
                best_d = d
                best_seg = seg
                best_cl = cl
        if best_seg is not None and best_cl is not None:
            hx, hy = item.world_xy_half_extents()
            inset = wall_gap + min(hx, hy) + 0.05
            n_in = best_seg["n_in"]
            item.center[0] = float(best_cl[0] + inset * n_in[0])
            item.center[1] = float(best_cl[1] + inset * n_in[1])

    # 2. Iteratively push back any OBB corner outside polygon or violating wall_gap
    for _ in range(5):
        shifted = False
        for cx_pt, cy_pt in item.obb_corners_xy():
            outside = not _point_in_poly(cx_pt, cy_pt, poly_xy)
            # Find nearest segment whose line separates corner from room interior
            violated_seg = None
            violated_push = 0.0
            best_seg_dist = float("inf")
            for seg in wall_segs:
                pa = seg["pa"]
                n_in = seg["n_in"]
                L = seg["length"]
                _, _, u_raw, _ = _dist_point_to_segment(cx_pt, cy_pt, seg)
                if u_raw < -0.15 or u_raw > L + 0.15:
                    continue
                signed_v = float((cx_pt - pa[0]) * n_in[0] + (cy_pt - pa[1]) * n_in[1])
                center_v = float((item.center[0] - pa[0]) * n_in[0] + (item.center[1] - pa[1]) * n_in[1])
                if outside:
                    dist_seg = abs(signed_v)
                    if signed_v < wall_gap and dist_seg < best_seg_dist:
                        best_seg_dist = dist_seg
                        violated_seg = seg
                        violated_push = wall_gap - signed_v
                else:
                    if 0.0 <= center_v and signed_v < wall_gap:
                        push = wall_gap - signed_v
                        if push > violated_push:
                            violated_push = push
                            violated_seg = seg
            if violated_seg is not None and violated_push > 1e-4:
                n_in = violated_seg["n_in"]
                item.center[0] += violated_push * float(n_in[0])
                item.center[1] += violated_push * float(n_in[1])
                shifted = True
                break
        if not shifted:
            break


def _choose_snap_wall(
    p_world: np.ndarray,
    anchor_uv: tuple[float, float],
    child_anchors: list[np.ndarray],
    wall_side_in_image: str,
    cam_spec: dict[str, Any],
    wall_segs: list[dict[str, Any]],
    z_min: float,
    z_max: float,
    item_width: float,
    wall_label_prior: dict[str, int] | None = None,
) -> dict[str, Any]:
    mapped = cam_spec.get("wall_indices", {}).get(wall_side_in_image)
    if mapped is not None:
        return next(seg for seg in wall_segs if seg["wall_idx"] == mapped)
    origin, ray_w = _ray_world_from_uv(anchor_uv[0], anchor_uv[1], cam_spec)
    ray_hit_wi, _ = _ray_first_wall_hit(origin, ray_w, wall_segs, z_min, z_max)

    ref_pt = np.mean(child_anchors, axis=0) if child_anchors else p_world

    img_hint_wi = None
    if wall_side_in_image == "left_wall":
        o_l, r_l = _ray_world_from_uv(0.22, 0.30, cam_spec)
        img_hint_wi, _ = _ray_first_wall_hit(o_l, r_l, wall_segs, z_min, z_max)
    elif wall_side_in_image == "right_wall":
        o_r, r_r = _ray_world_from_uv(0.78, 0.30, cam_spec)
        img_hint_wi, _ = _ray_first_wall_hit(o_r, r_r, wall_segs, z_min, z_max)
    elif wall_side_in_image == "back_wall":
        o_b, r_b = _ray_world_from_uv(0.50, 0.30, cam_spec)
        img_hint_wi, _ = _ray_first_wall_hit(o_b, r_b, wall_segs, z_min, z_max)

    prior_wi = wall_label_prior.get(wall_side_in_image) if wall_label_prior else None

    best_seg = wall_segs[0]
    best_score = float("inf")
    for seg in wall_segs:
        wi = int(seg["wall_idx"])
        d, _, u_raw, _ = _dist_point_to_segment(float(ref_pt[0]), float(ref_pt[1]), seg)
        score = d
        # Mild penalty if projection falls outside segment span or segment is shorter than item
        if u_raw < -0.1 or u_raw > seg["length"] + 0.1:
            score += 0.35
        if seg["length"] < item_width * 0.75:
            score += 0.60
        if wi == ray_hit_wi:
            score -= 0.10
        if wi == img_hint_wi:
            score -= 0.45
        if wi == prior_wi:
            score -= 0.30
        if score < best_score:
            best_score = score
            best_seg = seg
    return best_seg


def _snap_to_wall(
    item: SolvedItem,
    seg: dict[str, Any],
    anchor_world: np.ndarray,
    child_anchors: list[np.ndarray],
    cam_pos: np.ndarray,
    wall_gap: float = 0.015,
) -> None:
    pa = seg["pa"]
    t_hat = seg["t_hat"]
    n_in = seg["n_in"]
    L = seg["length"]

    # Local +Y faces inward normal (n_in) -> yaw = atan2(-n_in.x, n_in.y)
    item.yaw_deg = round(math.degrees(math.atan2(-float(n_in[0]), float(n_in[1]))), 2)
    half_w = 0.5 * item.dims_local[0]
    half_d = 0.5 * item.dims_local[1]
    v_target = half_d + wall_gap

    # Ray-consistent projection along t_hat onto plane v_in == v_target
    cam_v = float((cam_pos[0] - pa[0]) * n_in[0] + (cam_pos[1] - pa[1]) * n_in[1])
    anc_v = float((anchor_world[0] - pa[0]) * n_in[0] + (anchor_world[1] - pa[1]) * n_in[1])
    dv = anc_v - cam_v
    if abs(dv) > 0.25 and (v_target - cam_v) * dv > 0:
        t_ratio = max(0.6, min(1.8, (v_target - cam_v) / dv))
        pt_ray = cam_pos[:2] + t_ratio * (anchor_world[:2] - cam_pos[:2])
        u_ray = float((pt_ray[0] - pa[0]) * t_hat[0] + (pt_ray[1] - pa[1]) * t_hat[1])
    else:
        u_ray = float((anchor_world[0] - pa[0]) * t_hat[0] + (anchor_world[1] - pa[1]) * t_hat[1])

    u_anc = float((anchor_world[0] - pa[0]) * t_hat[0] + (anchor_world[1] - pa[1]) * t_hat[1])
    if child_anchors:
        u_child = float(np.mean([(c[0] - pa[0]) * t_hat[0] + (c[1] - pa[1]) * t_hat[1] for c in child_anchors]))
        u_target = 0.45 * u_ray + 0.55 * u_child
    else:
        u_min_c = min(L * 0.5, half_w + wall_gap)
        u_max_c = max(L * 0.5, L - half_w - wall_gap)
        u_ray_clamped = max(u_min_c, min(u_max_c, u_ray))
        alpha = 0.5 if max(item.dims_local[0], item.dims_local[1]) >= 1.0 else 0.2
        u_target = (1.0 - alpha) * u_anc + alpha * u_ray_clamped

    u_min_c = min(L * 0.5, half_w + wall_gap)
    u_max_c = max(L * 0.5, L - half_w - wall_gap)
    u_target = max(u_min_c, min(u_max_c, u_target))

    pos_xy = pa + u_target * t_hat + v_target * n_in
    item.center[0] = float(pos_xy[0])
    item.center[1] = float(pos_xy[1])
    item.snapped_wall = f"wall_{seg['wall_idx']}"
    item.constraints_applied.append(f"wall_snap:wall_{seg['wall_idx']}")


def _resolve_opening_seg(op: dict[str, Any], wall_segs: list[dict[str, Any]]) -> tuple[dict[str, Any] | None, float, float]:
    seg = None
    if "wall_idx" in op:
        wi = int(op["wall_idx"])
        seg = next((s for s in wall_segs if s["wall_idx"] == wi), None)
        if seg is not None:
            return seg, float(op["u_min"]), float(op["u_max"])
    side = op.get("wall")
    if side:
        seg = next((s for s in wall_segs if s["cardinal"] == side), None)
        if seg is not None:
            # Convert legacy world-coordinate u_min/u_max to segment local [0, L]
            pa, pb = seg["pa"], seg["pb"]
            t_hat = seg["t_hat"]
            if side in ("north", "south"):
                p0 = np.array([float(op["u_min"]), pa[1]])
                p1 = np.array([float(op["u_max"]), pa[1]])
            else:
                p0 = np.array([pa[0], float(op["u_min"])])
                p1 = np.array([pa[0], float(op["u_max"])])
            u0 = float(np.dot(p0 - pa, t_hat))
            u1 = float(np.dot(p1 - pa, t_hat))
            return seg, min(u0, u1), max(u0, u1)
    return None, 0.0, 0.0


def _enforce_door_clearance(
    item: SolvedItem,
    openings: list[dict[str, Any]],
    wall_segs: list[dict[str, Any]],
    door_clear_m: float = 0.85,
) -> None:
    if item.support_type == "floor_cover":
        return
    for op in openings:
        kind = op.get("kind", "")
        if "door" not in kind and float(op.get("z_min", 1.0)) > 0.35:
            continue
        seg, u0_raw, u1_raw = _resolve_opening_seg(op, wall_segs)
        if seg is None:
            continue
        pa = seg["pa"]
        t_hat = seg["t_hat"]
        n_in = seg["n_in"]
        u0, u1 = u0_raw - 0.10, u1_raw + 0.10
        eff_clear = 0.45 if kind == "balcony_door" else door_clear_m

        corners = item.obb_corners_xy() + [(item.center[0], item.center[1])]
        us = [float((c[0] - pa[0]) * t_hat[0] + (c[1] - pa[1]) * t_hat[1]) for c in corners]
        vs = [float((c[0] - pa[0]) * n_in[0] + (c[1] - pa[1]) * n_in[1]) for c in corners]
        iu0, iu1 = min(us), max(us)
        iv0, iv1 = min(vs), max(vs)

        ou = min(iu1, u1) - max(iu0, u0)
        ov = min(iv1, eff_clear) - max(iv0, 0.0)
        if ou > 0.0 and ov > 0.0:
            u_center = float((item.center[0] - pa[0]) * t_hat[0] + (item.center[1] - pa[1]) * t_hat[1])
            z_cu = 0.5 * (u0 + u1)
            if ou <= ov * 1.6:
                shift = (ou + 0.03) if u_center >= z_cu else -(ou + 0.03)
                item.center[0] += shift * float(t_hat[0])
                item.center[1] += shift * float(t_hat[1])
            else:
                shift = ov + 0.04
                item.center[0] += shift * float(n_in[0])
                item.center[1] += shift * float(n_in[1])
            item.constraints_applied.append(f"door_clear:wall_{seg['wall_idx']}_{door_clear_m}m")


def _separate_floor_collisions(
    floor_items: list[SolvedItem],
    poly_xy: list[list[float]],
    wall_segs: list[dict[str, Any]],
    cam_pos: np.ndarray,
    min_gap: float = 0.025,
    wall_gap: float = 0.015,
) -> None:
    solid = [it for it in floor_items if it.support_type != "floor_cover"]
    solid.sort(key=lambda it: it.dims_local[0] * it.dims_local[1], reverse=True)
    seg_by_name = {f"wall_{s['wall_idx']}": s for s in wall_segs}

    for _ in range(25):
        moved = False
        for i in range(len(solid)):
            for j in range(i + 1, len(solid)):
                a, b = solid[i], solid[j]
                ax0, ax1, ay0, ay1 = a.aabb_xy()
                bx0, bx1, by0, by1 = b.aabb_xy()
                ox = min(ax1, bx1) - max(ax0, bx0) + min_gap
                oy = min(ay1, by1) - max(ay0, by0) + min_gap
                if ox > 0.0 and oy > 0.0:
                    snap_seg = seg_by_name.get(b.snapped_wall or "")
                    if snap_seg is not None:
                        t_hat = snap_seg["t_hat"]
                        du = (b.center[0] - a.center[0]) * float(t_hat[0]) + (b.center[1] - a.center[1]) * float(t_hat[1])
                        sgn = 1.0 if du >= 0 else -1.0
                        push = ox * abs(float(t_hat[0])) + oy * abs(float(t_hat[1]))
                        b.center[0] += sgn * push * float(t_hat[0])
                        b.center[1] += sgn * push * float(t_hat[1])
                    else:
                        if ox < oy:
                            dx_dir = 1.0 if b.center[0] >= a.center[0] else -1.0
                            b.center[0] += dx_dir * ox
                        else:
                            dy_dir = 1.0 if b.center[1] >= a.center[1] else -1.0
                            b.center[1] += dy_dir * oy
                    _clamp_inside_polygon(b, poly_xy, wall_segs, wall_gap=wall_gap)
                    if "aabb_separated" not in b.constraints_applied:
                        b.constraints_applied.append("aabb_separated")
                    moved = True
        if not moved:
            break

    for it in solid:
        ax0, ax1, ay0, ay1 = it.aabb_xy()
        pad = 0.40
        if (ax0 - pad <= cam_pos[0] <= ax1 + pad) and (ay0 - pad <= cam_pos[1] <= ay1 + pad):
            dx = it.center[0] - float(cam_pos[0])
            dy = it.center[1] - float(cam_pos[1])
            if abs(dy) >= abs(dx):
                it.center[1] += math.copysign(0.35, dy if dy != 0 else 1.0)
            else:
                it.center[0] += math.copysign(0.35, dx if dx != 0 else 1.0)
            _clamp_inside_polygon(it, poly_xy, wall_segs, wall_gap=wall_gap)
            it.constraints_applied.append("camera_spawn_clear")


def compute_walkability_metrics(
    floor_items: list[SolvedItem],
    poly_xy: list[list[float]],
    wall_segs: list[dict[str, Any]],
    bounds: dict[str, float],
    cam_pos: np.ndarray,
    capsule_radius: float = 0.25,
    grid_step: float = 0.05,
) -> dict[str, Any]:
    x0, x1 = float(bounds["x_min"]) + 0.05, float(bounds["x_max"]) - 0.05
    y0, y1 = float(bounds["y_min"]) + 0.05, float(bounds["y_max"]) - 0.05
    nx = max(1, int((x1 - x0) / grid_step) + 1)
    ny = max(1, int((y1 - y0) / grid_step) + 1)

    obstacles = [it.aabb_xy() for it in floor_items if it.support_type != "floor_cover" and it.dims_local[2] > 0.15]
    standable = np.zeros((nx, ny), dtype=bool)
    for ix in range(nx):
        x = x0 + ix * grid_step
        for iy in range(ny):
            y = y0 + iy * grid_step
            if not _point_in_poly(x, y, poly_xy):
                continue
            wall_too_close = False
            for seg in wall_segs:
                d_seg, _, _, _ = _dist_point_to_segment(x, y, seg)
                if d_seg < capsule_radius:
                    wall_too_close = True
                    break
            if wall_too_close:
                continue
            blocked = False
            for ox0, ox1, oy0, oy1 in obstacles:
                cx = max(ox0, min(x, ox1))
                cy = max(oy0, min(y, oy1))
                if (x - cx) ** 2 + (y - cy) ** 2 < capsule_radius ** 2:
                    blocked = True
                    break
            if not blocked:
                standable[ix, iy] = True

    seed = None
    cxi = int(round((float(cam_pos[0]) - x0) / grid_step))
    cyi = int(round((float(cam_pos[1]) - y0) / grid_step))
    for r in range(0, 14):
        for dx in range(-r, r + 1):
            for dy in range(-r, r + 1):
                ix, iy = cxi + dx, cyi + dy
                if 0 <= ix < nx and 0 <= iy < ny and standable[ix, iy]:
                    seed = (ix, iy)
                    break
            if seed is not None:
                break
        if seed is not None:
            break
    if seed is None:
        ys, xs = np.where(standable)
        if len(xs) > 0:
            seed = (int(ys[0]), int(xs[0]))

    if seed is None:
        return {"walkable_area_m2": 0.0, "longest_unobstructed_path_m": 0.0, "ok": False}

    vis = {seed}
    q = deque([seed])
    while q:
        ix, iy = q.popleft()
        for dx, dy in ((1, 0), (-1, 0), (0, 1), (0, -1)):
            jx, jy = ix + dx, iy + dy
            if 0 <= jx < nx and 0 <= jy < ny and (jx, jy) not in vis and standable[jx, jy]:
                vis.add((jx, jy))
                q.append((jx, jy))

    cell_area = grid_step * grid_step
    walkable_area = len(vis) * cell_area

    pts = np.array([(x0 + ix * grid_step, y0 + iy * grid_step) for ix, iy in vis], dtype=np.float64)
    longest_path = 0.0
    if len(pts) > 1:
        step_pts = pts[:: max(1, len(pts) // 160)]
        for i in range(len(step_pts)):
            p_a = step_pts[i]
            for j in range(i + 1, len(step_pts)):
                p_b = step_pts[j]
                dist = float(np.linalg.norm(p_b - p_a))
                if dist <= longest_path:
                    continue
                n_s = max(2, int(dist / (grid_step * 0.8)))
                clear = True
                for t in np.linspace(0.0, 1.0, n_s):
                    px, py = p_a[0] + t * (p_b[0] - p_a[0]), p_a[1] + t * (p_b[1] - p_a[1])
                    ix = int(round((px - x0) / grid_step))
                    iy = int(round((py - y0) / grid_step))
                    if not (0 <= ix < nx and 0 <= iy < ny and standable[ix, iy]):
                        clear = False
                        break
                if clear:
                    longest_path = dist

    return {
        "walkable_area_m2": round(walkable_area, 3),
        "longest_unobstructed_path_m": round(longest_path, 3),
        "ok": walkable_area >= 1.5 and longest_path >= 1.0,
        "standable_grid": standable,
        "origin": [x0, y0],
        "grid_step": grid_step,
    }


def _canonical_category(cat: str) -> str:
    c = (cat or "").lower().strip()
    if c in ("painting", "wall_art", "artwork"):
        return "wall_art"
    if c in ("headboard", "headboard_panel"):
        return "headboard"
    if c in ("side_table", "nightstand"):
        return "nightstand"
    if c in ("plant", "plant_pot"):
        return "plant_pot"
    if c in ("suitcase", "luggage"):
        return "suitcase"
    if c in ("glass_partition", "shower_enclosure", "partition"):
        return "glass_partition"
    if c in ("books", "book_stack"):
        return "book"
    if c in ("minibar", "cabinet"):
        return "tv_cabinet"
    if c in ("candlestick", "candle_holder", "candles", "decor"):
        return "candle"
    if c in ("heater", "radiator_panel"):
        return "radiator"
    return c


def _normalize_support_type(p: dict[str, Any]) -> str:
    stype = p.get("support_type", "floor")
    cat = (p.get("category") or "").lower()
    pid = (p.get("id") or "").lower()
    notes = (p.get("style_notes") or "").lower()
    par = p.get("support_target_id")

    if cat in ("bed", "tv_cabinet", "sofa", "armchair", "chair", "desk", "wardrobe", "nightstand"):
        return "floor"
    if cat == "curtain" or stype == "window_trim":
        return "window_trim"
    if cat in ("ceiling_light", "ceiling_fan") or stype == "ceiling_hang":
        return "ceiling_hang"
    if cat == "radiator":
        return "wall_mount"
    if stype == "wall_mount":
        return "wall_mount"
    if cat in ("wall_art", "headboard", "tv") and (stype in ("surface", "floor") and not par):
        return "wall_mount"
    if cat == "shelf" and stype == "surface" and not par:
        return "wall_mount"
    if cat not in ("bed", "sofa") and ("headboard" in pid or "headboard" in notes) and not par:
        return "wall_mount"
    if stype in ("surface", "bed_top") and not par:
        return "floor"
    return stype


def _dedup_multiview_proposals(backprojected: dict[str, dict[str, Any]]) -> dict[str, dict[str, Any]]:
    """Merge duplicate detections of the same canonical category within 0.65m across views."""
    records = list(backprojected.items())
    # Sort by descending bbox_uv area so fullest unoccluded view wins
    def _bbox_area(rec: dict[str, Any]) -> float:
        u0, v0, u1, v1 = rec["bbox_uv"]
        return max(0.0, u1 - u0) * max(0.0, v1 - v0)

    records.sort(key=lambda kv: (_bbox_area(kv[1]), -kv[1]["view_index"]), reverse=True)
    kept: dict[str, dict[str, Any]] = {}
    id_remap: dict[str, str] = {}

    for pid, rec in records:
        p = rec["prop"]
        ccat = _canonical_category(p.get("category", ""))
        stype = rec["norm_support_type"]
        pw = rec["p_world"]
        dup_of = None
        for k_id, k_rec in kept.items():
            if rec["view_index"] == k_rec["view_index"]:
                continue
            kp = k_rec["prop"]
            if _canonical_category(kp.get("category", "")) != ccat:
                continue
            if k_rec["norm_support_type"] != stype:
                continue
            kw = k_rec["p_world"]
            d_xy = math.hypot(float(pw[0] - kw[0]), float(pw[1] - kw[1]))
            d_z = abs(float(pw[2] - kw[2]))
            if d_xy <= 0.65 and d_z <= 0.65:
                dup_of = k_id
                break
        if dup_of is not None:
            id_remap[pid] = dup_of
        else:
            kept[pid] = rec

    if id_remap:
        for _, rec in kept.items():
            par = rec["prop"].get("support_target_id")
            if par in id_remap:
                rec["prop"]["support_target_id"] = id_remap[par]
    return kept


def solve_scene_layout(
    layout_spec: dict[str, Any],
    cameras_list: list[dict[str, Any]],
    depths_arr: np.ndarray | None,
    vlm_data: dict[str, Any],
) -> dict[str, Any]:
    """Full Step 2.5 polygon-aware solver: multi-view back-project, dedup, solve 3D constraints."""
    poly_xy, wall_segs = _poly_wall_segments(layout_spec)
    bounds = layout_spec.get("bounds") or {
        "x_min": min(p[0] for p in poly_xy),
        "x_max": max(p[0] for p in poly_xy),
        "y_min": min(p[1] for p in poly_xy),
        "y_max": max(p[1] for p in poly_xy),
        "z_min": float(layout_spec.get("z_min", 0.0)),
        "z_max": float(layout_spec.get("z_max", 2.7)),
    }
    floor_z = float(bounds.get("z_min", 0.0))
    z_max = float(bounds.get("z_max", layout_spec.get("z_max", 2.7)))
    openings = [dict(op) for op in layout_spec.get("openings", [])]
    cam_spec_primary = cameras_list[0]
    cam_pos_primary = np.asarray(cam_spec_primary["matrix_world"], dtype=np.float64)[:3, 3]

    surfaces = resolve_surfaces(vlm_data, cameras_list, wall_segs, floor_z, z_max)

    # Propagate VLM window_features (e.g. 3x3 mullions) onto detected window openings
    wf = vlm_data.get("window_features", {})
    mullion_grid = wf.get("mullion_grid", "")
    if not mullion_grid or mullion_grid == "none":
        for p in vlm_data.get("furniture_proposals", []):
            mg = p.get("is_window_mullion_grid", "")
            if mg and mg != "none":
                mullion_grid = mg
                break
    if mullion_grid and mullion_grid != "none":
        for op in openings:
            if op.get("kind") == "window" and not op.get("mullion_grid"):
                op["mullion_grid"] = mullion_grid

    raw_props = vlm_data.get("furniture_proposals", [])
    backprojected: dict[str, dict[str, Any]] = {}
    for p in raw_props:
        v_idx = max(0, min(len(cameras_list) - 1, int(p.get("view_index", 0) or 0)))
        cam_v = cameras_list[v_idx]
        if depths_arr is not None:
            depth_v = depths_arr[v_idx] if (depths_arr.ndim == 3 and v_idx < depths_arr.shape[0]) else (
                depths_arr[0] if depths_arr.ndim == 3 else depths_arr
            )
        else:
            depth_v = None
        au, av = _sanitize_uv(p["anchor_uv"])
        norm_stype = _normalize_support_type(p)
        raw_guv = p.get("ground_uv")
        guv = _sanitize_uv(raw_guv) if isinstance(raw_guv, (list, tuple)) and len(raw_guv) >= 2 else None
        prefer_ground = (
            depth_v is None
            and norm_stype == "floor"
            and p.get("wall_snap_hint", "free_standing") == "free_standing"
            and guv is not None
        )
        p_w, d_m = backproject_point(
            au,
            av,
            depth_v,
            cam_v,
            wall_segs,
            floor_z,
            z_max,
            ground_uv=guv,
            prefer_ground_plane=prefer_ground,
        )
        backprojected[p["id"]] = {
            "prop": dict(p),
            "view_index": v_idx,
            "cam_spec": cam_v,
            "norm_support_type": norm_stype,
            "anchor_uv": (au, av),
            "bbox_uv": list(_sanitize_bbox(p["bbox_uv"])),
            "p_world": p_w,
            "depth_m": d_m,
        }

    backprojected = _dedup_multiview_proposals(backprojected)

    children_by_parent: dict[str, list[np.ndarray]] = {}
    for _, rec in backprojected.items():
        par = rec["prop"].get("support_target_id")
        if par and (
            rec["prop"].get("wall_snap_hint") in ("back_against_wall", "side_against_wall")
            or _canonical_category(rec["prop"].get("category", "")) == "pillow_set"
        ):
            children_by_parent.setdefault(par, []).append(rec["p_world"])

    solved_map: dict[str, SolvedItem] = {}
    floor_items: list[SolvedItem] = []
    mounted_items: list[SolvedItem] = []
    child_items: list[SolvedItem] = []

    def _make_item_base(pid: str, rec: dict[str, Any], stype: str, w_m: float, d_m: float, h_m: float, z0: float) -> SolvedItem:
        p = rec["prop"]
        p_w = rec["p_world"]
        return SolvedItem(
            id=pid,
            category=p["category"],
            asset_tier=p.get("asset_tier", "hard_surface_bpy"),
            support_type=stype,
            support_target_id=p.get("support_target_id") if stype in ("surface", "bed_top") else None,
            dims_local=[round(w_m, 3), round(d_m, 3), round(h_m, 3)],
            center=[float(p_w[0]), float(p_w[1]), z0],
            yaw_deg=0.0,
            snapped_wall=None,
            primary_color_hex=p.get("primary_color_hex", "#888888"),
            secondary_color_hex=p.get("secondary_color_hex", "#444444"),
            style_notes=p.get("style_notes", ""),
            raw_anchor_world=[round(float(x), 4) for x in p_w],
            raw_depth_m=round(rec["depth_m"], 3),
            bbox_uv=[round(x, 4) for x in rec["bbox_uv"]],
            frame_color_hex=p.get("frame_color_hex", "") or p.get("secondary_color_hex", ""),
            accent_color_hex=p.get("accent_color_hex", "") or p.get("secondary_color_hex", ""),
            pattern=p.get("pattern", "solid") or "solid",
            parted_sides=bool(p.get("parted_sides", False)),
            pillow_count=max(1, min(3, int(p.get("pillow_count", 2) or 2))),
            elevation_m=float(p.get("elevation_m", 0.0) or 0.0),
            view_index=rec["view_index"],
            constraints_applied=[],
        )

    # Identify walls that contain daylight openings (windows / balcony doors) so side consoles keep clean corner clearance
    window_wall_idxs: set[int] = set()
    for op in openings:
        if op.get("kind") in ("window", "balcony_door"):
            op_seg, _, _ = _resolve_opening_seg(op, wall_segs)
            if op_seg is not None:
                window_wall_idxs.add(int(op_seg["wall_idx"]))
    seg_by_idx_pre = {int(s["wall_idx"]): s for s in wall_segs}

    # 1. Floor and floor_cover items
    floor_recs = [
        (pid, rec) for pid, rec in backprojected.items()
        if rec["norm_support_type"] in ("floor", "floor_cover")
    ]
    floor_recs.sort(
        key=lambda kv: float(kv[1]["prop"]["estimated_dims_m"]["width"]) * float(kv[1]["prop"]["estimated_dims_m"]["depth"]),
        reverse=True,
    )
    wall_label_prior: dict[tuple[int, str], int] = {}

    for pid, rec in floor_recs:
        p = rec["prop"]
        cam_v = rec["cam_spec"]
        cam_pos_v = np.asarray(cam_v["matrix_world"], dtype=np.float64)[:3, 3]
        stype = rec["norm_support_type"]
        dims = p["estimated_dims_m"]
        w_m = max(0.15, float(dims["width"]))
        d_m = max(0.15, float(dims["depth"]))
        h_m = max(0.01, float(dims["height"]))
        ccat_fl = _canonical_category(p.get("category", ""))
        if ccat_fl == "bed":
            h_m = min(h_m, 0.50)
        # Sofas and TV consoles always have front seating/console width >= depth; guard against VLM axis swap
        if ccat_fl in ("sofa", "tv_cabinet") and d_m > w_m * 1.15:
            w_m, d_m = d_m, w_m
        p_w = rec["p_world"]

        item = _make_item_base(pid, rec, stype, w_m, d_m, h_m, floor_z)
        item.constraints_applied.append("floor_grounding")

        snap_hint = p.get("wall_snap_hint", "free_standing")
        if stype == "floor" and snap_hint in ("back_against_wall", "side_against_wall", "corner"):
            w_img_lbl = p.get("wall_side_in_image", "none")
            # Build per-view prior dict
            view_prior = {lbl: wi for (vi_k, lbl), wi in wall_label_prior.items() if vi_k == rec["view_index"]}
            seg = _choose_snap_wall(
                p_w,
                rec["anchor_uv"],
                children_by_parent.get(pid, []),
                w_img_lbl,
                cam_v,
                wall_segs,
                floor_z,
                z_max,
                w_m,
                wall_label_prior=view_prior,
            )
            if w_img_lbl != "none" and (rec["view_index"], w_img_lbl) not in wall_label_prior and w_m * d_m >= 1.5:
                wall_label_prior[(rec["view_index"], w_img_lbl)] = int(seg["wall_idx"])
            # Prevent oversized side-wall media consoles from slamming into an adjacent window/curtain corner
            if ccat_fl == "tv_cabinet" and int(seg["wall_idx"]) not in window_wall_idxs:
                pa_m, pb_m = seg["pa"], seg["pb"]
                L_m = seg["length"]
                adj_pa_win = False
                adj_pb_win = False
                for w_wi in window_wall_idxs:
                    w_seg = seg_by_idx_pre.get(w_wi)
                    if w_seg is None:
                        continue
                    if min(np.linalg.norm(pa_m - w_seg["pa"]), np.linalg.norm(pa_m - w_seg["pb"])) < 0.08:
                        adj_pa_win = True
                    if min(np.linalg.norm(pb_m - w_seg["pa"]), np.linalg.norm(pb_m - w_seg["pb"])) < 0.08:
                        adj_pb_win = True
                if adj_pa_win or adj_pb_win:
                    max_console_w = max(1.60, min(2.30, L_m * 0.55))
                    if item.dims_local[0] > max_console_w:
                        item.dims_local[0] = round(max_console_w, 3)
                        item.constraints_applied.append("console_length_cap")
            _snap_to_wall(item, seg, p_w, children_by_parent.get(pid, []), cam_pos_v, wall_gap=0.015)
            if ccat_fl == "tv_cabinet" and int(seg["wall_idx"]) not in window_wall_idxs:
                pa_m, pb_m, t_m, n_m, L_m = seg["pa"], seg["pb"], seg["t_hat"], seg["n_in"], seg["length"]
                half_w_i = 0.5 * item.dims_local[0]
                half_d_i = 0.5 * item.dims_local[1]
                u_cur = float((item.center[0] - pa_m[0]) * t_m[0] + (item.center[1] - pa_m[1]) * t_m[1])
                corner_clear = 0.24
                u_lo = 0.015 + half_w_i
                u_hi = L_m - 0.015 - half_w_i
                for w_wi in window_wall_idxs:
                    w_seg = seg_by_idx_pre.get(w_wi)
                    if w_seg is None:
                        continue
                    if min(np.linalg.norm(pa_m - w_seg["pa"]), np.linalg.norm(pa_m - w_seg["pb"])) < 0.08:
                        u_lo = max(u_lo, corner_clear + half_w_i)
                    if min(np.linalg.norm(pb_m - w_seg["pa"]), np.linalg.norm(pb_m - w_seg["pb"])) < 0.08:
                        u_hi = min(u_hi, L_m - corner_clear - half_w_i)
                if u_lo <= u_hi:
                    u_clamped = max(u_lo, min(u_hi, u_cur))
                    if abs(u_clamped - u_cur) > 1e-4:
                        pos_cc = pa_m + u_clamped * t_m + (half_d_i + 0.015) * n_m
                        item.center[0] = float(pos_cc[0])
                        item.center[1] = float(pos_cc[1])
                        item.constraints_applied.append("window_corner_clear")

            # Corner tuck when an item is marked side_against_wall/corner and sits near an adjacent perpendicular wall
            if (
                _canonical_category(item.category) in ("bed", "desk", "wardrobe")
                and snap_hint in ("side_against_wall", "corner")
                and w_img_lbl in ("left_wall", "right_wall")
            ):
                probe_u = 0.18 if w_img_lbl == "left_wall" else 0.82
                o_s, r_s = _ray_world_from_uv(probe_u, 0.35, cam_v)
                side_wi, _ = _ray_first_wall_hit(o_s, r_s, wall_segs, floor_z, z_max)
                side_seg = next((s for s in wall_segs if s["wall_idx"] == side_wi), None)
                if side_seg is not None and abs(float(np.dot(side_seg["n_in"], seg["n_in"]))) < 0.25:
                    pa_s, pb_s = side_seg["pa"], side_seg["pb"]
                    pa_m, pb_m, t_m, n_m, L_m = seg["pa"], seg["pb"], seg["t_hat"], seg["n_in"], seg["length"]
                    half_w_i = 0.5 * item.dims_local[0]
                    half_d_i = 0.5 * item.dims_local[1]
                    u_cur = float((item.center[0] - pa_m[0]) * t_m[0] + (item.center[1] - pa_m[1]) * t_m[1])
                    tuck_u = None
                    if min(np.linalg.norm(pa_m - pa_s), np.linalg.norm(pa_m - pb_s)) < 0.08:
                        if u_cur - half_w_i <= 0.95:
                            tuck_u = half_w_i + 0.015
                    elif min(np.linalg.norm(pb_m - pa_s), np.linalg.norm(pb_m - pb_s)) < 0.08:
                        if (L_m - (u_cur + half_w_i)) <= 0.95:
                            tuck_u = L_m - half_w_i - 0.015
                    if tuck_u is not None and 0.5 * item.dims_local[0] + 0.01 <= tuck_u <= L_m - 0.5 * item.dims_local[0] - 0.01:
                        pos_tuck = pa_m + tuck_u * t_m + (half_d_i + 0.015) * n_m
                        item.center[0] = float(pos_tuck[0])
                        item.center[1] = float(pos_tuck[1])
                        item.constraints_applied.append(f"corner_tuck:wall_{side_seg['wall_idx']}")
        else:
            dx = float(cam_pos_v[0]) - item.center[0]
            dy = float(cam_pos_v[1]) - item.center[1]
            yaw_raw = math.degrees(math.atan2(-dx, dy))
            if stype == "floor_cover":
                item.yaw_deg = round(round(yaw_raw / 90.0) * 90.0, 2)
                item.constraints_applied.append("manhattan_rug_align")
            else:
                # Honor VLM facing_in_image relative to camera heading for freestanding furniture
                mw_v = np.asarray(cam_v["matrix_world"], dtype=np.float64)
                cam_fwd_x, cam_fwd_y = -float(mw_v[0, 2]), -float(mw_v[1, 2])
                cam_to_item_yaw = math.degrees(math.atan2(cam_fwd_x, -cam_fwd_y))
                facing_hint = (p.get("facing_in_image") or "towards_camera").lower().strip()
                # Local +Y faces world (-sin(yaw), cos(yaw)); yaw_to_cam points toward camera.
                # Positive yaw rotates CCW (to viewer's right); negative yaw rotates CW (to viewer's left).
                facing_offsets = {
                    "towards_camera": 0.0,
                    "towards_front_left": -32.0,
                    "towards_front_right": 32.0,
                    "towards_left": -90.0,
                    "towards_right": 90.0,
                    "away_from_wall": 0.0,
                }
                if facing_hint in facing_offsets and facing_hint != "towards_camera":
                    item.yaw_deg = round(((cam_to_item_yaw + facing_offsets[facing_hint] + 180.0) % 360.0) - 180.0, 2)
                    item.constraints_applied.append(f"facing:{facing_hint}")
                else:
                    item.yaw_deg = round(yaw_raw, 2)

        _clamp_inside_polygon(item, poly_xy, wall_segs, wall_gap=0.015)
        _enforce_door_clearance(item, openings, wall_segs, door_clear_m=0.85)
        _clamp_inside_polygon(item, poly_xy, wall_segs, wall_gap=0.015)

        solved_map[pid] = item
        floor_items.append(item)

    # Anchor coffee_table near seating (sofa/armchair) if glass/low tabletop depth drifted > 1.45m away
    sofas = [it for it in floor_items if _canonical_category(it.category) == "sofa"]
    armchairs = [it for it in floor_items if _canonical_category(it.category) == "armchair"]
    lounge_seats = sofas + armchairs
    if lounge_seats:
        for it in floor_items:
            if _canonical_category(it.category) != "coffee_table":
                continue
            nearest_seat = min(
                lounge_seats,
                key=lambda s: math.hypot(it.center[0] - s.center[0], it.center[1] - s.center[1]),
            )
            dist_seat = math.hypot(it.center[0] - nearest_seat.center[0], it.center[1] - nearest_seat.center[1])
            if dist_seat > 1.45:
                ref_sofa = sofas[0] if sofas else nearest_seat
                ang_s = math.radians(ref_sofa.yaw_deg)
                # Local +Y forward vector in world XY: (-sin(yaw), cos(yaw))
                fwd_s = np.array([-math.sin(ang_s), math.cos(ang_s)], dtype=np.float64)
                off_d = 0.5 * ref_sofa.dims_local[1] + 0.5 * it.dims_local[1] + 0.35
                cand_xy = np.array([ref_sofa.center[0], ref_sofa.center[1]]) + off_d * fwd_s
                near_arm = [a for a in armchairs if math.hypot(a.center[0] - ref_sofa.center[0], a.center[1] - ref_sofa.center[1]) <= 2.6]
                if near_arm:
                    a0 = near_arm[0]
                    cand_xy = 0.65 * cand_xy + 0.35 * np.array([a0.center[0], a0.center[1]])
                it.center[0] = float(cand_xy[0])
                it.center[1] = float(cand_xy[1])
                it.yaw_deg = ref_sofa.yaw_deg
                _clamp_inside_polygon(it, poly_xy, wall_segs, wall_gap=0.015)
                it.constraints_applied.append(f"seating_anchor:{ref_sofa.id}")

    _separate_floor_collisions(floor_items, poly_xy, wall_segs, cam_pos_primary, min_gap=0.025, wall_gap=0.015)

    seg_by_idx = {int(s["wall_idx"]): s for s in wall_segs}

    # 2. Wall-mounted, window-trim (curtains), and ceiling-hang items (F8)
    # Process wall_mount & ceiling_hang BEFORE window_trim so curtains clear any behind-wall headboard
    mounted_order = {"wall_mount": 0, "ceiling_hang": 1, "window_trim": 2}
    mounted_recs = [
        (pid, rec) for pid, rec in backprojected.items()
        if rec["norm_support_type"] in mounted_order
    ]
    mounted_recs.sort(key=lambda kv: mounted_order[kv[1]["norm_support_type"]])
    for pid, rec in mounted_recs:
        stype = rec["norm_support_type"]
        p = rec["prop"]
        cam_v = rec["cam_spec"]
        cam_pos_v = np.asarray(cam_v["matrix_world"], dtype=np.float64)[:3, 3]
        dims = p["estimated_dims_m"]
        w_m = max(0.15, float(dims["width"]))
        d_m = max(0.03, float(dims["depth"]))
        h_m = max(0.10, float(dims["height"]))
        p_w = rec["p_world"]
        cat = (p.get("category") or "").lower()

        if stype == "ceiling_hang":
            z0 = max(floor_z + 1.95, z_max - h_m)
            item = _make_item_base(pid, rec, stype, w_m, d_m, h_m, z0)
            _clamp_inside_polygon(item, poly_xy, wall_segs, wall_gap=0.30)
            item.constraints_applied.append("ceiling_hang")
            solved_map[pid] = item
            mounted_items.append(item)
            continue

        if stype == "window_trim":
            d_m = min(d_m, 0.08)
            # Match to closest window/balcony_door opening
            win_ops = [op for op in openings if op.get("kind") in ("window", "balcony_door")]
            matched_op = None
            matched_seg = None
            best_d = float("inf")
            for op in win_ops:
                seg_op, u0, u1 = _resolve_opening_seg(op, wall_segs)
                if seg_op is None:
                    continue
                mid_xy = seg_op["pa"] + 0.5 * (u0 + u1) * seg_op["t_hat"]
                dist = math.hypot(float(p_w[0] - mid_xy[0]), float(p_w[1] - mid_xy[1]))
                if dist < best_d:
                    best_d = dist
                    matched_op = (op, u0, u1)
                    matched_seg = seg_op

            if matched_seg is None:
                matched_seg = _choose_snap_wall(
                    p_w, rec["anchor_uv"], [], p.get("wall_side_in_image", "back_wall"),
                    cam_v, wall_segs, floor_z, z_max, w_m,
                )

            pa, t_hat, n_in, L = matched_seg["pa"], matched_seg["t_hat"], matched_seg["n_in"], matched_seg["length"]
            matched_op_w = None
            curtain_flanks: list[float] | None = None
            if matched_op is not None:
                op, op_u0, op_u1 = matched_op
                op_w = op_u1 - op_u0
                matched_op_w = op_w
                # Compute asymmetric flanking panel widths strictly outside [op_u0, op_u1] so ALL window panes remain uncovered
                # Note: in curtain local frame (+X aligned with -t_hat when yaw=180 on wall_2), -X is toward u_max and +X is toward u_min.
                # Specifically local_x = (p - center) . (-n_in.y, n_in.x) = -(p - center) . t_hat -> -X maps to u > u_mid (u_max side), +X maps to u < u_mid (u_min side).
                u0_curt = max(0.04, op_u0 - min(0.82, max(0.32, op_u0 - 0.04)))
                u1_curt = min(L - 0.04, op_u1 + min(0.82, max(0.24, (L - op_u1) - 0.04)))
                w_m = max(0.6, u1_curt - u0_curt)
                u_mid = 0.5 * (u0_curt + u1_curt)
                # Local +X aligns with +t_hat (increasing u toward u1_curt); local -X aligns with -t_hat (decreasing u toward u0_curt)
                pw_neg_x = max(0.22, min(0.85, (op_u0 - u0_curt) + 0.03))
                pw_pos_x = max(0.22, min(0.85, (u1_curt - op_u1) + 0.03))
                curtain_flanks = [round(pw_neg_x, 3), round(pw_pos_x, 3)]
                z_top = min(z_max - 0.02, max(float(op["z_max"]) + 0.34, z_max - 0.04))
                op_z0 = float(op["z_min"])
                is_balcony = op.get("kind") == "balcony_door" or op_z0 < 0.35
            else:
                u_mid = float((p_w[0] - pa[0]) * t_hat[0] + (p_w[1] - pa[1]) * t_hat[1])
                w_m = min(L - 0.08, w_m)
                u_mid = max(0.5 * w_m + 0.04, min(L - 0.5 * w_m - 0.04, u_mid))
                z_top = min(z_max - 0.04, 2.45)
                op_z0 = 0.90
                is_balcony = False

            # Enforce explicit lateral clearance against any headboard on the same wall so curtains NEVER overlap headboards
            same_wall_name = f"wall_{matched_seg['wall_idx']}"
            uc0, uc1 = u_mid - 0.5 * w_m, u_mid + 0.5 * w_m
            for m_it in mounted_items:
                if m_it.snapped_wall != same_wall_name or _canonical_category(m_it.category) != "headboard":
                    continue
                uh_mid = float((m_it.center[0] - pa[0]) * t_hat[0] + (m_it.center[1] - pa[1]) * t_hat[1])
                uh0 = uh_mid - 0.5 * m_it.dims_local[0]
                uh1 = uh_mid + 0.5 * m_it.dims_local[0]
                gap_hb = 0.05
                if uc0 < uh1 + gap_hb and uc1 > uh0 - gap_hb:
                    if u_mid >= uh_mid:
                        uc0 = max(uc0, uh1 + gap_hb)
                    else:
                        uc1 = min(uc1, uh0 - gap_hb)
            uc0 = max(0.06, uc0)
            uc1 = min(L - 0.06, uc1)
            if uc1 - uc0 >= 0.45:
                w_m = uc1 - uc0
                u_mid = 0.5 * (uc0 + uc1)

            # Check if any heavy floor item snapped to THIS SAME wall (e.g. desk under window) sits under the window span
            max_under_z = 0.0
            if not is_balcony:
                for fit in floor_items:
                    if fit.snapped_wall != same_wall_name:
                        continue
                    if _canonical_category(fit.category) in (
                        "chair",
                        "armchair",
                        "stool",
                        "ottoman",
                        "coffee_table",
                        "suitcase",
                        "plant",
                        "plant_pot",
                        "floor_lamp",
                        "vase",
                        "candle",
                    ):
                        continue
                    if fit.dims_local[2] > 1.05:
                        continue
                    fu_vals = [float((c[0] - pa[0]) * t_hat[0] + (c[1] - pa[1]) * t_hat[1]) for c in fit.obb_corners_xy()]
                    fv_vals = [float((c[0] - pa[0]) * n_in[0] + (c[1] - pa[1]) * n_in[1]) for c in fit.obb_corners_xy()]
                    if min(fv_vals) < 0.28 and min(fu_vals) < u_mid + 0.5 * w_m and max(fu_vals) > u_mid - 0.5 * w_m:
                        max_under_z = max(max_under_z, fit.center[2] + fit.dims_local[2])

            if max_under_z > 0.20:
                z0 = max(floor_z + 0.02, max_under_z + 0.03)
                parted = True
            elif is_balcony:
                z0 = floor_z + 0.02
                parted = True
            else:
                z0 = max(floor_z + 0.02, z_top - h_m)
                parted = bool(p.get("parted_sides", True))
            h_eff = max(0.35, z_top - z0)

            item = _make_item_base(pid, rec, "window_trim", w_m, d_m, h_eff, z0)
            item.parted_sides = parted
            if matched_op_w is not None:
                item.opening_width_m = round(float(matched_op_w), 3)
            if curtain_flanks is not None:
                item.curtain_flanks_m = curtain_flanks
            item.yaw_deg = round(math.degrees(math.atan2(-float(n_in[0]), float(n_in[1]))), 2)
            # Keep pleated drapes cleanly proud of interior windowsill lip (-0.028m) and any wall headboards
            curt_v_off = max(0.088, 0.5 * d_m + 0.048)
            for m_it in mounted_items:
                if m_it.snapped_wall == same_wall_name and _canonical_category(m_it.category) != "radiator":
                    curt_v_off = max(curt_v_off, m_it.dims_local[1] + 0.5 * d_m + 0.03)
            for fit in floor_items:
                if fit.category == "bed" and fit.snapped_wall == same_wall_name and any(k in fit.style_notes.lower() for k in ("slatted", "spindle", "headboard")):
                    curt_v_off = max(curt_v_off, 0.055 + 0.5 * d_m + 0.02)
            pos_xy = pa + u_mid * t_hat + curt_v_off * n_in
            item.center[0] = round(float(pos_xy[0]), 4)
            item.center[1] = round(float(pos_xy[1]), 4)
            item.center[2] = round(z0, 4)
            item.snapped_wall = same_wall_name
            _clamp_inside_polygon(item, poly_xy, wall_segs, wall_gap=0.015)
            item.constraints_applied.append(f"window_trim:{item.snapped_wall}")
            solved_map[pid] = item
            mounted_items.append(item)
            continue

        # wall_mount (wall_shelf, wall_art, tv, headboard, radiator)
        is_headboard = cat == "headboard" or (
            cat not in ("bed", "sofa")
            and ("headboard" in pid.lower() or "headboard" in p.get("style_notes", "").lower())
        )
        is_radiator = _canonical_category(cat) == "radiator"
        if is_headboard:
            d_m = min(d_m, 0.08)
        elif is_radiator:
            d_m = min(max(d_m, 0.08), 0.14)
        elif cat == "wall_art":
            d_m = min(d_m, 0.05)
        elif cat == "tv":
            d_m = min(d_m, 0.10)
        else:
            d_m = min(d_m, 0.30)

        seg = _choose_snap_wall(
            p_w, rec["anchor_uv"], [], p.get("wall_side_in_image", "none"),
            cam_v, wall_segs, floor_z, z_max, w_m,
        )
        # If headboard and there are beds snapped to a wall, align headboard with that wall & beds
        if is_headboard:
            beds_snapped = [fit for fit in floor_items if fit.category == "bed" and fit.snapped_wall]
            if beds_snapped:
                # Pick wall shared by most beds
                w_counts: dict[str, int] = {}
                for b in beds_snapped:
                    w_counts[b.snapped_wall] = w_counts.get(b.snapped_wall, 0) + 1
                top_w = max(w_counts, key=lambda k: w_counts[k])
                wi_bed = int(top_w.split("_")[1])
                if wi_bed in seg_by_idx:
                    seg = seg_by_idx[wi_bed]

        pa, t_hat, n_in, L = seg["pa"], seg["t_hat"], seg["n_in"], seg["length"]
        w_m = min(L - 0.06, w_m)
        if is_headboard:
            z0 = max(floor_z + 0.52, min(floor_z + 0.90, float(p.get("elevation_m", 0.0) or 0.60)))
        elif is_radiator:
            z0 = max(floor_z + 0.08, min(floor_z + 0.22, float(p.get("elevation_m", 0.0) or 0.12)))
            # Fit radiator cleanly beneath a window on the same wall if one exists
            win_on_wall = None
            for op in openings:
                op_seg, op_u0, op_u1 = _resolve_opening_seg(op, wall_segs)
                if op_seg is not None and op_seg["wall_idx"] == seg["wall_idx"] and op.get("kind") == "window":
                    win_on_wall = (op, op_u0, op_u1)
                    break
            if win_on_wall is not None:
                wop, wu0, wu1 = win_on_wall
                avail_h = max(0.32, float(wop["z_min"]) - z0 - 0.06)
                h_m = min(h_m, avail_h)
                w_m = min(w_m, max(0.6, (wu1 - wu0) * 0.92))
        else:
            z0 = max(floor_z + 0.85, float(p.get("elevation_m", 0.0) or 1.25))

        item = _make_item_base(pid, rec, "wall_mount", w_m, d_m, h_m, z0)
        _snap_to_wall(item, seg, p_w, [], cam_pos_v, wall_gap=0.015)

        if is_radiator:
            u_mid_w = None
            for op in openings:
                op_seg, op_u0, op_u1 = _resolve_opening_seg(op, wall_segs)
                if op_seg is not None and op_seg["wall_idx"] == seg["wall_idx"] and op.get("kind") == "window":
                    u_mid_w = 0.5 * (op_u0 + op_u1)
                    pos_xy = pa + u_mid_w * t_hat + (0.5 * d_m + 0.015) * n_in
                    item.center[0] = float(pos_xy[0])
                    item.center[1] = float(pos_xy[1])
                    break
            # Keep floor plants clear of wall-mounted radiators beneath windows instead of blocking the radiator face
            if u_mid_w is not None:
                rad_u0 = u_mid_w - 0.5 * w_m
                rad_u1 = u_mid_w + 0.5 * w_m
                for fit in floor_items:
                    if _canonical_category(fit.category) != "plant_pot" or fit.snapped_wall != item.snapped_wall:
                        continue
                    fu = float((fit.center[0] - pa[0]) * t_hat[0] + (fit.center[1] - pa[1]) * t_hat[1])
                    f_hw = 0.5 * fit.dims_local[0]
                    if fu + f_hw > rad_u0 - 0.04 and fu - f_hw < rad_u1 + 0.04:
                        raw_u = float((fit.raw_anchor_world[0] - pa[0]) * t_hat[0] + (fit.raw_anchor_world[1] - pa[1]) * t_hat[1])
                        target_u = (rad_u0 - f_hw - 0.06) if raw_u <= 0.5 * (rad_u0 + rad_u1) else (rad_u1 + f_hw + 0.06)
                        target_u = max(f_hw + 0.04, min(L - f_hw - 0.04, target_u))
                        new_xy = pa + target_u * t_hat + (0.5 * fit.dims_local[1] + 0.04) * n_in
                        fit.center[0] = round(float(new_xy[0]), 4)
                        fit.center[1] = round(float(new_xy[1]), 4)
                        _clamp_inside_polygon(fit, poly_xy, wall_segs, wall_gap=0.015)
                        fit.constraints_applied.append("radiator_clear")
        elif is_headboard:
            beds_on_wall = [fit for fit in floor_items if fit.category == "bed" and fit.snapped_wall == item.snapped_wall]
            if beds_on_wall:
                u_beds = [float((b.center[0] - pa[0]) * t_hat[0] + (b.center[1] - pa[1]) * t_hat[1]) for b in beds_on_wall]
                u_mid_b = 0.5 * (min(u_beds) + max(u_beds))
                u_min_c = min(L * 0.5, 0.5 * w_m + 0.02)
                u_max_c = max(L * 0.5, L - 0.5 * w_m - 0.02)
                u_mid_b = max(u_min_c, min(u_max_c, u_mid_b))
                pos_xy = pa + u_mid_b * t_hat + (0.5 * d_m + 0.015) * n_in
                item.center[0] = float(pos_xy[0])
                item.center[1] = float(pos_xy[1])
        else:
            # Raise wall_art/shelf/tv cleanly above any overlapping headboard on the same wall
            u_it = float((item.center[0] - pa[0]) * t_hat[0] + (item.center[1] - pa[1]) * t_hat[1])
            for m_it in mounted_items:
                if m_it.snapped_wall != item.snapped_wall or _canonical_category(m_it.category) != "headboard":
                    continue
                u_hb = float((m_it.center[0] - pa[0]) * t_hat[0] + (m_it.center[1] - pa[1]) * t_hat[1])
                if abs(u_it - u_hb) < 0.5 * (w_m + m_it.dims_local[0]):
                    z0 = max(z0, m_it.center[2] + m_it.dims_local[2] + 0.16)

        z0 = min(z0, max(floor_z + 0.50, z_max - h_m - 0.06))
        _clamp_inside_polygon(item, poly_xy, wall_segs, wall_gap=0.015)
        item.center = [round(item.center[0], 4), round(item.center[1], 4), round(z0, 4)]
        item.constraints_applied.append(f"wall_mount:{item.snapped_wall}")
        solved_map[pid] = item
        mounted_items.append(item)

    # 3. Surface & bed_top children (F7: never duplicate fallback_floor items!)
    children_by_parent_solved: dict[str, list[SolvedItem]] = {}
    for pid, rec in backprojected.items():
        stype = rec["norm_support_type"]
        if stype not in ("surface", "bed_top"):
            continue
        p = rec["prop"]
        par_id = p.get("support_target_id")
        parent = solved_map.get(par_id) if par_id else None
        dims = p["estimated_dims_m"]
        w_m = max(0.08, float(dims["width"]))
        d_m = max(0.08, float(dims["depth"]))
        h_m = max(0.02, float(dims["height"]))
        p_w = rec["p_world"]

        if parent is not None:
            pw, pd, ph = parent.dims_local
            if stype == "surface":
                ccat_child = _canonical_category(p.get("category", ""))
                if ccat_child == "plant_pot":
                    w_m = min(w_m, 0.36)
                    d_m = min(d_m, 0.36)
                elif ccat_child == "candle":
                    w_m = min(w_m, 0.11)
                    d_m = min(d_m, 0.11)
                w_m = min(w_m, pw * 0.85)
                d_m = min(d_m, pd * 0.85)
            else:
                w_m = min(w_m, pw * 0.95)
                d_m = min(d_m, pd * 0.92)

            z_support = parent.center[2] + ph
            yaw_deg = parent.yaw_deg

            ang = math.radians(parent.yaw_deg)
            ca, sa = math.cos(ang), math.sin(ang)
            rx = float(p_w[0]) - parent.center[0]
            ry = float(p_w[1]) - parent.center[1]
            lx = rx * ca + ry * sa
            ly = -rx * sa + ry * ca

            # In Lite mode (no dense depth map), map surface children proportionally along parent's visible u-span
            par_rec = backprojected.get(par_id)
            if depths_arr is None and par_rec is not None and par_rec["view_index"] == rec["view_index"] and pw > 0.6:
                pu0, _, pu1, _ = par_rec["bbox_uv"]
                if pu1 - pu0 > 0.08:
                    au_c = float(rec["anchor_uv"][0])
                    frac_u = max(0.04, min(0.96, (au_c - pu0) / (pu1 - pu0)))
                    # Determine whether parent's +X local axis moves left or right in the camera image
                    cam_v_c = rec["cam_spec"]
                    mw_c = np.asarray(cam_v_c["matrix_world"], dtype=np.float64)
                    inv_mw = np.linalg.inv(mw_c)
                    p_neg = np.array([parent.center[0] - 0.5 * pw * ca, parent.center[1] - 0.5 * pw * sa, z_support, 1.0])
                    p_pos = np.array([parent.center[0] + 0.5 * pw * ca, parent.center[1] + 0.5 * pw * sa, z_support, 1.0])
                    c_neg = inv_mw @ p_neg
                    c_pos = inv_mw @ p_pos
                    u_neg = c_neg[0] / max(0.1, -c_neg[2])
                    u_pos = c_pos[0] / max(0.1, -c_pos[2])
                    lx = ((frac_u - 0.5) if u_pos > u_neg else (0.5 - frac_u)) * pw
                    ly = 0.0

            if p.get("category") == "pillow_set":
                if _canonical_category(parent.category) == "sofa":
                    # Place throw cushions on the sofa seat cushion leaning against the backrest, never on top of the backrest
                    seat_top = min(0.44, ph * 0.54)
                    z_support = parent.center[2] + seat_top
                    arm_w = min(0.15, pw * 0.11)
                    back_t = min(0.20, pd * 0.24)
                    w_m = min(w_m, max(0.32, (pw - 2.0 * arm_w) * 0.45))
                    d_m = min(d_m, 0.18)
                    h_m = min(h_m, max(0.32, ph - seat_top + 0.06))
                    max_lx = max(0.0, 0.5 * pw - arm_w - 0.5 * w_m - 0.03)
                    lx = max(-max_lx, min(max_lx, lx))
                    ly = -0.5 * pd + back_t + 0.5 * d_m + 0.04
                else:
                    lx = 0.0
                    ly = -0.5 * pd + 0.5 * d_m + 0.04
                    h_m = min(h_m, 0.24)
            elif p.get("category") == "bed_runner":
                lx = 0.0
                ly = max(0.0, min(0.5 * pd - 0.5 * d_m - 0.12, ly))
            else:
                max_lx = max(0.0, 0.5 * pw - 0.5 * w_m - 0.02)
                max_ly = max(0.0, 0.5 * pd - 0.5 * d_m - 0.02)
                lx = max(-max_lx, min(max_lx, lx))
                ly = max(-max_ly, min(max_ly, ly))

            wx = parent.center[0] + lx * ca - ly * sa
            wy = parent.center[1] + lx * sa + ly * ca
            c_item = _make_item_base(pid, rec, stype, w_m, d_m, h_m, round(z_support, 4))
            c_item.center = [round(wx, 4), round(wy, 4), round(z_support, 4)]
            c_item.yaw_deg = yaw_deg
            c_item.constraints_applied.append(f"surface_mount:{par_id}")
            _clamp_inside_polygon(c_item, poly_xy, wall_segs, wall_gap=0.015)

            solved_map[pid] = c_item
            child_items.append(c_item)
            children_by_parent_solved.setdefault(par_id, []).append(c_item)
        else:
            # Fallback to floor ONLY (never add to child_items as well!)
            c_item = _make_item_base(pid, rec, "floor", w_m, d_m, h_m, floor_z)
            c_item.support_target_id = None
            c_item.constraints_applied.append("fallback_floor")
            _clamp_inside_polygon(c_item, poly_xy, wall_segs, wall_gap=0.015)
            solved_map[pid] = c_item
            floor_items.append(c_item)

    # Separate sibling surface props (and non-pillow/non-runner bed_top props like books) sharing the same parent
    for par_id, kids in children_by_parent_solved.items():
        if len(kids) < 2:
            continue
        surf_kids = [
            k for k in kids
            if k.support_type == "surface" or (k.support_type == "bed_top" and k.category not in ("pillow_set", "bed_runner"))
        ]
        # Push bed_top books clear of pillow_set / bed_runner on same bed
        bed_textiles = [k for k in kids if k.support_type == "bed_top" and k.category in ("pillow_set", "bed_runner")]
        for k in surf_kids:
            if k.support_type != "bed_top":
                continue
            for bt in bed_textiles:
                ax0, ax1, ay0, ay1 = bt.aabb_xy()
                bx0, bx1, by0, by1 = k.aabb_xy()
                ox = min(ax1, bx1) - max(ax0, bx0) + 0.03
                oy = min(ay1, by1) - max(ay0, by0) + 0.03
                if ox > 0 and oy > 0:
                    if ox < oy:
                        k.center[0] += math.copysign(ox, k.center[0] - bt.center[0] if k.center[0] != bt.center[0] else 1.0)
                    else:
                        k.center[1] += math.copysign(oy, k.center[1] - bt.center[1] if k.center[1] != bt.center[1] else 1.0)
                    _clamp_inside_polygon(k, poly_xy, wall_segs, wall_gap=0.015)

        if len(surf_kids) < 2:
            continue
        par_obj = solved_map.get(par_id)
        for _ in range(8):
            for i in range(len(surf_kids)):
                for j in range(i + 1, len(surf_kids)):
                    a, b = surf_kids[i], surf_kids[j]
                    ax0, ax1, ay0, ay1 = a.aabb_xy()
                    bx0, bx1, by0, by1 = b.aabb_xy()
                    ox = min(ax1, bx1) - max(ax0, bx0) + 0.03
                    oy = min(ay1, by1) - max(ay0, by0) + 0.03
                    if ox > 0 and oy > 0:
                        if par_obj is not None:
                            # Separate preferentially along the parent's width axis and keep clamped on tabletop
                            ang_p = math.radians(par_obj.yaw_deg)
                            ca_p, sa_p = math.cos(ang_p), math.sin(ang_p)
                            alx = (a.center[0] - par_obj.center[0]) * ca_p + (a.center[1] - par_obj.center[1]) * sa_p
                            blx = (b.center[0] - par_obj.center[0]) * ca_p + (b.center[1] - par_obj.center[1]) * sa_p
                            bly = -(b.center[0] - par_obj.center[0]) * sa_p + (b.center[1] - par_obj.center[1]) * ca_p
                            step_l = max(ox, oy) if abs(alx - blx) < 0.02 else min(ox, oy)
                            blx += math.copysign(step_l, blx - alx if abs(blx - alx) > 1e-4 else 1.0)
                            pw_p, pd_p, _ = par_obj.dims_local
                            max_lx_p = max(0.0, 0.5 * pw_p - 0.5 * b.dims_local[0] - 0.02)
                            max_ly_p = max(0.0, 0.5 * pd_p - 0.5 * b.dims_local[1] - 0.02)
                            blx = max(-max_lx_p, min(max_lx_p, blx))
                            bly = max(-max_ly_p, min(max_ly_p, bly))
                            b.center[0] = par_obj.center[0] + blx * ca_p - bly * sa_p
                            b.center[1] = par_obj.center[1] + blx * sa_p + bly * ca_p
                        else:
                            if ox < oy:
                                b.center[0] += math.copysign(ox, b.center[0] - a.center[0] if b.center[0] != a.center[0] else 1.0)
                            else:
                                b.center[1] += math.copysign(oy, b.center[1] - a.center[1] if b.center[1] != a.center[1] else 1.0)
                        _clamp_inside_polygon(b, poly_xy, wall_segs, wall_gap=0.015)

    for it in floor_items + mounted_items + child_items:
        it.center = [round(it.center[0], 4), round(it.center[1], 4), round(it.center[2], 4)]

    walk = compute_walkability_metrics(floor_items, poly_xy, wall_segs, bounds, cam_pos_primary)

    layout_out = dict(layout_spec)
    layout_out["openings"] = openings
    layout_out.setdefault("polygon_xy_m", poly_xy)
    layout_out.setdefault("bounds", bounds)

    # Deduplicate by id as final invariant guard
    seen_ids: set[str] = set()
    all_items: list[SolvedItem] = []
    for it in floor_items + mounted_items + child_items:
        if it.id not in seen_ids:
            seen_ids.add(it.id)
            all_items.append(it)

    return {
        "schema_version": "scene_spec.v1",
        "room_type": vlm_data.get("room_type", "interior"),
        "room_layout": layout_out,
        "camera": cam_spec_primary,
        "surfaces": surfaces,
        "walkability_precheck": {
            "walkable_area_m2": walk["walkable_area_m2"],
            "longest_unobstructed_path_m": walk["longest_unobstructed_path_m"],
            "ok": walk["ok"],
        },
        "furniture": [
            {
                "id": it.id,
                "category": it.category,
                "asset_tier": it.asset_tier,
                "support_type": it.support_type,
                "support_target_id": it.support_target_id,
                "dims_local_m": it.dims_local,
                "position_world_m": it.center,
                "yaw_deg": it.yaw_deg,
                "snapped_wall": it.snapped_wall,
                "primary_color_hex": it.primary_color_hex,
                "secondary_color_hex": it.secondary_color_hex,
                "frame_color_hex": it.frame_color_hex,
                "accent_color_hex": it.accent_color_hex,
                "pattern": it.pattern,
                "parted_sides": it.parted_sides,
                "pillow_count": it.pillow_count,
                "elevation_m": it.elevation_m,
                **({"opening_width_m": it.opening_width_m} if it.opening_width_m is not None else {}),
                **({"curtain_flanks_m": it.curtain_flanks_m} if it.curtain_flanks_m is not None else {}),
                "view_index": it.view_index,
                "style_notes": it.style_notes,
                "raw_anchor_world_m": it.raw_anchor_world,
                "raw_depth_m": it.raw_depth_m,
                "bbox_uv": it.bbox_uv,
                "constraints_applied": it.constraints_applied,
            }
            for it in all_items
        ],
        "_walk_debug": walk,
    }


def draw_debug_topdown(spec: dict[str, Any], walk_debug: dict[str, Any], out_png: Path) -> None:
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    import matplotlib.patches as patches

    poly_xy, wall_segs = _poly_wall_segments(spec["room_layout"])
    bounds = spec["room_layout"]["bounds"]
    openings = spec["room_layout"].get("openings", [])
    cam_pos = spec["camera"]["matrix_world"]
    cam_xy = (cam_pos[0][3], cam_pos[1][3])

    fig, ax = plt.subplots(figsize=(8.5, 10.5), dpi=160)
    ax.set_aspect("equal")

    standable = walk_debug.get("standable_grid")
    if standable is not None:
        ox, oy = walk_debug["origin"]
        step = walk_debug["grid_step"]
        ax.imshow(
            standable.T.astype(float),
            origin="lower",
            extent=[ox, ox + standable.shape[0] * step, oy, oy + standable.shape[1] * step],
            cmap="Greens",
            alpha=0.25,
            vmin=0.0,
            vmax=1.2,
        )

    pxs = [p[0] for p in poly_xy] + [poly_xy[0][0]]
    pys = [p[1] for p in poly_xy] + [poly_xy[0][1]]
    ax.plot(pxs, pys, color="#111111", linewidth=2.2, label="Room Polygon")

    for op in openings:
        if "door" not in op.get("kind", "") and float(op.get("z_min", 1.0)) > 0.35:
            continue
        seg, u0, u1 = _resolve_opening_seg(op, wall_segs)
        if seg is None:
            continue
        pa, t_hat, n_in = seg["pa"], seg["t_hat"], seg["n_in"]
        c0 = pa + u0 * t_hat
        c1 = pa + u1 * t_hat
        c2 = c1 + 0.85 * n_in
        c3 = c0 + 0.85 * n_in
        ax.add_patch(patches.Polygon([c0, c1, c2, c3], closed=True, linewidth=1.4, edgecolor="#0088cc", facecolor="#00aaff", alpha=0.2, linestyle="--"))

    for it in spec["furniture"]:
        cx, cy, _ = it["position_world_m"]
        w, d, _ = it["dims_local_m"]
        ang = math.radians(it["yaw_deg"])
        ca, sa = math.cos(ang), math.sin(ang)
        hw, hd = 0.5 * w, 0.5 * d
        poly_it = [(cx + lx * ca - ly * sa, cy + lx * sa + ly * ca) for lx, ly in ((-hw, -hd), (hw, -hd), (hw, hd), (-hw, hd))]
        color = (
            "#d95f02" if it["support_type"] in ("surface", "bed_top") else (
                "#e7298a" if it["support_type"] in ("wall_mount", "window_trim", "ceiling_hang") else (
                    "#7570b3" if it["support_type"] == "floor_cover" else "#1b9e77"
                )
            )
        )
        ls = "--" if it["support_type"] == "floor_cover" else "-"
        ax.add_patch(patches.Polygon(poly_it, closed=True, linewidth=1.8, edgecolor=color, facecolor=color, alpha=0.22, linestyle=ls))
        fx_v = -sa * 0.35
        fy_v = ca * 0.35
        ax.arrow(cx, cy, fx_v, fy_v, head_width=0.08, head_length=0.08, fc=color, ec=color)
        rx, ry, _ = it["raw_anchor_world_m"]
        ax.plot([rx, cx], [ry, cy], color="red", linestyle=":", linewidth=1.0, alpha=0.7)
        ax.plot(rx, ry, "rx", markersize=5)
        ax.text(cx, cy, f"{it['id']}\n({w:.2f}x{d:.2f})", fontsize=6.5, ha="center", va="center", color="#111111", weight="bold")

    ax.plot(cam_xy[0], cam_xy[1], "bo", markersize=8, label="Camera_Main")
    mw = spec["camera"]["matrix_world"]
    ax.arrow(cam_xy[0], cam_xy[1], -mw[0][2] * 0.8, -mw[1][2] * 0.8, head_width=0.12, fc="blue", ec="blue")

    wp = spec["walkability_precheck"]
    ax.set_title(
        f"Polygon-Aware Solver Top-Down Debug\n"
        f"Verts={len(poly_xy)} | Walkable={wp['walkable_area_m2']:.2f} m^2 | Longest Path={wp['longest_unobstructed_path_m']:.2f} m",
        fontsize=10,
    )
    ax.set_xlim(bounds["x_min"] - 0.5, bounds["x_max"] + 0.5)
    ax.set_ylim(bounds["y_min"] - 0.5, bounds["y_max"] + 0.5)
    ax.set_xlabel("World X (m)")
    ax.set_ylabel("World Y (m)")
    ax.grid(True, alpha=0.25)
    plt.tight_layout()
    out_png.parent.mkdir(parents=True, exist_ok=True)
    plt.savefig(out_png)
    plt.close(fig)


def _load_cameras_list(cam_path: Path, cam_key: str = "") -> list[dict[str, Any]]:
    raw = json.loads(cam_path.read_text(encoding="utf-8"))
    if "matrix_world" in raw:
        return [raw]
    items = list(raw.items())
    items.sort(key=lambda kv: (int(kv[1].get("view_index", 9999)), kv[0]))
    cams = [kv[1] for kv in items]
    if cam_key and cam_key in raw:
        primary = raw[cam_key]
        cams = [primary] + [c for c in cams if c is not primary]
    return cams


def main() -> None:
    ap = argparse.ArgumentParser(description="Polygon-aware Step 2.5 furniture layout solver -> scene_spec.json.")
    ap.add_argument("--layout", required=True)
    ap.add_argument("--camera", required=True, help="Single camera JSON or multi-view cameras.json")
    ap.add_argument("--cam-key", default="", help="Optional primary key inside multi-view cameras.json")
    ap.add_argument("--depth", default="", help="Optional single-view depth_metric.npy / primary_depth.npy")
    ap.add_argument("--depths", default="", help="Optional multi-view (N,H,W) depths.npy")
    ap.add_argument("--vlm", required=True)
    ap.add_argument("--out-spec", required=True)
    ap.add_argument("--out-debug-img", default="")
    ap.add_argument("--all-cameras", default="", help="Optional multi-view cameras.json to attach to scene_spec")
    args = ap.parse_args()

    layout_spec = json.loads(Path(args.layout).read_text(encoding="utf-8"))
    cam_src = Path(args.all_cameras) if args.all_cameras and Path(args.all_cameras).exists() else Path(args.camera)
    cameras_list = _load_cameras_list(cam_src, cam_key=args.cam_key)

    depths_arr = None
    if args.depths and Path(args.depths).exists():
        depths_arr = np.load(args.depths)
    elif args.depth and Path(args.depth).exists():
        depths_arr = np.load(args.depth)

    vlm_data = json.loads(Path(args.vlm).read_text(encoding="utf-8"))

    res = solve_scene_layout(layout_spec, cameras_list, depths_arr, vlm_data)
    if args.all_cameras and Path(args.all_cameras).exists():
        res["all_cameras"] = json.loads(Path(args.all_cameras).read_text(encoding="utf-8"))
    walk_debug = res.pop("_walk_debug")

    out_spec = Path(args.out_spec)
    out_spec.parent.mkdir(parents=True, exist_ok=True)
    out_spec.write_text(json.dumps(res, indent=2), encoding="utf-8")
    if args.out_debug_img:
        draw_debug_topdown(res, walk_debug, Path(args.out_debug_img))

    print(json.dumps({
        "walkability_precheck": res["walkability_precheck"],
        "surfaces": res["surfaces"],
        "furniture_count": len(res["furniture"]),
        "furniture_summary": [
            {
                "id": f["id"],
                "pos": f["position_world_m"],
                "dims": f["dims_local_m"],
                "yaw": f["yaw_deg"],
                "snap": f["snapped_wall"],
                "constraints": f["constraints_applied"],
            }
            for f in res["furniture"]
        ],
    }, indent=2))


if __name__ == "__main__":
    main()
