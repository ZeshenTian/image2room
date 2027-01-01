# SPDX-License-Identifier: GPL-3.0-or-later
#!/usr/bin/env python3
"""Render the main, reverse and top-down cutaway views with CPU Cycles."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

import bpy
from mathutils import Vector

SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

import compat as b53  # noqa: E402


def choose_reverse_pose(scene, camera, forward, cx, cy, span_x, span_y):
    """Keep the fallback camera inside the room and avoid nearby occluders."""
    axis = Vector((forward.x, forward.y, 0))
    if axis.length < 1e-5:
        axis = Vector((0, 1, 0))
    axis.normalize()
    side = Vector((-axis.y, axis.x, 0))
    radius = 0.5 * min(span_x / max(abs(axis.x), 1e-5), span_y / max(abs(axis.y), 1e-5))
    center = Vector((cx, cy, 1.65))
    target = Vector((cx, cy, 1.05))
    graph = bpy.context.evaluated_depsgraph_get()
    frame = camera.data.view_frame(scene=scene)
    # Sample the frame, not only the center ray. A nearby lampshade can fill
    # most of the image while leaving the optical axis unobstructed.
    rays = [frame[0].lerp(frame[1], u).lerp(frame[3].lerp(frame[2], u), v).normalized()
            for u in (0.1, 0.3, 0.5, 0.7, 0.9) for v in (0.1, 0.3, 0.5, 0.7, 0.9)]
    poses = []
    for depth in (0.82, 0.65):
        for shift in (0, 0.24, -0.24, 0.36, -0.36):
            pos = center + axis * (radius * depth) + side * (min(span_x, span_y) * shift)
            if abs(pos.x - cx) > span_x * 0.46 or abs(pos.y - cy) > span_y * 0.46:
                continue
            rot = (target - pos).to_track_quat("-Z", "Y")
            blocked = sum(scene.ray_cast(graph, pos, rot @ ray, distance=min(1.1, radius * 0.6))[0]
                          for ray in rays)
            poses.append((blocked, pos, rot))
    return min(poses, key=lambda pose: pose[0])


def main() -> None:
    argv = sys.argv[sys.argv.index("--") + 1 :] if "--" in sys.argv else []
    ap = argparse.ArgumentParser(description="Render camera-matched view and Ceiling.hide_render=True top-down cutaway.")
    ap.add_argument("--blend", required=True)
    ap.add_argument("--out-cam", required=True)
    ap.add_argument("--out-top", required=True)
    ap.add_argument("--out-reverse", required=True)
    ap.add_argument("--camera-name", default="Camera_Main")
    ap.add_argument("--samples", type=int, default=48)
    ap.add_argument("--width", type=int, default=1024)
    args = ap.parse_args(argv)

    bpy.ops.wm.open_mainfile(filepath=args.blend)
    scene = bpy.context.scene
    b53.enforce_cpu_cycles(scene, samples=args.samples, use_denoising=True, threads=8)

    orig_w, orig_h = scene.render.resolution_x, scene.render.resolution_y
    aspect = orig_h / max(1, orig_w)
    scene.render.resolution_x = args.width
    scene.render.resolution_y = int(round(args.width * aspect))
    scene.render.resolution_percentage = 100
    scene.render.image_settings.file_format = "PNG"

    cam_main = scene.objects.get(args.camera_name) or scene.camera
    if cam_main:
        scene.camera = cam_main
    Path(args.out_cam).parent.mkdir(parents=True, exist_ok=True)
    scene.render.filepath = str(args.out_cam)
    bpy.ops.render.render(write_still=True)

    floor = scene.objects.get("Floor")
    if floor:
        pts = [floor.matrix_world @ v.co for v in floor.data.vertices]
        xs, ys = [p.x for p in pts], [p.y for p in pts]
        cx, cy = 0.5 * (min(xs) + max(xs)), 0.5 * (min(ys) + max(ys))
        span_x, span_y = max(xs) - min(xs), max(ys) - min(ys)
    else:
        cx, cy, span_x, span_y = 0.0, 0.0, 5.0, 6.0

    # For multi-view scenes with calibrated cameras, use the real opposite-facing camera if present
    main_fwd = (cam_main.matrix_world.to_3x3() @ Vector((0.0, 0.0, -1.0))).normalized()
    best_opp = None
    best_dot = -0.35
    for obj in scene.objects:
        if obj.type == "CAMERA" and obj != cam_main and not obj.name.startswith("Camera_TopDown"):
            fwd_k = (obj.matrix_world.to_3x3() @ Vector((0.0, 0.0, -1.0))).normalized()
            d_val = float(main_fwd.dot(fwd_k))
            if d_val < best_dot:
                best_dot = d_val
                best_opp = obj

    if best_opp is not None:
        scene.camera = best_opp
    else:
        reverse = cam_main.copy()
        scene.collection.objects.link(reverse)
        blocked, pos, rot = choose_reverse_pose(scene, cam_main, main_fwd, cx, cy, span_x, span_y)
        reverse.location = pos
        reverse.rotation_euler = rot.to_euler()
        print(f"Reverse view: {blocked}/25 near obstacles at {tuple(round(v, 3) for v in pos)}")
        scene.camera = reverse
    Path(args.out_reverse).parent.mkdir(parents=True, exist_ok=True)
    scene.render.filepath = str(args.out_reverse)
    bpy.ops.render.render(write_still=True)

    ceil = scene.objects.get("Ceiling")
    if ceil:
        ceil.hide_render = True
    for o in scene.objects:
        if any(k in o.name.lower() for k in ("ceiling_fan", "ceiling_light")):
            o.hide_render = True
    top_data = bpy.data.cameras.new("Camera_TopDown_Temp")
    top_data.type = "ORTHO"
    top_data.ortho_scale = max(span_x, span_y) * 1.15
    top_obj = bpy.data.objects.new("Camera_TopDown_Temp", top_data)
    scene.collection.objects.link(top_obj)
    top_obj.location = (cx, cy, 8.0)
    top_obj.rotation_euler = (0.0, 0.0, 0.0)
    scene.camera = top_obj

    scene.render.resolution_x = args.width
    scene.render.resolution_y = args.width
    Path(args.out_top).parent.mkdir(parents=True, exist_ok=True)
    scene.render.filepath = str(args.out_top)
    bpy.ops.render.render(write_still=True)

    print(json.dumps({"ok": True, "cam": args.out_cam, "reverse": args.out_reverse, "top": args.out_top}))


if __name__ == "__main__":
    main()
