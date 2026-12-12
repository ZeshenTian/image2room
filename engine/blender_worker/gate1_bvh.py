# SPDX-License-Identifier: GPL-3.0-or-later
#!/usr/bin/env python3
"""
Step 7 Gate 1: Standalone Blender BVH Physics & Walkability Gate.
Evaluates world-space geometry via evaluated_depsgraph_get() + matrix_world + BVHTree + ray_cast.
Checks:
  1) Wall/furniture penetration <= 0.025 m (0 offending items)
  2) Floating objects <= 0.025 m (0 offending items; [-0.02, +0.025]m floor tolerance + 0.020m 3D adjacency)
  3) Walkability: cutoff_zones == [], walkable_area >= 1.5 m^2, longest_unobstructed_path >= 1.0 m
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from collections import deque
from pathlib import Path

import bmesh
import bpy
import numpy as np
from mathutils import Vector
from mathutils.bvhtree import BVHTree


def classify_role(name: str) -> str:
    low = name.lower()
    if any(k in low for k in (
        "balcony_exterior", "window_exterior", "outside_", "balcony_picket", "balcony_rail",
        "balcony_wire", "balcony_top_slab", "balcony_right_wall", "balcony_leaves",
        "balcony_pot", "balcony_stems", "balcony_floor",
    )):
        return "exterior"
    if (
        low == "floor"
        or (
            (low.startswith("floor_") or low in ("room_floor", "main_floor", "ground_floor"))
            and not any(k in low for k in (
                "lamp", "vase", "pot", "plant", "cushion", "pillow", "mat", "rug", "carpet",
                "mirror", "fan", "stand", "table", "chair", "bed", "sofa", "desk", "shelf",
                "suitcase", "luggage", "bag", "box", "basket", "bin", "tray", "shoe", "book",
            ))
        )
    ):
        return "floor"
    if "ceiling" in low and "light" not in low and "fan" not in low:
        return "ceiling"
    if "top_slab" in low:
        return "ceiling"
    if any(k in low for k in ("ceiling_light", "switch", "mirror", "wall_art", "wall_shelf", "wall_lamp", "headboard")):
        return "mounted_fixture"
    if any(k in low for k in ("rug", "carpet", "bed_runner", "bedspread")):
        return "thin_cover"
    if low == "walls" or low.startswith("wall_") and low[5:].isdigit() or any(k in low for k in (
        "partition", "opening_frame", "door_jamb", "door_casing", "door_back_leaf",
        "door_handle", "door_brass", "baseboard", "win_frame", "win_mullion", "win_muntin",
        "win_sash", "win_stile", "win_transom", "win_tsash", "window_glass", "windowsill",
    )):
        return "wall"
    return "furniture"


def build_world_bvh_entries(scene: bpy.types.Scene) -> list[dict]:
    depsgraph = bpy.context.evaluated_depsgraph_get()
    entries = []
    for obj in scene.objects:
        if obj.type != "MESH" or obj.hide_viewport or obj.hide_render or obj.display_type == "WIRE":
            continue
        if obj.name == "Cube" and len(scene.objects) > 10:
            continue
        eval_obj = obj.evaluated_get(depsgraph)
        mesh = eval_obj.to_mesh()
        if not mesh or len(mesh.polygons) == 0:
            eval_obj.to_mesh_clear()
            continue
        bm = bmesh.new()
        bm.from_mesh(mesh)
        bmesh.ops.transform(bm, matrix=eval_obj.matrix_world, verts=bm.verts)
        bmesh.ops.triangulate(bm, faces=bm.faces)
        bm.verts.ensure_lookup_table()
        bm.faces.ensure_lookup_table()

        verts_w = [v.co.copy() for v in bm.verts]
        edge_pts = []
        if len(bm.edges) <= 2500:
            for e in bm.edges:
                va, vb = e.verts[0].co, e.verts[1].co
                if (vb - va).length > 0.05:
                    for t in (0.25, 0.50, 0.75):
                        edge_pts.append(va.lerp(vb, t))
        xs = [v.x for v in verts_w]
        ys = [v.y for v in verts_w]
        zs = [v.z for v in verts_w]
        entries.append({
            "name": obj.name,
            "obj": obj,
            "role": classify_role(obj.name),
            "bvh": BVHTree.FromBMesh(bm, epsilon=0.0),
            "verts": verts_w,
            "edge_pts": edge_pts,
            "min": Vector((min(xs), min(ys), min(zs))),
            "max": Vector((max(xs), max(ys), max(zs))),
        })
        bm.free()
        eval_obj.to_mesh_clear()
    return entries


def aabb_overlap(a_min: Vector, a_max: Vector, b_min: Vector, b_max: Vector, pad: float = 0.0) -> bool:
    return (
        a_min.x <= b_max.x + pad and a_max.x >= b_min.x - pad
        and a_min.y <= b_max.y + pad and a_max.y >= b_min.y - pad
        and a_min.z <= b_max.z + pad and a_max.z >= b_min.z - pad
    )


def detect_floor_z(entries: list[dict]) -> tuple[float, list[dict]]:
    floor_entries = []
    for e in entries:
        if e["role"] != "floor":
            continue
        span = e["max"] - e["min"]
        if span.z <= 0.25 and span.x * span.y >= 4.0 and e["max"].z <= 0.25:
            floor_entries.append(e)
        else:
            e["role"] = "furniture"
    if not floor_entries:
        cands = []
        for e in entries:
            span = e["max"] - e["min"]
            if span.z <= 0.25 and span.x * span.y >= 4.0 and e["max"].z <= 0.25:
                cands.append(e)
        floor_entries = cands
    if not floor_entries:
        return 0.0, []
    floor_z = max(e["max"].z for e in floor_entries)
    return round(floor_z, 4), floor_entries


def _sample_object_probes(furn: dict) -> list[Vector]:
    mn, mx = furn["min"], furn["max"]
    pts = list(furn["verts"]) + list(furn.get("edge_pts", []))
    cx, cy, cz = 0.5 * (mn.x + mx.x), 0.5 * (mn.y + mx.y), 0.5 * (mn.z + mx.z)
    for t in (0.1, 0.25, 0.4, 0.5, 0.6, 0.75, 0.9):
        pts.append(Vector((mn.x + t * (mx.x - mn.x), cy, cz)))
        pts.append(Vector((cx, mn.y + t * (mx.y - mn.y), cz)))
        pts.append(Vector((mn.x + t * (mx.x - mn.x), mn.y + t * (mx.y - mn.y), cz)))
        pts.append(Vector((mn.x + t * (mx.x - mn.x), mx.y - t * (mx.y - mn.y), cz)))
    return pts


def check_penetrations(
    entries: list[dict],
    floor_z: float,
    floor_entries: list[dict] | None = None,
    pen_thresh_m: float = 0.025,
) -> list[dict]:
    walls = [e for e in entries if e["role"] == "wall"]
    floors = floor_entries or [e for e in entries if e["role"] == "floor"]
    penetrations = []
    for furn in entries:
        if furn["role"] not in ("furniture", "mounted_fixture"):
            continue
        probes = _sample_object_probes(furn)
        mn, mx = furn["min"], furn["max"]
        cz = 0.5 * (mn.z + mx.z)
        cy = 0.5 * (mn.y + mx.y)
        cx = 0.5 * (mn.x + mx.x)

        for wall in walls:
            if not aabb_overlap(mn, mx, wall["min"], wall["max"], pad=-0.01):
                continue
            max_depth = 0.0
            deep_pts = 0
            wbvh = wall["bvh"]
            wmin, wmax = wall["min"], wall["max"]

            if furn["bvh"].overlap(wbvh):
                for v in probes:
                    if not (
                        wmin.x - 0.001 <= v.x <= wmax.x + 0.001
                        and wmin.y - 0.001 <= v.y <= wmax.y + 0.001
                        and wmin.z - 0.001 <= v.z <= wmax.z + 0.001
                    ):
                        continue
                    loc, normal, _, dist = wbvh.find_nearest(v)
                    if loc is None or normal is None:
                        continue
                    inward = -(v - loc).dot(normal)
                    if inward > pen_thresh_m:
                        hit_out, hn, _, _ = wbvh.ray_cast(v, normal, 1.0)
                        if hit_out is not None and hn.dot(normal) > 0.2:
                            hit_entry, _, _, hd_entry = wbvh.ray_cast(v, -normal, 1.0)
                            depth = max(dist, hd_entry) if hit_entry is not None else dist
                            deep_pts += 1
                            if depth > max_depth:
                                max_depth = depth

            # Straddle ray-cast check across object's X, Y, and horizontal diagonals
            span_segments = [
                (Vector((mn.x, cy, cz)), Vector((mx.x, cy, cz))),
                (Vector((cx, mn.y, cz)), Vector((cx, mx.y, cz))),
                (Vector((mn.x, mn.y, cz)), Vector((mx.x, mx.y, cz))),
                (Vector((mn.x, mx.y, cz)), Vector((mx.x, mn.y, cz))),
            ]
            for pa, pb in span_segments:
                dv = pb - pa
                dist_ab = dv.length
                if dist_ab < 0.05:
                    continue
                d_hat = dv / dist_ab
                hit1, _, _, d1 = wbvh.ray_cast(pa, d_hat, dist_ab)
                if hit1 is not None and 0.01 < d1 < dist_ab - pen_thresh_m:
                    hit2, _, _, d2 = wbvh.ray_cast(pb, -d_hat, dist_ab)
                    if hit2 is not None and (d1 + d2) < dist_ab - pen_thresh_m:
                        # Object crosses completely through a wall slab
                        cross_d = dist_ab - d1 - d2
                        straddle_depth = max(cross_d, min(d1, d2))
                        if straddle_depth > pen_thresh_m:
                            deep_pts += 1
                            max_depth = max(max_depth, straddle_depth)

            if deep_pts > 0 and max_depth > pen_thresh_m:
                penetrations.append({
                    "object": furn["name"],
                    "against": wall["name"],
                    "depth_m": round(max_depth, 4),
                    "penetrating_verts": deep_pts,
                })

        # Exterior-boundary check: if any furniture vertex/probe is outside Floor slab, it protrudes outside room shell
        if floors and not any(p["object"] == furn["name"] for p in penetrations):
            out_pts = 0
            for v in furn["verts"]:
                on_fl = False
                for fe in floors:
                    hloc, _, _, _ = fe["bvh"].ray_cast(Vector((v.x, v.y, floor_z + 0.50)), Vector((0.0, 0.0, -1.0)), 1.0)
                    if hloc is not None:
                        on_fl = True
                        break
                if not on_fl:
                    out_pts += 1
            if out_pts > 0:
                penetrations.append({
                    "object": furn["name"],
                    "against": "exterior_boundary",
                    "depth_m": 0.14,
                    "penetrating_verts": out_pts,
                })
    return penetrations


def check_floating(entries: list[dict], floor_entries: list[dict], float_thresh_m: float = 0.025) -> list[dict]:
    if floor_entries:
        room_min_x = min(e["min"].x for e in floor_entries) - 0.3
        room_max_x = max(e["max"].x for e in floor_entries) + 0.3
        room_min_y = min(e["min"].y for e in floor_entries) - 0.3
        room_max_y = max(e["max"].y for e in floor_entries) + 0.3
    else:
        room_min_x, room_max_x, room_min_y, room_max_y = -50.0, 50.0, -50.0, 50.0

    floating = []
    for furn in entries:
        if furn["role"] not in ("furniture", "mounted_fixture"):
            continue
        cx = 0.5 * (furn["min"].x + furn["max"].x)
        cy = 0.5 * (furn["min"].y + furn["max"].y)
        if not (room_min_x <= cx <= room_max_x and room_min_y <= cy <= room_max_y):
            continue

        min_z = furn["min"].z
        on_floor = False
        for fe in floor_entries:
            if (
                fe["min"].z - 0.02 <= min_z <= fe["max"].z + float_thresh_m
                and aabb_overlap(furn["min"], furn["max"], fe["min"], fe["max"], pad=0.01)
            ):
                on_floor = True
                break
        if on_floor:
            continue

        sample_verts = furn["verts"]
        if len(sample_verts) > 250:
            sample_verts = sample_verts[:: max(1, len(sample_verts) // 250)]

        nearest_3d = 999.0
        nearest_obj = None
        for other in entries:
            if other["name"] == furn["name"] or other["role"] == "exterior":
                continue
            if not aabb_overlap(furn["min"], furn["max"], other["min"], other["max"], pad=0.25):
                continue
            if furn["bvh"].overlap(other["bvh"]):
                nearest_3d = 0.0
                nearest_obj = other["name"]
                break
            obvh = other["bvh"]
            for v in sample_verts:
                loc, _, _, d = obvh.find_nearest(v, 0.25)
                if loc is not None and d < nearest_3d:
                    nearest_3d = d
                    nearest_obj = other["name"]
            if nearest_3d <= 0.020:
                break
        if nearest_3d <= 0.020:
            continue

        bottom_pts = [v for v in furn["verts"] if v.z <= min_z + 0.015]
        bottom_pts.append(Vector((cx, cy, min_z)))
        if len(bottom_pts) > 200:
            bottom_pts = bottom_pts[:: max(1, len(bottom_pts) // 200)]

        down_gap = 999.0
        down_support = None
        for other in entries:
            if other["name"] == furn["name"] or other["role"] in ("exterior", "ceiling"):
                continue
            if other["max"].z < min_z - 2.5 or other["min"].z > min_z + 0.05:
                continue
            if not (
                furn["min"].x - 0.05 <= other["max"].x and furn["max"].x + 0.05 >= other["min"].x
                and furn["min"].y - 0.05 <= other["max"].y and furn["max"].y + 0.05 >= other["min"].y
            ):
                continue
            obvh = other["bvh"]
            for p in bottom_pts:
                origin = Vector((p.x, p.y, p.z + 0.005))
                hit_loc, _, _, hit_dist = obvh.ray_cast(origin, Vector((0.0, 0.0, -1.0)), 2.5)
                if hit_loc is not None:
                    gap = max(0.0, hit_dist - 0.005)
                    if gap < down_gap:
                        down_gap = gap
                        down_support = other["name"]

        reported_gap = down_gap if down_gap < 900.0 else nearest_3d
        if reported_gap > float_thresh_m:
            floating.append({
                "object": furn["name"],
                "min_z_m": round(min_z, 4),
                "gap_m": round(reported_gap, 4),
                "nearest_support": down_support or nearest_obj,
            })
    return floating


def compute_longest_unobstructed_path(reach_capsule: set, x0: float, y0: float, grid_step: float = 0.05) -> float:
    reach = list(reach_capsule)
    if len(reach) < 2:
        return 0.0
    pts = np.array([(x0 + ix * grid_step, y0 + iy * grid_step) for ix, iy in reach], dtype=np.float64)
    step_pts = pts[:: max(1, len(pts) // 160)]
    longest = 0.0
    for i in range(len(step_pts)):
        pa = step_pts[i]
        for j in range(i + 1, len(step_pts)):
            pb = step_pts[j]
            dist = float(np.linalg.norm(pb - pa))
            if dist <= longest:
                continue
            n_s = max(2, int(dist / (grid_step * 0.8)))
            clear = True
            for t in np.linspace(0.0, 1.0, n_s):
                px = pa[0] + t * (pb[0] - pa[0])
                py = pa[1] + t * (pb[1] - pa[1])
                ix = int(round((px - x0) / grid_step))
                iy = int(round((py - y0) / grid_step))
                if (ix, iy) not in reach_capsule:
                    clear = False
                    break
            if clear:
                longest = dist
    return round(longest, 3)


def check_walkability(
    scene: bpy.types.Scene,
    entries: list[dict],
    floor_entries: list[dict],
    floor_z: float,
    capsule_radius: float = 0.25,
    probe_radius: float = 0.15,
    grid_step: float = 0.05,
) -> dict:
    if not floor_entries:
        return {"ok": False, "error": "No structural floor mesh found"}

    f_min_x = min(e["min"].x for e in floor_entries) + 0.05
    f_max_x = max(e["max"].x for e in floor_entries) - 0.05
    f_min_y = min(e["min"].y for e in floor_entries) + 0.05
    f_max_y = max(e["max"].y for e in floor_entries) - 0.05

    obstacles = [
        e for e in entries
        if e["role"] in ("wall", "furniture")
        and e["max"].z > floor_z + 0.15
        and e["min"].z < floor_z + 1.80
    ]

    nx = max(1, int((f_max_x - f_min_x) / grid_step) + 1)
    ny = max(1, int((f_max_y - f_min_y) / grid_step) + 1)
    z_slices = [floor_z + 0.25, floor_z + 0.65, floor_z + 1.15, floor_z + 1.60]

    clearance = [[-1.0] * ny for _ in range(nx)]
    for ix in range(nx):
        x = f_min_x + ix * grid_step
        for iy in range(ny):
            y = f_min_y + iy * grid_step
            on_floor = False
            for fe in floor_entries:
                hit_loc, _, _, _ = fe["bvh"].ray_cast(Vector((x, y, floor_z + 0.35)), Vector((0.0, 0.0, -1.0)), 0.50)
                if hit_loc is not None and abs(hit_loc.z - floor_z) <= 0.05:
                    on_floor = True
                    break
            if not on_floor:
                continue

            min_d = 0.60
            for obs in obstacles:
                if not (
                    obs["min"].x - 0.55 <= x <= obs["max"].x + 0.55
                    and obs["min"].y - 0.55 <= y <= obs["max"].y + 0.55
                ):
                    continue
                obvh = obs["bvh"]
                for zs in z_slices:
                    if zs < obs["min"].z - 0.15 or zs > obs["max"].z + 0.15:
                        continue
                    loc, _, _, _ = obvh.find_nearest(Vector((x, y, zs)), 0.55)
                    if loc is not None:
                        d_xy = ((loc.x - x) ** 2 + (loc.y - y) ** 2) ** 0.5
                        if d_xy < min_d:
                            min_d = d_xy
            clearance[ix][iy] = min_d

    seed = None
    cam = scene.objects.get("Camera_Main") or scene.camera
    if cam:
        cx_i = round((cam.location.x - f_min_x) / grid_step)
        cy_i = round((cam.location.y - f_min_y) / grid_step)
        best_d = -1.0
        for dx in range(-6, 7):
            for dy in range(-6, 7):
                ix, iy = cx_i + dx, cy_i + dy
                if 0 <= ix < nx and 0 <= iy < ny and clearance[ix][iy] >= capsule_radius:
                    if clearance[ix][iy] > best_d:
                        best_d = clearance[ix][iy]
                        seed = (ix, iy)
    if seed is None:
        best_d = -1.0
        for ix in range(nx):
            for iy in range(ny):
                if clearance[ix][iy] > best_d:
                    best_d = clearance[ix][iy]
                    seed = (ix, iy)

    def bfs_reach(rad: float, start) -> set:
        if start is None or clearance[start[0]][start[1]] < rad:
            return set()
        vis = {start}
        q = deque([start])
        while q:
            ix, iy = q.popleft()
            for dx, dy in ((1, 0), (-1, 0), (0, 1), (0, -1)):
                jx, jy = ix + dx, iy + dy
                if 0 <= jx < nx and 0 <= jy < ny and (jx, jy) not in vis and clearance[jx][jy] >= rad:
                    vis.add((jx, jy))
                    q.append((jx, jy))
        return vis

    reach_probe = bfs_reach(probe_radius, seed)
    reach_capsule = bfs_reach(capsule_radius, seed)
    unreachable_standable = {p for p in reach_probe if clearance[p[0]][p[1]] >= capsule_radius and p not in reach_capsule}

    cell_area = grid_step * grid_step
    rem = set(unreachable_standable)
    cutoff_zones = []
    while rem:
        s = next(iter(rem))
        comp = {s}
        rem.remove(s)
        q = deque([s])
        while q:
            ix, iy = q.popleft()
            for dx, dy in ((1, 0), (-1, 0), (0, 1), (0, -1)):
                nb = (ix + dx, iy + dy)
                if nb in rem:
                    rem.remove(nb)
                    comp.add(nb)
                    q.append(nb)
        area_m2 = len(comp) * cell_area
        if area_m2 >= 0.50:
            cutoff_zones.append({"area_m2": round(area_m2, 3)})

    longest_path = compute_longest_unobstructed_path(reach_capsule, f_min_x, f_min_y, grid_step=grid_step)
    walk_area = round(len(reach_capsule) * cell_area, 3)
    ok = (len(cutoff_zones) == 0) and (walk_area >= 1.5) and (longest_path >= 1.0)
    return {
        "ok": ok,
        "floor_z_m": floor_z,
        "grid_shape": [nx, ny],
        "probe_area_m2": round(len(reach_probe) * cell_area, 3),
        "capsule_050m_area_m2": walk_area,
        "longest_unobstructed_path_m": longest_path,
        "cutoff_zones": cutoff_zones,
    }


def main() -> None:
    argv = sys.argv[sys.argv.index("--") + 1 :] if "--" in sys.argv else []
    ap = argparse.ArgumentParser(description="Gate 1: Blender BVH Physics & Walkability Gate.")
    ap.add_argument("--input", required=True, help="Path to .blend or .glb")
    ap.add_argument("--out-json", default="")
    ap.add_argument("--pen-thresh", type=float, default=0.025)
    ap.add_argument("--float-thresh", type=float, default=0.025)
    args = ap.parse_args(argv)

    in_path = Path(args.input).resolve()
    bpy.ops.wm.read_factory_settings(use_empty=True)
    if in_path.suffix.lower() == ".blend":
        bpy.ops.wm.open_mainfile(filepath=str(in_path))
    else:
        bpy.ops.import_scene.gltf(filepath=str(in_path))

    scene = bpy.context.scene
    t0 = time.monotonic()
    entries = build_world_bvh_entries(scene)
    floor_z, floor_entries = detect_floor_z(entries)
    pens = check_penetrations(entries, floor_z, floor_entries=floor_entries, pen_thresh_m=args.pen_thresh)
    flts = check_floating(entries, floor_entries, float_thresh_m=args.float_thresh)
    walk = check_walkability(scene, entries, floor_entries, floor_z)
    dt = round(time.monotonic() - t0, 3)

    gate_pass = (len(pens) == 0) and (len(flts) == 0) and bool(walk.get("ok"))
    report = {
        "input": str(in_path),
        "gate_pass": gate_pass,
        "elapsed_s": dt,
        "mesh_count": len(entries),
        "floor_z_m": floor_z,
        "penetrations": pens,
        "floating": flts,
        "walkability": walk,
    }
    if args.out_json:
        Path(args.out_json).parent.mkdir(parents=True, exist_ok=True)
        Path(args.out_json).write_text(json.dumps(report, indent=2), encoding="utf-8")
    print("GATE1=" + json.dumps(report, indent=2))
    if not gate_pass:
        sys.exit(2)


if __name__ == "__main__":
    main()
