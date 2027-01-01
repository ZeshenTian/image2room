# SPDX-License-Identifier: GPL-3.0-or-later
#!/usr/bin/env python3
"""Step 5: CPU Cycles UV1 Lightmap Baking (smart_project 1.1519 rad + EXTEND + Compositor OIDN + L_max=4.0)."""

from __future__ import annotations

import argparse
import json
import math
import struct
import sys
import time
import zlib
from pathlib import Path

import bpy
import gpu
import numpy as np

SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

import compat as b53  # noqa: E402


def audit_uv_layers(meshes: list[bpy.types.Object]) -> dict:
    stats = {}
    for idx in range(2):
        tris = 0
        collapsed = 0
        area_sum = 0.0
        for obj in meshes:
            me = obj.data
            me.calc_loop_triangles()
            if idx >= len(me.uv_layers):
                collapsed += len(me.loop_triangles)
                tris += len(me.loop_triangles)
                continue
            uvd = me.uv_layers[idx].data
            for tri in me.loop_triangles:
                tris += 1
                u0 = uvd[tri.loops[0]].uv
                u1 = uvd[tri.loops[1]].uv
                u2 = uvd[tri.loops[2]].uv
                area2 = abs((u1.x - u0.x) * (u2.y - u0.y) - (u2.x - u0.x) * (u1.y - u0.y))
                if area2 < 1e-10:
                    collapsed += 1
                area_sum += 0.5 * area2
        stats[f"UV{idx}"] = {
            "triangles": tris,
            "collapsed": collapsed,
            "collapsed_pct": round(100.0 * collapsed / tris if tris else 0.0, 4),
            "atlas_area_ratio": round(area_sum, 4),
        }
    return stats


def setup_bake_materials(meshes: list[bpy.types.Object], target_img: bpy.types.Image) -> list[dict]:
    used_mats = []
    seen = set()
    for obj in meshes:
        for slot in obj.material_slots:
            mat = slot.material
            if mat and mat.name not in seen:
                seen.add(mat.name)
                used_mats.append(mat)

    saved_state = []
    for mat in used_mats:
        if bpy.app.version < (5, 0) and hasattr(mat, "use_nodes") and not mat.use_nodes:
            mat.use_nodes = True
        nt = mat.node_tree
        nodes = nt.nodes
        links = nt.links
        for n in nodes:
            n.select = False

        bsdf = next((n for n in nodes if n.type == "BSDF_PRINCIPLED"), None)
        mat_rec = {
            "mat": mat,
            "temp_nodes": [],
            "removed_links": [],
            "metallic_val": None,
            "orig_surf_link": None,
        }

        if bsdf is not None:
            met_in = bsdf.inputs.get("Metallic")
            if met_in is not None:
                mat_rec["metallic_val"] = float(met_in.default_value)
                if met_in.is_linked:
                    for lk in list(met_in.links):
                        mat_rec["removed_links"].append((lk.from_socket, lk.to_socket))
                        links.remove(lk)
                met_in.default_value = 0.0
        else:
            out_node = next((n for n in nodes if n.type == "OUTPUT_MATERIAL"), None)
            if out_node is not None and out_node.inputs["Surface"].is_linked:
                lk = out_node.inputs["Surface"].links[0]
                mat_rec["orig_surf_link"] = (lk.from_socket, lk.to_socket)
                links.remove(lk)
                diff = nodes.new("ShaderNodeBsdfDiffuse")
                diff.inputs["Color"].default_value = (1.0, 1.0, 1.0, 1.0)
                links.new(diff.outputs["BSDF"], out_node.inputs["Surface"])
                mat_rec["temp_nodes"].append(diff)

        tex = nodes.new("ShaderNodeTexImage")
        tex.name = "__IRB_BAKE_TARGET__"
        tex.image = target_img
        tex.select = True
        nodes.active = tex
        mat_rec["temp_nodes"].append(tex)
        saved_state.append(mat_rec)

    return saved_state


def restore_materials(saved_state: list[dict]) -> None:
    for rec in saved_state:
        mat = rec["mat"]
        nt = mat.node_tree
        nodes = nt.nodes
        links = nt.links

        if rec["orig_surf_link"] is not None:
            out_node = next((n for n in nodes if n.type == "OUTPUT_MATERIAL"), None)
            if out_node is not None:
                for lk in list(out_node.inputs["Surface"].links):
                    links.remove(lk)
                links.new(rec["orig_surf_link"][0], rec["orig_surf_link"][1])

        bsdf = next((n for n in nodes if n.type == "BSDF_PRINCIPLED"), None)
        if bsdf is not None and rec["metallic_val"] is not None:
            met_in = bsdf.inputs.get("Metallic")
            if met_in is not None:
                met_in.default_value = rec["metallic_val"]
                for f_sock, t_sock in rec["removed_links"]:
                    links.new(f_sock, t_sock)

        for tn in rec["temp_nodes"]:
            if tn.name in nodes:
                nodes.remove(tn)


def linear_to_srgb(x: np.ndarray) -> np.ndarray:
    x = np.clip(x, 0.0, 1.0)
    return np.where(x <= 0.0031308, x * 12.92, 1.055 * np.power(x, 1.0 / 2.4) - 0.055)


def write_png_rgb_u8(path: Path, rgb_u8: np.ndarray) -> None:
    h, w, _ = rgb_u8.shape
    raw_rows = b"".join(b"\x00" + rgb_u8[y].tobytes() for y in range(h))
    compressed = zlib.compress(raw_rows, level=6)

    def chunk(tag: bytes, data: bytes) -> bytes:
        return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF)

    ihdr = struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0)
    png = b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", ihdr) + chunk(b"IDAT", compressed) + chunk(b"IEND", b"")
    path.write_bytes(png)


def export_lightmap_variants(
    scene: bpy.types.Scene,
    denoised_exr: Path,
    exposure: float,
    l_max: float,
    out_webp: Path,
    out_linear_png: Path,
    out_srgb_png: Path,
) -> dict:
    img = bpy.data.images.load(str(denoised_exr), check_existing=False)
    w, h = img.size[0], img.size[1]
    arr = np.empty(w * h * 4, dtype=np.float32)
    img.pixels.foreach_get(arr)
    bpy.data.images.remove(img)
    arr_bu = arr.reshape((h, w, 4))

    scale = math.pow(2.0, exposure) / max(l_max, 1e-4)
    lin_bu = np.clip(arr_bu[:, :, :3] * scale, 0.0, 1.0)
    lin_td = lin_bu[::-1, :, :]
    srgb_td = linear_to_srgb(lin_td)

    lin_u8 = np.clip(np.round(lin_td * 255.0), 0, 255).astype(np.uint8)
    srgb_u8 = np.clip(np.round(srgb_td * 255.0), 0, 255).astype(np.uint8)

    write_png_rgb_u8(out_srgb_png, srgb_u8)
    write_png_rgb_u8(out_linear_png, lin_u8)

    tmp = bpy.data.images.new("__IRB_WebpTmp__", width=w, height=h, alpha=False, float_buffer=True)
    buf = np.ones((h, w, 4), dtype=np.float32)
    buf[:, :, :3] = lin_bu
    tmp.pixels.foreach_set(buf.ravel())

    orig_fmt = scene.render.image_settings.file_format
    orig_cm = scene.render.image_settings.color_mode
    orig_q = scene.render.image_settings.quality
    orig_vt = scene.view_settings.view_transform
    orig_look = scene.view_settings.look
    orig_exp = scene.view_settings.exposure
    orig_gam = scene.view_settings.gamma
    orig_wb = getattr(scene.view_settings, "use_white_balance", False)
    try:
        scene.render.image_settings.file_format = "WEBP"
        scene.render.image_settings.color_mode = "RGB"
        scene.render.image_settings.quality = 90
        scene.view_settings.view_transform = "Standard"
        scene.view_settings.look = "None"
        scene.view_settings.exposure = 0.0
        scene.view_settings.gamma = 1.0
        if hasattr(scene.view_settings, "use_white_balance"):
            scene.view_settings.use_white_balance = False
        tmp.save_render(str(out_webp), scene=scene)
    finally:
        scene.render.image_settings.file_format = orig_fmt
        scene.render.image_settings.color_mode = orig_cm
        scene.render.image_settings.quality = orig_q
        scene.view_settings.view_transform = orig_vt
        scene.view_settings.look = orig_look
        scene.view_settings.exposure = orig_exp
        scene.view_settings.gamma = orig_gam
        if hasattr(scene.view_settings, "use_white_balance"):
            scene.view_settings.use_white_balance = orig_wb
        bpy.data.images.remove(tmp)

    nz = lin_td[lin_td.max(axis=2) > 0.002]
    return {
        "l_max": l_max,
        "exposure": round(exposure, 4),
        "recommended_lightmap_intensity": l_max,
        "nz_linear_p50": round(float(np.median(nz)), 5) if nz.size else 0.0,
        "srgb_p50_u8": int(np.median(srgb_u8)),
        "clipped_pct": round(float((arr_bu[:, :, :3] * scale > 1.0).mean() * 100.0), 3),
        "webp_bytes": out_webp.stat().st_size,
    }


def main() -> None:
    argv = sys.argv[sys.argv.index("--") + 1 :] if "--" in sys.argv else []
    ap = argparse.ArgumentParser(description="CPU Cycles UV1 lightmap bake + Blender 5.3 Compositor OIDN.")
    ap.add_argument("--blend", required=True)
    ap.add_argument("--tag", required=True)
    ap.add_argument("--res", type=int, default=1024)
    ap.add_argument("--samples", type=int, default=64)
    ap.add_argument("--l-max", type=float, default=4.0)
    ap.add_argument("--out-dir", required=True)
    ap.add_argument("--save-blend", default=None)
    ap.add_argument("--keep-exr", action="store_true")
    args = ap.parse_args(argv)

    t_total_0 = time.monotonic()
    bpy.ops.wm.open_mainfile(filepath=args.blend)
    scene = bpy.context.scene
    b53.enforce_cpu_cycles(scene, samples=args.samples, use_denoising=False, threads=8)
    try:
        gpu.init()
    except Exception:
        pass

    meshes = [o for o in scene.objects if o.type == "MESH" and not o.hide_render]
    if args.tag == "evening":
        for light in bpy.data.lights:
            if light.type == "SUN" or light.name.startswith("Window_"):
                light.energy *= 0.03
            elif light.type == "POINT":
                light.energy = max(light.energy, 30.0)
            elif light.type == "AREA":
                light.color = (1.0, 0.52, 0.22)
                light.energy = max(light.energy * 3.5, 28.0)
        for node in scene.world.node_tree.nodes:
            if node.type == "BACKGROUND":
                node.inputs["Strength"].default_value *= 0.08
    t_uv0 = time.monotonic()
    if args.tag != "evening" or any(not obj.data.uv_layers.get("UV1") for obj in meshes):
        b53.smart_project_uv1_per_object(meshes, angle_limit_rad=1.1519, island_margin=0.008, pack_margin=0.003)
    t_uv = time.monotonic() - t_uv0
    uv_audit = audit_uv_layers(meshes)
    # One lightmap covers all meshes. An area above one full atlas proves
    # the UVs cannot fit without overlap (allow for rounding tiny repairs).
    if not 0 < uv_audit["UV1"]["atlas_area_ratio"] <= 1.001:
        raise RuntimeError(f"Invalid shared UV1 lightmap area: {uv_audit['UV1']}")

    bake_img = bpy.data.images.new(
        f"Lightmap_{args.tag}_{args.res}_{args.samples}",
        width=args.res,
        height=args.res,
        alpha=False,
        float_buffer=True,
    )
    saved_mats = setup_bake_materials(meshes, bake_img)

    bake_margin = 6 if args.res <= 1024 else 12
    bpy.ops.object.select_all(action="DESELECT")
    for obj in meshes:
        obj.select_set(True)
    bpy.context.view_layer.objects.active = meshes[0]

    t_bake0 = time.monotonic()
    bpy.ops.object.bake(
        type="DIFFUSE",
        pass_filter={"DIRECT", "INDIRECT"},
        uv_layer="UV1",
        margin=bake_margin,
        margin_type="EXTEND",
        use_clear=True,
    )
    t_bake = time.monotonic() - t_bake0

    out_dir = Path(args.out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    exr_path = out_dir / f"lightmap_{args.tag}_{args.res}_{args.samples}_oidn.exr"

    t_oidn0 = time.monotonic()
    b53.run_compositor_oidn(scene, bake_img, exr_path)
    t_oidn = time.monotonic() - t_oidn0

    webp_path = out_dir / f"lightmap_{args.tag}_{args.res}_{args.samples}.webp"
    srgb_png = out_dir / f"lightmap_{args.tag}_{args.res}_{args.samples}_srgb.png"
    lin_png = out_dir / f"lightmap_{args.tag}_{args.res}_{args.samples}_linear.png"
    lm_stats = export_lightmap_variants(
        scene, exr_path, float(scene.view_settings.exposure), args.l_max, webp_path, lin_png, srgb_png
    )

    restore_materials(saved_mats)
    bpy.data.images.remove(bake_img)

    if args.save_blend:
        for obj in meshes:
            obj.data.uv_layers[0].active_render = True
            obj.data.uv_layers[0].active = True
        b53.clamp_all_materials()
        Path(args.save_blend).parent.mkdir(parents=True, exist_ok=True)
        bpy.ops.wm.save_as_mainfile(filepath=args.save_blend)

    if not args.keep_exr and exr_path.exists():
        exr_path.unlink()

    res = {
        "tag": args.tag,
        "res": args.res,
        "samples": args.samples,
        "bake_margin_px": bake_margin,
        "uv_prep_sec": round(t_uv, 3),
        "cycles_bake_sec": round(t_bake, 3),
        "compositor_oidn_sec": round(t_oidn, 3),
        "total_sec": round(time.monotonic() - t_total_0, 3),
        "uv_audit": uv_audit,
        "lightmap_stats": lm_stats,
        "webp_path": str(webp_path),
        "srgb_png": str(srgb_png),
        "linear_png": str(lin_png),
    }
    print("BAKE_RESULT=" + json.dumps(res))


if __name__ == "__main__":
    main()
