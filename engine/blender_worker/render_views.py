# SPDX-License-Identifier: GPL-3.0-or-later
#!/usr/bin/env python3
"""Render Camera_Main view + Ceiling.hide_render=True top-down cutaway view (CPU Cycles OIDN)."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

import bpy

SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

import compat as b53  # noqa: E402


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

    from mathutils import Vector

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
        target = Vector((cx, cy, 1.45))
        reverse.location = Vector((cx, cy, 1.55)) + 0.8 * (target - cam_main.location)
        reverse.rotation_euler = (target - reverse.location).to_track_quat("-Z", "Y").to_euler()
        scene.camera = reverse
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

    print(json.dumps({"ok": True, "cam": str(args.out_cam), "top": str(args.out_top)}))


if __name__ == "__main__":
    main()
