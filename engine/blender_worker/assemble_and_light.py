# SPDX-License-Identifier: GPL-3.0-or-later
#!/usr/bin/env python3
"""
Step 3-4: Unified Polygon-Aware Automated Scene Assembly, CC0 PBR/Model Instantiation & Physical Lighting.

ZERO hardcoded room XYZ coordinates. Reads ONLY `scene_spec.json` produced by Step 2.5 (`layout_solver.py`):
  - Builds watertight polygon or rectangular shell via `build_polygon_shell.py`
  - Instantiates parametric multi-room furniture & CC0 assets (>=0.70 connected-component guard) via `furniture_builders.py`
  - Configures Blender 5.3.0 Sky (`MULTIPLE_SCATTERING`, `aerosol_density`) + `Blackbody` narrow opening `AREA` lights
  - Clamps all Principled BSDF materials to [0, 1] via `blender53_compat.clamp_all_materials()`
"""

from __future__ import annotations

import argparse
import json
import math
import os
import sys
import time
from pathlib import Path

import bpy
from mathutils import Matrix, Vector

SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

import compat as b53  # noqa: E402
import build_shell as shell_builder  # noqa: E402
from import_3d_asset import import_asset
import furniture_builders as fb  # noqa: E402


def surface_material_from_spec(
    name: str,
    surf: dict,
    tex_root: Path | None,
    baked_tex_dir: Path | None = None,
) -> bpy.types.Material:
    kind = surf.get("material_kind", "white_plaster")
    chex = surf.get("color_hex", "#EAE6E0")
    tdir = (lambda sub: (tex_root / sub) if tex_root else None)

    if kind == "osb_wood":
        return fb.make_pbr_material(name, chex, tdir("Chipboard004"), "Chipboard004", tex_scale=0.65, tint_strength=0.10, roughness=0.72, normal_strength=0.55, normalize_albedo=False, baked_tex_dir=baked_tex_dir, max_tex_dim=1024)
    if kind in ("herringbone", "wood_parquet", "parquet"):
        mat = fb.make_pbr_material(name, chex, None, "", tex_scale=0.95, tint_strength=0.55, roughness=0.19, normal_strength=0.22, normalize_albedo=True, pattern_mode="herringbone", baked_tex_dir=baked_tex_dir, max_tex_dim=1024)
        bsdf = next((n for n in mat.node_tree.nodes if n.type == "BSDF_PRINCIPLED"), None)
        if bsdf is not None:
            coat = bsdf.inputs.get("Coat Weight")
            coat_r = bsdf.inputs.get("Coat Roughness")
            spec_l = bsdf.inputs.get("Specular IOR Level")
            if coat is not None:
                coat.default_value = 0.62
            if coat_r is not None:
                coat_r.default_value = 0.16
            if spec_l is not None:
                spec_l.default_value = 0.65
        return mat
    if kind in ("wood_plank", "wood_panel"):
        mat = fb.make_pbr_material(name, chex, None, "", tex_scale=0.85, tint_strength=0.60, roughness=0.28, normal_strength=0.28, normalize_albedo=True, pattern_mode="wood_plank", baked_tex_dir=baked_tex_dir, max_tex_dim=1024)
        bsdf = next((n for n in mat.node_tree.nodes if n.type == "BSDF_PRINCIPLED"), None)
        if bsdf is not None:
            if bsdf.inputs.get("Coat Weight") is not None:
                bsdf.inputs["Coat Weight"].default_value = 0.45
            if bsdf.inputs.get("Coat Roughness") is not None:
                bsdf.inputs["Coat Roughness"].default_value = 0.22
        return mat
    if kind in ("concrete", "tile"):
        return fb.make_pbr_material(name, chex, tdir("brushed_concrete_04"), "brushed_concrete_04", tex_scale=0.65, tint_strength=0.60, roughness=0.68, normal_strength=0.35, normalize_albedo=True, baked_tex_dir=baked_tex_dir, max_tex_dim=1024)
    if kind == "carpet":
        return fb.make_pbr_material(name, chex, tdir("cotton_jersey"), "cotton_jersey", tex_scale=0.80, tint_strength=0.75, roughness=0.92, normal_strength=0.25, normalize_albedo=True, baked_tex_dir=baked_tex_dir, max_tex_dim=512)
    # Physical white plaster albedo clamp <= 0.85 (#EAE6DF)
    safe_hex = "#EAE6DF" if chex.upper() == "#FFFFFF" else chex
    return fb.make_pbr_material(name, safe_hex, tdir("beige_wall_001"), "beige_wall_001", tex_scale=0.80, tint_strength=0.82, roughness=0.88, normal_strength=0.18, normalize_albedo=True, baked_tex_dir=baked_tex_dir, max_tex_dim=1024)


def setup_lighting_and_cameras(
    spec: dict,
    wall_meta: list[dict],
    light_coll: bpy.types.Collection,
    cam_coll: bpy.types.Collection,
) -> None:
    scene = bpy.context.scene
    b53.enforce_cpu_cycles(scene, samples=32, use_denoising=True, threads=8)
    b53.setup_world_sky(scene, name="World_Interior", aerosol_density=1.1, bg_strength=0.45)

    # Count daylight openings and compensate flux for deep recessed masonry window alcoves
    daylight_ops = []
    for wm in wall_meta:
        for op in wm["openings"]:
            if op.get("kind") in ("window", "balcony_door"):
                daylight_ops.append((wm, op))
    avg_wt = sum(wm["wt"] for wm, _ in daylight_ops) / max(1, len(daylight_ops)) if daylight_ops else 0.22
    recess_boost = 1.0 + max(0.0, avg_wt - 0.22) * 1.5
    area_energy = (135.0 * recess_boost) / max(1.0, math.sqrt(len(daylight_ops)))

    # Place narrow AREA fill lights strictly outside & narrower than each polygon wall opening
    light_idx = 0
    for wm in wall_meta:
        pa = wm["pa"]
        t_hat = wm["t_hat"]
        n_out = wm["n_out"]
        wt = wm["wt"]
        for op in wm["openings"]:
            u_mid = 0.5 * (op["u_min"] + op["u_max"])
            z_mid = 0.5 * (op["z_min"] + op["z_max"])
            op_w = max(0.3, op["u_max"] - op["u_min"])
            op_h = max(0.5, op["z_max"] - op["z_min"])

            ldata = bpy.data.lights.new(name=f"Window_Area_{light_idx}", type="AREA")
            ldata.shape = "RECTANGLE"
            ldata.size = op_w * 0.90
            ldata.size_y = op_h * 0.92
            ldata.energy = area_energy
            if bpy.app.version < (5, 0) and hasattr(ldata, "use_nodes"):
                ldata.use_nodes = True
            lnt = ldata.node_tree
            em = next(n for n in lnt.nodes if n.type == "EMISSION")
            bb = lnt.nodes.new("ShaderNodeBlackbody")
            bb.inputs["Temperature"].default_value = 5750.0
            lnt.links.new(bb.outputs["Color"], em.inputs["Color"])

            lobj = bpy.data.objects.new(f"Window_Area_{light_idx}", ldata)
            lobj.visible_camera = False
            pos_xy = pa + t_hat * u_mid + n_out * (wt + 0.08)
            lobj.location = (pos_xy.x, pos_xy.y, z_mid)
            dir_in = Vector((-n_out.x, -n_out.y, -0.26)).normalized()
            lobj.rotation_euler = dir_in.to_track_quat("-Z", "Y").to_euler()
            fb.link_to_collection(lobj, light_coll)
            light_idx += 1

    # Add warm directional SUN light streaming inward through the primary daylight opening
    if daylight_ops:
        prim_wm, prim_op = max(
            daylight_ops,
            key=lambda pair: (pair[1]["u_max"] - pair[1]["u_min"]) * (pair[1]["z_max"] - pair[1]["z_min"]),
        )
        n_out_p = prim_wm["n_out"]
        t_hat_p = prim_wm["t_hat"]
        sdata = bpy.data.lights.new(name="Window_Sun_Key", type="SUN")
        sdata.energy = 34.0
        sdata.angle = math.radians(6.5)
        if bpy.app.version < (5, 0) and hasattr(sdata, "use_nodes"):
            sdata.use_nodes = True
        snt = sdata.node_tree
        sem = next(n for n in snt.nodes if n.type == "EMISSION")
        sbb = snt.nodes.new("ShaderNodeBlackbody")
        sbb.inputs["Temperature"].default_value = 5400.0
        snt.links.new(sbb.outputs["Color"], sem.inputs["Color"])

        sobj = bpy.data.objects.new("Window_Sun_Key", sdata)
        sun_dir = Vector((
            -n_out_p.x - 0.14 * t_hat_p.x,
            -n_out_p.y - 0.14 * t_hat_p.y,
            -0.52,
        )).normalized()
        sobj.rotation_euler = sun_dir.to_track_quat("-Z", "Y").to_euler()
        sobj.location = (0.0, 0.0, 4.0)
        fb.link_to_collection(sobj, light_coll)

    bounds = spec["room_layout"]["bounds"]
    span_x = float(bounds["x_max"]) - float(bounds["x_min"])
    span_y = float(bounds["y_max"]) - float(bounds["y_min"])
    room_cx = 0.5 * (bounds["x_min"] + bounds["x_max"])
    room_cy = 0.5 * (bounds["y_min"] + bounds["y_max"])
    z_ceil = float(bounds["z_max"]) - 0.18

    if max(span_x, span_y) > 5.5:
        # Multi-zone rooms (e.g. hotel suite with entryway/corridor): place two soft ceiling downlight banks along the major axis
        offsets = [(-0.26 * span_x, 0.0), (0.24 * span_x, 0.0)] if span_x >= span_y else [(0.0, -0.26 * span_y), (0.0, 0.24 * span_y)]
        for idx_f, (ox, oy) in enumerate(offsets):
            bdata = bpy.data.lights.new(name=f"Interior_Soft_Fill_{idx_f}", type="AREA")
            bdata.shape = "RECTANGLE"
            bdata.size = min(1.8, max(0.9, min(span_x, span_y) * 0.42))
            bdata.size_y = min(1.8, max(0.9, min(span_x, span_y) * 0.42))
            bdata.energy = 42.0
            bdata.color = (1.0, 0.96, 0.91)
            bobj = bpy.data.objects.new(f"Interior_Soft_Fill_{idx_f}", bdata)
            bobj.visible_camera = False
            bobj.location = (room_cx + ox, room_cy + oy, z_ceil)
            bobj.rotation_euler = (0.0, 0.0, 0.0)
            fb.link_to_collection(bobj, light_coll)
    else:
        bdata = bpy.data.lights.new(name="Interior_Soft_Fill", type="AREA")
        bdata.shape = "RECTANGLE"
        bdata.size = min(2.2, max(1.0, span_x * 0.48))
        bdata.size_y = min(2.2, max(1.0, span_y * 0.48))
        bdata.energy = 16.0
        bdata.color = (1.0, 0.96, 0.92)
        bobj = bpy.data.objects.new("Interior_Soft_Fill", bdata)
        bobj.visible_camera = False
        bobj.location = (room_cx, room_cy, z_ceil)
        bobj.rotation_euler = (0.0, 0.0, 0.0)
        fb.link_to_collection(bobj, light_coll)

    cam_cfg = spec["camera"]
    cam_data = bpy.data.cameras.new("Camera_Main")
    cam_data.sensor_fit = "HORIZONTAL"
    cam_data.sensor_width = float(cam_cfg.get("sensor_width_mm", 36.0))
    iw0 = max(1, int(cam_cfg["image_width"]))
    ih0 = max(1, int(cam_cfg["image_height"]))
    cam_data.sensor_height = cam_data.sensor_width * (ih0 / float(iw0))
    cam_data.lens = float(cam_cfg["lens_mm_36"])
    cam_data.clip_start = 0.05
    cam_data.clip_end = 100.0
    cam_obj = bpy.data.objects.new("Camera_Main", cam_data)
    cam_obj.matrix_world = Matrix(cam_cfg["matrix_world"])
    fb.link_to_collection(cam_obj, cam_coll)
    scene.camera = cam_obj

    for k, c in spec.get("all_cameras", {}).items():
        cname = c.get("name", k)
        if cname == "Camera_Main" or cname in bpy.data.objects:
            continue
        cd = bpy.data.cameras.new(cname)
        cd.sensor_fit = "HORIZONTAL"
        cd.sensor_width = float(c.get("sensor_width_mm", 36.0))
        iw_k = max(1, int(c.get("image_width", iw0)))
        ih_k = max(1, int(c.get("image_height", ih0)))
        cd.sensor_height = cd.sensor_width * (ih_k / float(iw_k))
        cd.lens = float(c["lens_mm_36"])
        cd.clip_start = 0.05
        cd.clip_end = 100.0
        co = bpy.data.objects.new(cname, cd)
        co.matrix_world = Matrix(c["matrix_world"])
        fb.link_to_collection(co, cam_coll)

    scene.render.resolution_x = int(cam_cfg["image_width"])
    scene.render.resolution_y = int(cam_cfg["image_height"])
    scene.render.resolution_percentage = 100
    b53.setup_agx_color_management(scene, exposure=-0.08, look="AgX - Medium High Contrast")


def main() -> None:
    argv = sys.argv[sys.argv.index("--") + 1 :] if "--" in sys.argv else []
    ap = argparse.ArgumentParser(description="Assemble polygon/rectangular room + multi-room furniture + physical lights.")
    ap.add_argument("--scene-spec", required=True)
    ap.add_argument("--out-blend", required=True)
    ap.add_argument(
        "--asset-dir",
        default=os.environ.get("INTERIOR_ASSET_DIR", str(Path.home() / ".cache/interior-room-builder/cc0_assets")),
        help="Optional directory with cached CC0 PBR textures & polyhaven_models/",
    )
    args = ap.parse_args(argv)

    t0 = time.monotonic()
    spec = json.loads(Path(args.scene_spec).read_text(encoding="utf-8"))
    tex_root = Path(args.asset_dir).expanduser()
    if not tex_root.is_dir():
        tex_root = None

    bpy.ops.wm.read_factory_settings(use_empty=True)
    scene = bpy.context.scene
    scene.unit_settings.system = "METRIC"
    scene.unit_settings.scale_length = 1.0

    shell_coll = shell_builder.get_or_create_collection("01_Shell")
    furn_coll = shell_builder.get_or_create_collection("02_Furniture")
    light_coll = shell_builder.get_or_create_collection("03_Lights")
    cam_coll = shell_builder.get_or_create_collection("04_Cameras")

    out_path = Path(args.out_blend)
    baked_tex_dir = out_path.parent / "baked_textures"

    layout = dict(spec["room_layout"])
    poly_xy = shell_builder._ensure_ccw_poly(layout)
    surfaces = spec.get("surfaces", {})
    wf_spec = surfaces.get("window_frame", {})
    if "recess_m" in wf_spec and "window_recess_m" not in layout:
        try:
            layout["window_recess_m"] = float(wf_spec["recess_m"])
        except (TypeError, ValueError):
            pass
    default_wall_surf = surfaces.get("wall_0") or surfaces.get("wall_north") or {"material_kind": "white_plaster", "color_hex": "#EAE6DF"}

    wall_mats = [
        surface_material_from_spec(f"Mat_Wall_{wi}", surfaces.get(f"wall_{wi}", default_wall_surf), tex_root, baked_tex_dir=baked_tex_dir)
        for wi in range(len(poly_xy))
    ]
    mat_floor = surface_material_from_spec("Mat_Floor", surfaces.get("floor", {"material_kind": "concrete", "color_hex": "#C5C5BE"}), tex_root, baked_tex_dir=baked_tex_dir)
    mat_ceil = surface_material_from_spec("Mat_Ceiling", surfaces.get("ceiling", {"material_kind": "white_plaster", "color_hex": "#EAE6DF"}), tex_root, baked_tex_dir=baked_tex_dir)
    wood_dir = (tex_root / "fine_grained_wood") if tex_root else None
    wf_hex = surfaces.get("window_frame", {}).get("frame_color_hex", "#A87948")
    wf_lin = sum(fb.hex_to_linear_rgb(wf_hex)) / 3.0
    mat_frame = fb.make_pbr_material(
        "Mat_Opening_Frame",
        "#F0EEE9" if wf_lin > 0.72 else wf_hex,
        None if wf_lin > 0.72 else wood_dir,
        "" if wf_lin > 0.72 else "fine_grained_wood",
        tex_scale=1.5,
        tint_strength=0.65,
        roughness=0.42 if wf_lin > 0.72 else 0.50,
        baked_tex_dir=baked_tex_dir,
        max_tex_dim=512,
    )
    mat_ext = fb.make_pbr_material("Mat_Exterior_Balcony", "#E2DFD7", None, "", roughness=0.75)
    mat_backdrop = fb.make_pbr_material(
        "Mat_Window_Backdrop",
        "#DCE8F2",
        None,
        "",
        tex_scale=1.0,
        roughness=0.95,
        pattern_mode="window_scenery",
        baked_tex_dir=baked_tex_dir,
        max_tex_dim=512,
    )
    nt_bg = mat_backdrop.node_tree
    bsdf_bg = next((n for n in nt_bg.nodes if n.type == "BSDF_PRINCIPLED"), None)
    tex_bg = next((n for n in nt_bg.nodes if n.type == "TEX_IMAGE"), None)
    if bsdf_bg is not None:
        # Unlink Base Color so 28-energy outdoor Sun/Sky doesn't blow out diffuse to pure white;
        # drive window view cleanly via Emission Texture (exports as glTF emissiveTexture too!)
        bc_in = bsdf_bg.inputs.get("Base Color")
        if bc_in is not None:
            for lk in list(bc_in.links):
                nt_bg.links.remove(lk)
            bc_in.default_value = (0.02, 0.02, 0.02, 1.0)
        em_c = bsdf_bg.inputs.get("Emission Color")
        em_s = bsdf_bg.inputs.get("Emission Strength")
        if em_c is not None and tex_bg is not None:
            nt_bg.links.new(tex_bg.outputs["Color"], em_c)
        if em_s is not None:
            em_s.default_value = 3.15
        spec_bg = bsdf_bg.inputs.get("Specular IOR Level")
        if spec_bg is not None:
            spec_bg.default_value = 0.0
    floor_surf = surfaces.get("floor", {})
    if floor_surf.get("material_kind") in ("herringbone", "wood_parquet", "parquet", "wood_plank"):
        mat_sill = fb.make_pbr_material("Mat_Window_Sill", floor_surf.get("color_hex", "#C6965C"), wood_dir, "fine_grained_wood", tex_scale=1.2, tint_strength=0.45, roughness=0.38, baked_tex_dir=baked_tex_dir, max_tex_dim=512)
    else:
        mat_sill = mat_frame

    wall_meta = shell_builder.build_polygon_shell_objects(
        layout,
        shell_coll,
        wall_mats=wall_mats,
        mat_floor=mat_floor,
        mat_ceil=mat_ceil,
        mat_frame=mat_frame,
        mat_ext=mat_ext,
        mat_backdrop=mat_backdrop,
        mat_sill=mat_sill,
    )

    hb_walls = {
        it.get("snapped_wall")
        for it in spec.get("furniture", [])
        if it.get("category") == "headboard" and it.get("snapped_wall")
    }
    built_objs: dict[str, tuple[dict, bpy.types.Object]] = {}
    for item in spec.get("furniture", []):
        if item.get("category") == "bed" and item.get("snapped_wall") in hb_walls:
            item = dict(item, _suppress_bed_headboard=True)
        if item.get("asset_path"):
            obj = import_asset(item, furn_coll, Path(args.scene_spec).parent)
        else:
            obj = fb.build_furniture_item(item, furn_coll, tex_root=tex_root, baked_tex_dir=baked_tex_dir)
        px, py, pz = item["position_world_m"]
        obj.rotation_mode = "XYZ"
        obj.location = (px, py, pz)
        obj.rotation_euler = (0.0, 0.0, math.radians(float(item["yaw_deg"])))
        built_objs[item["id"]] = (item, obj)

    # Seat surface-mounted children flush onto real imported AI parent meshes (e.g. throw pillows on Meshy sofas)
    bpy.context.view_layer.update()
    for item_id, (item, obj) in built_objs.items():
        if item.get("support_type") not in ("surface", "bed_top"):
            continue
        par_id = item.get("support_target_id")
        if not par_id or par_id not in built_objs:
            continue
        par_item, par_obj = built_objs[par_id]
        if not par_item.get("asset_path"):
            continue
        par_inv = par_obj.matrix_world.inverted()
        par_z_top = par_item["position_world_m"][2] + float(par_item["dims_local_m"][2]) + 0.05
        # Probe a small 3x3 cluster around child XY to find true support surface height
        hits_z = []
        px, py, _ = obj.location
        for ox in (-0.06, 0.0, 0.06):
            for oy in (-0.06, 0.0, 0.06):
                ro_w = Vector((px + ox, py + oy, par_z_top))
                rd_w = Vector((0.0, 0.0, -1.0))
                ro_l = par_inv @ ro_w
                rd_l = (par_inv.to_3x3() @ rd_w).normalized()
                hit, loc_l, _, _ = par_obj.ray_cast(ro_l, rd_l, distance=2.0)
                if hit:
                    loc_w = par_obj.matrix_world @ loc_l
                    hits_z.append(float(loc_w.z))
        if hits_z:
            # Ground child min_z directly onto the real parent mesh surface (slight 5mm nestle for soft cushions)
            surface_z = sorted(hits_z)[len(hits_z) // 2]
            pts_w = [obj.matrix_world @ v.co for v in obj.data.vertices]
            cur_min_z = min(p.z for p in pts_w) if pts_w else float(obj.location.z)
            nestle = 0.008 if item.get("category") == "pillow_set" else 0.0
            obj.location.z += (surface_z - nestle) - cur_min_z

    setup_lighting_and_cameras(spec, wall_meta, light_coll, cam_coll)
    b53.clamp_all_materials()

    out_path.parent.mkdir(parents=True, exist_ok=True)
    bpy.ops.wm.save_as_mainfile(filepath=str(out_path))

    tris = sum(len(o.data.polygons) for o in scene.objects if o.type == "MESH")
    print(json.dumps({
        "ok": True,
        "elapsed_s": round(time.monotonic() - t0, 3),
        "mesh_objects": len([o for o in scene.objects if o.type == "MESH"]),
        "total_polygons": tris,
        "wall_segments": len(wall_meta),
        "out_blend": str(out_path),
    }, indent=2))


if __name__ == "__main__":
    main()
