# SPDX-License-Identifier: GPL-3.0-or-later
#!/usr/bin/env python3
"""
Step 6a: Clean Standalone Blender 5.3.0 GLB Exporter.
Strips dead route2_native & broken Blender native KTX2 compression (Error 11 / 22.8 MB bloat).
Ensures UV0 active_render=True, clamps all materials [0, 1], filters WIRE cages,
and outputs clean WEBP (default) or AUTO (for external toktx) GLB + Y-up Three.js camera metadata.
"""

from __future__ import annotations

import argparse
import json
import math
import sys
import time
from pathlib import Path

import bpy
from mathutils import Vector

SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

import compat as b53  # noqa: E402


def prepare_scene_for_export(scene: bpy.types.Scene) -> list[bpy.types.Object]:
    export_objs = []
    for obj in scene.objects:
        if obj.hide_render:
            continue
        if obj.type == "MESH":
            if obj.display_type == "WIRE":
                continue
            me = obj.data
            if len(me.uv_layers) >= 1:
                me.uv_layers[0].active_render = True
                me.uv_layers[0].active = True
            export_objs.append(obj)
    b53.clamp_all_materials()
    return export_objs


def extract_threejs_camera_meta(scene: bpy.types.Scene, cam_name: str = "Camera_Main") -> dict | None:
    cam = scene.objects.get(cam_name) or scene.camera
    if not cam or cam.type != "CAMERA":
        return None
    mw = cam.matrix_world
    p = mw.translation
    fwd_bl = (mw.to_3x3() @ Vector((0.0, 0.0, -1.0))).normalized()
    res_x = max(1, int(scene.render.resolution_x))
    res_y = max(1, int(scene.render.resolution_y))
    aspect = res_x / float(res_y)
    lens = float(cam.data.lens)
    sw = float(cam.data.sensor_width)
    if cam.data.sensor_fit == "HORIZONTAL" or (cam.data.sensor_fit == "AUTO" and aspect >= 1.0):
        hfov_rad = 2.0 * math.atan(sw / (2.0 * lens))
        vfov_rad = 2.0 * math.atan(math.tan(hfov_rad * 0.5) / aspect)
    else:
        vfov_rad = 2.0 * math.atan(sw / (2.0 * lens))
    # Blender Z-up -> glTF/Three.js Y-up: (x, y, z) -> (x, z, -y)
    return {
        "pos": [round(p.x, 4), round(p.z, 4), round(-p.y, 4)],
        "fwd": [round(fwd_bl.x, 5), round(fwd_bl.z, 5), round(-fwd_bl.y, 5)],
        "fov_v_deg": round(math.degrees(vfov_rad), 2),
    }


def main() -> None:
    argv = sys.argv[sys.argv.index("--") + 1 :] if "--" in sys.argv else []
    ap = argparse.ArgumentParser(description="Clean Blender 5.3.0 GLB exporter (no native KTX2).")
    ap.add_argument("--blend", required=True)
    ap.add_argument("--out-glb", required=True)
    ap.add_argument("--format", choices=["WEBP", "AUTO"], default="WEBP", help="WEBP for default glTF-Transform pipeline; AUTO for external toktx")
    ap.add_argument("--quality", type=int, default=85)
    ap.add_argument("--meta-out", default="", help="Optional path to save Three.js Y-up camera metadata JSON")
    args = ap.parse_args(argv)

    bpy.ops.wm.open_mainfile(filepath=args.blend)
    scene = bpy.context.scene
    export_objs = prepare_scene_for_export(scene)

    bpy.ops.object.select_all(action="DESELECT")
    for o in export_objs:
        o.select_set(True)

    out_glb = Path(args.out_glb)
    out_glb.parent.mkdir(parents=True, exist_ok=True)

    t0 = time.monotonic()
    # Meshopt runs in the Node worker. Blender 4.2 has no such export option.
    options = {}
    if "export_meshopt_compression_enable" in bpy.ops.export_scene.gltf.get_rna_type().properties:
        options["export_meshopt_compression_enable"] = False
    bpy.ops.export_scene.gltf(
        filepath=str(out_glb),
        export_format="GLB",
        use_selection=True,
        export_yup=True,
        export_apply=True,
        export_tangents=True,
        export_materials="EXPORT",
        export_image_format=args.format,
        export_image_quality=args.quality,
        **options,
    )
    elapsed = round(time.monotonic() - t0, 3)

    cam_meta = extract_threejs_camera_meta(scene)
    result = {
        "ok": True,
        "format": args.format,
        "elapsed_sec": elapsed,
        "exported_meshes": len(export_objs),
        "out_glb": out_glb.name,
        "bytes": out_glb.stat().st_size,
        "camera_main": cam_meta,
    }
    if args.meta_out:
        Path(args.meta_out).parent.mkdir(parents=True, exist_ok=True)
        Path(args.meta_out).write_text(json.dumps(result, indent=2), encoding="utf-8")
    print("EXPORT_CLEAN_GLB=" + json.dumps(result))


if __name__ == "__main__":
    main()
