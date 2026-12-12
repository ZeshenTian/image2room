#!/usr/bin/env python3
"""
Step 2 (Single-View Frontend): Unified K_auth + GeoCalib(weights="distorted") Gravity
+ DA3METRIC-LARGE Depth + Open3D RANSAC Shell + 3-Tier Scale Priority.
Outputs layout_spec.json (with BOTH bounds and CCW polygon_xy_m), camera_auth.json,
anchors.json, depth_metric.npy, and points.ply.
"""

from __future__ import annotations

import argparse
import json
import math
import os
import time
from pathlib import Path

os.environ.setdefault("KMP_DUPLICATE_LIB_OK", "TRUE")
os.environ.setdefault("HF_HUB_DISABLE_XET", "1")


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


def build_gravity_rotation(g_cam):
    import numpy as np

    up_cam = np.asarray(g_cam, dtype=np.float64)
    up_cam = up_cam / max(1e-8, np.linalg.norm(up_cam))
    if up_cam[1] > 0.5:
        up_cam = -up_cam
    cam_fwd = np.array([0.0, 0.0, 1.0], dtype=np.float64)
    fwd = cam_fwd - np.dot(cam_fwd, up_cam) * up_cam
    if np.linalg.norm(fwd) < 1e-6:
        fwd = np.array([0.0, 1.0, 0.0], dtype=np.float64)
    fwd /= np.linalg.norm(fwd)
    right = np.cross(fwd, up_cam)
    right /= np.linalg.norm(right)
    if right[0] < 0:
        right = -right
    fwd = np.cross(up_cam, right)
    fwd /= np.linalg.norm(fwd)
    return np.stack([right, fwd, up_cam], axis=0)


def fit_planes_ransac(points_world, voxel_size: float = 0.03) -> tuple[list[dict], float]:
    import numpy as np
    import open3d as o3d

    t0 = time.perf_counter()
    pcd = o3d.geometry.PointCloud()
    pcd.points = o3d.utility.Vector3dVector(points_world)
    pcd_down = pcd.voxel_down_sample(voxel_size=voxel_size)
    n_total = len(pcd_down.points)

    planes: list[dict] = []
    rem = pcd_down
    for idx in range(12):
        n_rem = len(rem.points)
        if n_rem < max(350, int(0.04 * n_total)):
            break
        model, inliers = rem.segment_plane(distance_threshold=0.045, ransac_n=3, num_iterations=1500)
        if len(inliers) < max(180, int(0.025 * n_total)):
            break
        a, b, c, d = [float(x) for x in model]
        n = np.array([a, b, c], dtype=np.float64)
        norm = np.linalg.norm(n)
        n /= norm
        d /= norm
        if d < 0:
            n = -n
            d = -d

        pts_in = np.asarray(rem.select_by_index(inliers).points)
        centroid = pts_in.mean(axis=0)
        kind = "other"
        if abs(n[2]) > 0.85:
            kind = "floor" if centroid[2] < -0.15 else ("ceiling" if centroid[2] > 0.15 else "horizontal")
        elif abs(n[2]) < 0.28:
            kind = "wall"

        planes.append({
            "id": idx,
            "kind": kind,
            "normal": n.tolist(),
            "d": float(d),
            "inliers": int(len(inliers)),
            "centroid": centroid.tolist(),
            "pts": pts_in,
        })
        rem = rem.select_by_index(inliers, invert=True)

    return planes, time.perf_counter() - t0


def estimate_manhattan_yaw(planes: list[dict]) -> float:
    import numpy as np

    wall_planes = [p for p in planes if p["kind"] == "wall"]
    if not wall_planes:
        return 0.0
    s_cos = 0.0
    s_sin = 0.0
    for p in wall_planes:
        nx, ny, _ = p["normal"]
        ang = math.atan2(ny, nx)
        w = float(p["inliers"])
        s_cos += w * math.cos(4.0 * ang)
        s_sin += w * math.sin(4.0 * ang)
    yaw = 0.25 * math.atan2(s_sin, s_cos)
    while yaw > math.pi / 4.0:
        yaw -= math.pi / 2.0
    while yaw < -math.pi / 4.0:
        yaw += math.pi / 2.0
    return float(yaw)


def detect_wall_openings_unified(
    wall_side: str,
    wall_coord: float,
    u_min: float,
    u_max: float,
    z_floor: float,
    z_ceil: float,
    depth_map,
    K_d,
    R_man_from_cam,
    rgb_img,
) -> list[dict]:
    """Detect doors/windows via depth void (>0.16m) or bright textured daylight exterior."""
    import cv2
    import numpy as np

    dh, dw = depth_map.shape
    fx, fy, cx, cy = K_d[0, 0], K_d[1, 1], K_d[0, 2], K_d[1, 2]
    uu, vv = np.meshgrid(np.arange(dw, dtype=np.float64), np.arange(dh, dtype=np.float64))
    ray_cam = np.stack([(uu - cx) / fx, (vv - cy) / fy, np.ones_like(uu)], axis=-1)
    ray_w = ray_cam @ R_man_from_cam.T

    if wall_side in ("north", "south"):
        denom = ray_w[..., 1]
        valid_dir = (denom > 0.05) if wall_side == "north" else (denom < -0.05)
        t_hit = np.where(valid_dir, wall_coord / np.where(np.abs(denom) > 1e-5, denom, 1.0), -1.0)
        u_hit = ray_w[..., 0] * t_hit
        z_hit = ray_w[..., 2] * t_hit
    else:
        denom = ray_w[..., 0]
        valid_dir = (denom > 0.05) if wall_side == "east" else (denom < -0.05)
        t_hit = np.where(valid_dir, wall_coord / np.where(np.abs(denom) > 1e-5, denom, 1.0), -1.0)
        u_hit = ray_w[..., 1] * t_hit
        z_hit = ray_w[..., 2] * t_hit

    in_wall = (
        valid_dir
        & (t_hit > 0.3)
        & (u_hit >= u_min + 0.02)
        & (u_hit <= u_max - 0.02)
        & (z_hit >= z_floor + 0.02)
        & (z_hit <= z_ceil - 0.05)
    )
    if in_wall.sum() < 200:
        return []

    ray_norm = np.linalg.norm(ray_cam, axis=-1)
    dist_actual = depth_map * ray_norm
    dist_wall = t_hit * ray_norm

    rgb_d = cv2.resize(rgb_img, (dw, dh), interpolation=cv2.INTER_AREA)
    gray_d = cv2.cvtColor(rgb_d, cv2.COLOR_RGB2GRAY)
    luma = 0.299 * rgb_d[..., 0] + 0.587 * rgb_d[..., 1] + 0.114 * rgb_d[..., 2]
    edges_d = cv2.Canny(cv2.GaussianBlur(gray_d, (3, 3), 0.8), 40, 120) > 0

    opening_mask = in_wall & (
        ((dist_actual - dist_wall) > 0.16)
        | (((dist_actual - dist_wall) > -0.04) & (luma > 195))
    )

    mask_u8 = (opening_mask.astype(np.uint8)) * 255
    kernel = np.ones((5, 5), np.uint8)
    mask_u8 = cv2.morphologyEx(mask_u8, cv2.MORPH_CLOSE, kernel)
    mask_u8 = cv2.morphologyEx(mask_u8, cv2.MORPH_OPEN, kernel)

    num_labels, labels, stats, _ = cv2.connectedComponentsWithStats(mask_u8, connectivity=8)
    if num_labels <= 1:
        return []

    best_lbl = None
    best_area = 0
    for lbl in range(1, num_labels):
        area_px = int(stats[lbl, cv2.CC_STAT_AREA])
        if area_px < 0.015 * (dw * dh):
            continue
        comp_l = labels == lbl
        edge_density = float(edges_d[comp_l].mean())
        mean_diff = float((dist_actual - dist_wall)[comp_l].mean())
        if edge_density < 0.045 and mean_diff < 0.18:
            continue
        if area_px > best_area:
            best_area = area_px
            best_lbl = lbl

    if best_lbl is None:
        return []

    comp = labels == best_lbl
    u_vals = u_hit[comp]
    z_vals = z_hit[comp]
    ou0 = float(np.percentile(u_vals, 2))
    ou1 = float(np.percentile(u_vals, 98))
    oz0 = float(np.percentile(z_vals, 2))
    oz1 = float(np.percentile(z_vals, 98))

    if (ou1 - ou0) < 0.45 or (oz1 - oz0) < 0.65:
        return []

    kind = "door" if (oz0 - z_floor) < 0.30 else "window"
    return [{"wall": wall_side, "kind": kind, "u_min": ou0, "u_max": ou1, "z_min": oz0, "z_max": oz1}]


def build_room_from_planes(
    planes: list[dict],
    P_man,
    R_man_from_cam,
    depth_map,
    K_d,
    rgb_img,
    orig_w: int,
    orig_h: int,
    fx_orig: float,
    fy_orig: float,
    cx_orig: float,
    cy_orig: float,
    anchor_ceil_h: float = 2.70,
    anchor_door_h: float = 2.05,
) -> tuple[dict, dict, list[dict]]:
    import numpy as np

    floor_planes = [p for p in planes if p["kind"] == "floor"]
    ceil_planes = [p for p in planes if p["kind"] == "ceiling"]

    major_floors = [p for p in floor_planes if p["inliers"] >= 400]
    if major_floors:
        fp = min(major_floors, key=lambda p: float(np.median(p["pts"][:, 2])))
        z_floor_raw = float(np.median(fp["pts"][:, 2]))
    elif floor_planes:
        fp = min(floor_planes, key=lambda p: float(np.median(p["pts"][:, 2])))
        z_floor_raw = float(np.median(fp["pts"][:, 2]))
    else:
        z_floor_raw = float(np.percentile(P_man[:, 2], 2.0))

    if ceil_planes:
        cp = max(ceil_planes, key=lambda p: p["inliers"])
        z_ceil_raw = float(np.median(cp["pts"][:, 2]))
    else:
        z_ceil_raw = float(np.percentile(P_man[:, 2], 99.0))
        if z_ceil_raw - z_floor_raw < 2.1:
            z_ceil_raw = z_floor_raw + anchor_ceil_h

    raw_height = max(1.8, z_ceil_raw - z_floor_raw)

    x_min_cands, x_max_cands, y_min_cands, y_max_cands = [], [], [], []
    for p in planes:
        if p["kind"] != "wall":
            continue
        nx, ny, _ = p["normal"]
        pts = p["pts"]
        if nx > 0.70:
            x_min_cands.append((p["inliers"], float(np.median(pts[:, 0]))))
        elif nx < -0.70:
            x_max_cands.append((p["inliers"], float(np.median(pts[:, 0]))))
        elif ny < -0.70:
            y_max_cands.append((p["inliers"], float(np.median(pts[:, 1]))))
        elif ny > 0.70:
            y_min_cands.append((p["inliers"], float(np.median(pts[:, 1]))))

    x_min_raw = (
        min(max(x_min_cands, key=lambda t: t[0])[1], -0.35)
        if x_min_cands
        else min(float(np.percentile(P_man[:, 0], 1.5)) - 0.15, -0.35)
    )
    x_max_raw = (
        max(max(x_max_cands, key=lambda t: t[0])[1], 0.35)
        if x_max_cands
        else max(float(np.percentile(P_man[:, 0], 98.5)) + 0.15, 0.35)
    )
    y_max_raw = max(y_max_cands, key=lambda t: t[0])[1] if y_max_cands else float(np.percentile(P_man[:, 1], 98.5))
    y_max_raw = max(y_max_raw, 1.2)
    if y_min_cands:
        y_min_raw = min(max(y_min_cands, key=lambda t: t[0])[1], -0.50)
    else:
        # Keep unseen rear wall at compact ~0.55m clearance behind camera without inflating square dead space
        y_min_raw = min(-0.55, float(np.percentile(P_man[:, 1], 1.5)) - 0.25)
        if (y_max_raw - y_min_raw) < 2.65:
            y_min_raw = y_max_raw - 2.65

    openings_raw = []
    for side, coord, u0, u1 in [
        ("north", y_max_raw, x_min_raw, x_max_raw),
        ("west", x_min_raw, y_min_raw, y_max_raw),
        ("east", x_max_raw, y_min_raw, y_max_raw),
    ]:
        ops = detect_wall_openings_unified(
            side, coord, u0, u1, z_floor_raw, z_ceil_raw, depth_map, K_d, R_man_from_cam, rgb_img
        )
        openings_raw.extend(ops)

    # 3-Tier Scale Priority:
    # Tier 1: Interior door height 2.05m if implied ceiling in [2.35, 3.20]m
    # Tier 2: DA3METRIC-LARGE direct metric scale (1.0) if ceiling in [2.25, 3.40]m
    # Tier 3: Fallback 2.70m ceiling height
    door_ops = [op for op in openings_raw if op["kind"] == "door"]
    scale_factor = anchor_ceil_h / raw_height
    scale_source = f"Tier3_fallback_{anchor_ceil_h:.2f}m"
    if door_ops:
        door_h_raw = max(1.0, door_ops[0]["z_max"] - z_floor_raw)
        cand_scale = anchor_door_h / door_h_raw
        if 2.35 <= raw_height * cand_scale <= 3.20:
            scale_factor = cand_scale
            scale_source = f"Tier1_door_{anchor_door_h:.2f}m"
    if scale_source.startswith("Tier3") and 2.25 <= raw_height <= 3.40:
        scale_factor = 1.0
        scale_source = "Tier2_DA3METRIC_LARGE"

    def sx(x: float) -> float:
        return round(x * scale_factor, 4)

    def sz(z: float) -> float:
        return round((z - z_floor_raw) * scale_factor, 4)

    bounds = {
        "x_min": sx(x_min_raw),
        "x_max": sx(x_max_raw),
        "y_min": sx(y_min_raw),
        "y_max": sx(y_max_raw),
        "z_min": 0.0,
        "z_max": sz(z_ceil_raw),
    }

    # Canonical CCW rectangle polygon_xy_m:
    # wall_idx 0 = south (x_min->x_max at y_min)
    # wall_idx 1 = east  (y_min->y_max at x_max)
    # wall_idx 2 = north (x_max->x_min at y_max)
    # wall_idx 3 = west  (y_max->y_min at x_min)
    polygon_xy_m = [
        [bounds["x_min"], bounds["y_min"]],
        [bounds["x_max"], bounds["y_min"]],
        [bounds["x_max"], bounds["y_max"]],
        [bounds["x_min"], bounds["y_max"]],
    ]

    openings_anchored = []
    for op in openings_raw:
        z_op_min = 0.0 if op["kind"] == "door" else sz(op["z_min"])
        side = op["wall"]
        world_u0 = sx(op["u_min"])
        world_u1 = sx(op["u_max"])
        if side == "south":
            wi = 0
            seg_u0 = world_u0 - bounds["x_min"]
            seg_u1 = world_u1 - bounds["x_min"]
        elif side == "east":
            wi = 1
            seg_u0 = world_u0 - bounds["y_min"]
            seg_u1 = world_u1 - bounds["y_min"]
        elif side == "north":
            wi = 2
            seg_u0 = bounds["x_max"] - world_u1
            seg_u1 = bounds["x_max"] - world_u0
        else:
            wi = 3
            seg_u0 = bounds["y_max"] - world_u1
            seg_u1 = bounds["y_max"] - world_u0

        openings_anchored.append({
            "wall": side,
            "wall_idx": wi,
            "kind": op["kind"],
            "u_min": round(min(seg_u0, seg_u1), 4),
            "u_max": round(max(seg_u0, seg_u1), 4),
            "u_world_min": world_u0,
            "u_world_max": world_u1,
            "z_min": z_op_min,
            "z_max": sz(op["z_max"]),
            "width_m": round((op["u_max"] - op["u_min"]) * scale_factor, 3),
            "height_m": round(sz(op["z_max"]) - z_op_min, 3),
        })

    cam_pos = np.array([0.0, 0.0, sz(0.0)], dtype=np.float64)
    R_blender = R_man_from_cam @ np.diag([1.0, -1.0, -1.0])
    matrix_world = np.eye(4, dtype=np.float64)
    matrix_world[:3, :3] = R_blender
    matrix_world[:3, 3] = cam_pos

    hfov_deg = math.degrees(2.0 * math.atan(orig_w / (2.0 * fx_orig)))
    vfov_deg = math.degrees(2.0 * math.atan(orig_h / (2.0 * fy_orig)))
    lens_mm_36 = fx_orig * 36.0 / orig_w

    R_cv_w2c = R_man_from_cam.T
    t_cv_w2c = -R_cv_w2c @ cam_pos
    K_orig = np.array([[fx_orig, 0.0, cx_orig], [0.0, fy_orig, cy_orig], [0.0, 0.0, 1.0]], dtype=np.float64)

    candidate_corners = [
        ("NW_floor", [bounds["x_min"], bounds["y_max"], 0.0]),
        ("NE_floor", [bounds["x_max"], bounds["y_max"], 0.0]),
        ("NW_ceil", [bounds["x_min"], bounds["y_max"], bounds["z_max"]]),
        ("NE_ceil", [bounds["x_max"], bounds["y_max"], bounds["z_max"]]),
        ("SW_floor", [bounds["x_min"], bounds["y_min"], 0.0]),
        ("SE_floor", [bounds["x_max"], bounds["y_min"], 0.0]),
        ("SW_ceil", [bounds["x_min"], bounds["y_min"], bounds["z_max"]]),
        ("SE_ceil", [bounds["x_max"], bounds["y_min"], bounds["z_max"]]),
        ("N_mid_floor", [0.5 * (bounds["x_min"] + bounds["x_max"]), bounds["y_max"], 0.0]),
        ("N_mid_ceil", [0.5 * (bounds["x_min"] + bounds["x_max"]), bounds["y_max"], bounds["z_max"]]),
    ]
    anchors = []
    for cname, xyz in candidate_corners:
        p3 = np.array(xyz, dtype=np.float64)
        pc = R_cv_w2c @ p3 + t_cv_w2c
        if pc[2] <= 0.2:
            continue
        uv = K_orig @ pc
        u_px, v_px = float(uv[0] / uv[2]), float(uv[1] / uv[2])
        if 8 <= u_px <= orig_w - 8 and 8 <= v_px <= orig_h - 8:
            anchors.append({"name": cname, "world": [round(float(v), 4) for v in p3], "pixel": [round(u_px, 2), round(v_px, 2)]})

    if len(anchors) < 12:
        grid_samples = []
        for frac_x in (0.15, 0.5, 0.85):
            gx = bounds["x_min"] + frac_x * (bounds["x_max"] - bounds["x_min"])
            for frac_z in (0.15, 0.5, 0.85):
                gz = frac_z * bounds["z_max"]
                grid_samples.append((f"N_{frac_x:.2f}_{frac_z:.2f}", [gx, bounds["y_max"], gz]))
        for frac_y in (0.25, 0.55, 0.85):
            gy = bounds["y_min"] + frac_y * (bounds["y_max"] - bounds["y_min"])
            for frac_z in (0.2, 0.8):
                gz = frac_z * bounds["z_max"]
                grid_samples.append((f"W_{frac_y:.2f}_{frac_z:.2f}", [bounds["x_min"], gy, gz]))
                grid_samples.append((f"E_{frac_y:.2f}_{frac_z:.2f}", [bounds["x_max"], gy, gz]))
        for cname, xyz in grid_samples:
            p3 = np.array(xyz, dtype=np.float64)
            pc = R_cv_w2c @ p3 + t_cv_w2c
            if pc[2] <= 0.25:
                continue
            uv = K_orig @ pc
            u_px, v_px = float(uv[0] / uv[2]), float(uv[1] / uv[2])
            if 12 <= u_px <= orig_w - 12 and 12 <= v_px <= orig_h - 12:
                anchors.append({"name": cname, "world": [round(float(v), 4) for v in p3], "pixel": [round(u_px, 2), round(v_px, 2)]})

    floor_area_m2 = round((bounds["x_max"] - bounds["x_min"]) * (bounds["y_max"] - bounds["y_min"]), 3)
    layout_spec = {
        "source_route": "DA3METRIC-LARGE+GeoCalib(distorted)",
        "polygon_xy_m": polygon_xy_m,
        "z_min": 0.0,
        "z_max": bounds["z_max"],
        "bounds": bounds,
        "floor_area_m2": floor_area_m2,
        "wall_thickness": 0.14,
        "floor_thickness": 0.12,
        "ceiling_thickness": 0.12,
        "raw_dimensions_m": {
            "width_x": round(x_max_raw - x_min_raw, 3),
            "depth_y": round(y_max_raw - y_min_raw, 3),
            "height_z": round(raw_height, 3),
        },
        "anchored_dimensions_m": {
            "width_x": round(bounds["x_max"] - bounds["x_min"], 3),
            "depth_y": round(bounds["y_max"] - bounds["y_min"], 3),
            "height_z": round(bounds["z_max"] - bounds["z_min"], 3),
        },
        "scale_factor": round(scale_factor, 4),
        "scale_source": scale_source,
        "openings": openings_anchored,
        "ransac_planes_summary": [
            {"id": p["id"], "kind": p["kind"], "normal": [round(float(v), 4) for v in p["normal"]], "inliers": p["inliers"]}
            for p in planes
        ],
    }

    camera_spec = {
        "name": "Camera_Main",
        "image_width": orig_w,
        "image_height": orig_h,
        "fx_px": round(fx_orig, 2),
        "fy_px": round(fy_orig, 2),
        "cx_px": round(cx_orig, 2),
        "cy_px": round(cy_orig, 2),
        "hfov_deg": round(hfov_deg, 2),
        "vfov_deg": round(vfov_deg, 2),
        "lens_mm_36": round(lens_mm_36, 2),
        "sensor_width_mm": 36.0,
        "matrix_world": [[round(float(v), 6) for v in row] for row in matrix_world],
    }

    return layout_spec, camera_spec, anchors


def main() -> None:
    ap = argparse.ArgumentParser(description="Single-view K_auth + GeoCalib(distorted) + DA3METRIC-LARGE shell extractor.")
    ap.add_argument("--image", required=True)
    ap.add_argument("--out-dir", required=True)
    ap.add_argument("--device", default="mps")
    args = ap.parse_args()

    import numpy as np
    import open3d as o3d
    from PIL import Image
    import torch
    from depth_anything_3.api import DepthAnything3
    from geocalib import GeoCalib

    image_path = Path(args.image).resolve()
    out_dir = Path(args.out_dir).resolve()
    out_dir.mkdir(parents=True, exist_ok=True)

    with Image.open(image_path) as im:
        rgb_img = np.asarray(im.convert("RGB"))
        orig_h, orig_w = rgb_img.shape[:2]

    device = torch.device(args.device)
    t_load0 = time.perf_counter()
    geocalib = GeoCalib(weights="distorted").to(device)
    da3 = DepthAnything3.from_pretrained("depth-anything/DA3METRIC-LARGE").to(device)
    t_load = time.perf_counter() - t_load0

    img_tensor = geocalib.load_image(image_path).to(device)
    if args.device == "mps":
        torch.mps.synchronize()
    t0 = time.perf_counter()
    geo_out = geocalib.calibrate(img_tensor, camera_model="radial")
    if args.device == "mps":
        torch.mps.synchronize()
    t_geo = time.perf_counter() - t0

    cam = geo_out["camera"]
    grav = geo_out["gravity"]
    fx_geo = float(cam.f[0, 0].cpu())
    fy_geo = float(cam.f[0, 1].cpu())
    cx_geo = float(cam.c[0, 0].cpu())
    cy_geo = float(cam.c[0, 1].cpu())
    k1 = float(cam.k1[0].cpu()) if hasattr(cam, "k1") else 0.0
    g_cam = grav.vec3d[0].cpu().numpy()

    exif_k = get_exif_k_auth(image_path, orig_w, orig_h)
    if exif_k is not None:
        fx_auth = exif_k["fx_px"]
        fy_auth = exif_k["fy_px"]
        cx_auth = exif_k["cx_px"]
        cy_auth = exif_k["cy_px"]
        focal_source = exif_k["focal_source"]
    else:
        fx_auth, fy_auth, cx_auth, cy_auth = fx_geo, fy_geo, cx_geo, cy_geo
        focal_source = "GeoCalib(distorted)"

    if args.device == "mps":
        torch.mps.synchronize()
    t1 = time.perf_counter()
    pred = da3.inference([str(image_path)], process_res=504)
    if args.device == "mps":
        torch.mps.synchronize()
    t_da3 = time.perf_counter() - t1

    raw_depth = pred.depth[0]
    dh, dw = raw_depth.shape
    fx_d = fx_auth * (dw / orig_w)
    fy_d = fy_auth * (dh / orig_h)
    cx_d = cx_auth * (dw / orig_w)
    cy_d = cy_auth * (dh / orig_h)
    K_d = np.array([[fx_d, 0.0, cx_d], [0.0, fy_d, cy_d], [0.0, 0.0, 1.0]], dtype=np.float64)

    metric_depth_raw = raw_depth * (fx_d / 300.0)

    uu, vv = np.meshgrid(np.arange(dw, dtype=np.float64), np.arange(dh, dtype=np.float64))
    valid = np.isfinite(metric_depth_raw) & (metric_depth_raw > 0.1) & (metric_depth_raw < 25.0)
    Z = metric_depth_raw[valid]
    X = (uu[valid] - cx_d) / fx_d * Z
    Y = (vv[valid] - cy_d) / fy_d * Z
    P_cam = np.stack([X, Y, Z], axis=-1)

    R_cw = build_gravity_rotation(g_cam)
    P_grav = P_cam @ R_cw.T
    planes_grav, t_ransac1 = fit_planes_ransac(P_grav)
    yaw = estimate_manhattan_yaw(planes_grav)
    R_yaw = rot_z(-yaw)
    R_man_from_cam = R_yaw @ R_cw
    P_man = P_grav @ R_yaw.T
    planes_man, t_ransac2 = fit_planes_ransac(P_man)

    layout_spec, camera_spec, anchors = build_room_from_planes(
        planes_man,
        P_man,
        R_man_from_cam,
        metric_depth_raw,
        K_d,
        rgb_img,
        orig_w,
        orig_h,
        fx_auth,
        fy_auth,
        cx_auth,
        cy_auth,
    )
    camera_spec["focal_source"] = focal_source
    camera_spec["k1"] = round(k1, 5)
    camera_spec["geocalib_raw_hfov_deg"] = round(math.degrees(2.0 * math.atan(orig_w / (2.0 * fx_geo))), 2)
    camera_spec["depth_shape"] = [int(dh), int(dw)]
    camera_spec["K_d"] = K_d.tolist()

    scale_factor = float(layout_spec["scale_factor"])
    depth_anchored = (metric_depth_raw * scale_factor).astype(np.float32)

    ply_path = out_dir / "points.ply"
    P_world = P_man * scale_factor + np.array([0.0, 0.0, camera_spec["matrix_world"][2][3]])
    pcd = o3d.geometry.PointCloud()
    pcd.points = o3d.utility.Vector3dVector(P_world)
    pcd_down = pcd.voxel_down_sample(voxel_size=0.04)
    o3d.io.write_point_cloud(str(ply_path), pcd_down)
    layout_spec["ply_anchored"] = str(ply_path)

    np.save(out_dir / "depth_metric.npy", depth_anchored)
    (out_dir / "layout_spec.json").write_text(json.dumps(layout_spec, indent=2), encoding="utf-8")
    (out_dir / "camera_auth.json").write_text(json.dumps(camera_spec, indent=2), encoding="utf-8")
    (out_dir / "anchors.json").write_text(json.dumps(anchors, indent=2), encoding="utf-8")

    summary = {
        "load_s": round(t_load, 3),
        "geocalib_s": round(t_geo, 3),
        "da3_s": round(t_da3, 3),
        "ransac_s": round(t_ransac1 + t_ransac2, 3),
        "focal_source": focal_source,
        "hfov_auth_deg": camera_spec["hfov_deg"],
        "geocalib_raw_hfov_deg": camera_spec["geocalib_raw_hfov_deg"],
        "k1": camera_spec["k1"],
        "scale_factor": scale_factor,
        "scale_source": layout_spec["scale_source"],
        "anchored_dimensions_m": layout_spec["anchored_dimensions_m"],
        "openings": layout_spec["openings"],
        "anchors_count": len(anchors),
    }
    print(json.dumps(summary, indent=2))


if __name__ == "__main__":
    main()
