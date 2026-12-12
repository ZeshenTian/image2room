# SPDX-License-Identifier: GPL-3.0-or-later
#!/usr/bin/env python3
"""
Blender 5.3.0 Compatibility Shim for Interior Room Builder.
Centralizes all verified Blender 5.3.0 RNA / headless CPU Cycles / Compositor / UV / GLTF rules
so scripts never scatter legacy 4.x patterns.
"""

from __future__ import annotations

import math
from pathlib import Path
from typing import Iterable

import bpy


def enforce_cpu_cycles(
    scene: bpy.types.Scene,
    samples: int = 32,
    use_denoising: bool = True,
    threads: int = 8,
) -> None:
    """Enforce CPU Cycles (headless Metal Cycles hangs on Apple Silicon Blender 5.3.0)."""
    scene.render.engine = "CYCLES"
    scene.cycles.device = "CPU"
    scene.cycles.use_denoising = use_denoising
    scene.cycles.denoiser = "OPENIMAGEDENOISE"
    scene.cycles.denoising_use_gpu = False
    scene.cycles.samples = samples
    scene.render.threads_mode = "FIXED"
    scene.render.threads = threads
    scene.render.bake.margin_type = "EXTEND"


def setup_world_sky(
    scene: bpy.types.Scene,
    name: str = "World_Interior",
    sky_type: str = "MULTIPLE_SCATTERING",
    sun_elevation_deg: float = 34.0,
    sun_rotation_deg: float = 215.0,
    aerosol_density: float = 0.75,
    bg_strength: float = 0.95,
) -> bpy.types.World:
    """
    Create Blender 5.3.0 physical Sky world.
    Uses MULTIPLE_SCATTERING (NISHITA removed in 5.3) and aerosol_density (dust_density removed).
    """
    world = bpy.data.worlds.new(name)
    scene.world = world
    if bpy.app.version < (5, 0) and hasattr(world, "use_nodes"):
        world.use_nodes = True
    nt = world.node_tree
    nt.nodes.clear()
    out = nt.nodes.new("ShaderNodeOutputWorld")
    bg = nt.nodes.new("ShaderNodeBackground")
    bg.inputs["Strength"].default_value = bg_strength
    sky = nt.nodes.new("ShaderNodeTexSky")
    try:
        sky.sky_type = sky_type
    except TypeError:
        sky.sky_type = "NISHITA"
    sky.sun_disc = False
    sky.sun_elevation = math.radians(sun_elevation_deg)
    sky.sun_rotation = math.radians(sun_rotation_deg)
    if hasattr(sky, "aerosol_density"):
        sky.aerosol_density = aerosol_density

    # Blend lower-hemisphere rays into soft warm daylight exterior haze so windows never show a stark dark-blue split
    tc = nt.nodes.new("ShaderNodeTexCoord")
    sep = nt.nodes.new("ShaderNodeSeparateXYZ")
    mr = nt.nodes.new("ShaderNodeMapRange")
    mr.inputs["From Min"].default_value = -0.06
    mr.inputs["From Max"].default_value = 0.24
    mix = nt.nodes.new("ShaderNodeMix")
    mix.data_type = "RGBA"
    sock_a = next(s for s in mix.inputs if s.name == "A" and s.type == "RGBA")
    sock_b = next(s for s in mix.inputs if s.name == "B" and s.type == "RGBA")
    sock_res = next(s for s in mix.outputs if s.name == "Result" and s.type == "RGBA")
    sock_a.default_value = (0.85, 0.80, 0.72, 1.0)
    nt.links.new(tc.outputs["Generated"], sep.inputs["Vector"])
    nt.links.new(sep.outputs["Z"], mr.inputs["Value"])
    nt.links.new(mr.outputs["Result"], mix.inputs["Factor"])
    nt.links.new(sky.outputs["Color"], sock_b)
    nt.links.new(sock_res, bg.inputs["Color"])
    nt.links.new(bg.outputs["Background"], out.inputs["Surface"])
    return world


def setup_agx_color_management(
    scene: bpy.types.Scene,
    exposure: float = 0.45,
    use_white_balance: bool = False,
    white_balance_temperature: float = 6500.0,
    look: str = "AgX - Medium High Contrast",
) -> None:
    """Configure AgX color management. Note: white_balance_temperature > 6500K warms the scene."""
    scene.view_settings.view_transform = "AgX"
    scene.view_settings.look = look
    scene.view_settings.exposure = exposure
    scene.view_settings.gamma = 1.0
    if hasattr(scene.view_settings, "use_white_balance"):
        scene.view_settings.use_white_balance = use_white_balance
        if use_white_balance and hasattr(scene.view_settings, "white_balance_temperature"):
            scene.view_settings.white_balance_temperature = white_balance_temperature


def run_compositor_oidn(scene: bpy.types.Scene, raw_img: bpy.types.Image, out_exr_path: Path) -> None:
    """
    Run Blender 5.3.0 CompositorNodeDenoise (OIDN) via Scene.compositing_node_group.
    Replaces removed Blender 4.x scene.node_tree / CompositorNodeComposite API.
    """
    orig_res_x = scene.render.resolution_x
    orig_res_y = scene.render.resolution_y
    orig_pct = scene.render.resolution_percentage
    orig_comp = scene.render.use_compositing
    orig_seq = scene.render.use_sequencer
    orig_fmt = scene.render.image_settings.file_format
    orig_depth = scene.render.image_settings.color_depth
    orig_fp = scene.render.filepath
    modern = hasattr(scene, "compositing_node_group")
    orig_ng = scene.compositing_node_group if modern else None
    orig_nodes = getattr(scene, "use_nodes", False)
    orig_vl_use = [vl.use for vl in scene.view_layers]

    ng_name = "__IRB_CompDenoise__"
    try:
        scene.render.resolution_x = raw_img.size[0]
        scene.render.resolution_y = raw_img.size[1]
        scene.render.resolution_percentage = 100
        scene.render.use_compositing = True
        scene.render.use_sequencer = False
        for vl in scene.view_layers:
            vl.use = False

        if modern:
            ng = bpy.data.node_groups.new(ng_name, "CompositorNodeTree")
            scene.compositing_node_group = ng
            ng.interface.new_socket("Image", in_out="OUTPUT", socket_type="NodeSocketColor")
        else:
            scene.use_nodes = True
            ng = scene.node_tree

        n_img = ng.nodes.new("CompositorNodeImage")
        n_img.image = raw_img
        n_den = ng.nodes.new("CompositorNodeDenoise")
        if n_den.inputs.get("HDR"):
            n_den.inputs["HDR"].default_value = True
        if n_den.inputs.get("Prefilter"):
            n_den.inputs["Prefilter"].default_value = "Accurate"
        n_out = ng.nodes.new("NodeGroupOutput" if modern else "CompositorNodeComposite")

        ng.links.new(n_img.outputs["Image"], n_den.inputs["Image"])
        ng.links.new(n_den.outputs["Image"], n_out.inputs["Image"])

        scene.render.image_settings.file_format = "OPEN_EXR"
        scene.render.image_settings.color_depth = "32"
        out_exr_path.parent.mkdir(parents=True, exist_ok=True)
        scene.render.filepath = str(out_exr_path)
        bpy.ops.render.render(write_still=True)
    finally:
        scene.render.resolution_x = orig_res_x
        scene.render.resolution_y = orig_res_y
        scene.render.resolution_percentage = orig_pct
        scene.render.use_compositing = orig_comp
        scene.render.use_sequencer = orig_seq
        scene.render.image_settings.file_format = orig_fmt
        scene.render.image_settings.color_depth = orig_depth
        scene.render.filepath = orig_fp
        if modern:
            scene.compositing_node_group = orig_ng
        else:
            for node in (n_img, n_den, n_out):
                ng.nodes.remove(node)
            scene.use_nodes = orig_nodes
        for vl, u in zip(scene.view_layers, orig_vl_use):
            vl.use = u
        if ng_name in bpy.data.node_groups:
            bpy.data.node_groups.remove(bpy.data.node_groups[ng_name])


def smart_project_uv1_per_object(
    meshes: Iterable[bpy.types.Object],
    angle_limit_rad: float = 1.1519,
    island_margin: float = 0.015,
    pack_margin: float = 0.008,
) -> None:
    """
    Create UV1 per-object via smart_project(angle_limit in RADIANS),
    then globally equalize texel scale and pack islands into [0, 1].
    Keeps UV0 active_render=True.
    """
    mesh_list = [o for o in meshes if o.type == "MESH" and len(o.data.polygons) > 0]
    if not mesh_list:
        return

    for obj in mesh_list:
        for mod in list(obj.modifiers):
            if mod.type == "SUBSURF":
                bpy.context.view_layer.objects.active = obj
                bpy.ops.object.modifier_apply(modifier=mod.name)

        if len(obj.data.uv_layers) == 0:
            obj.data.uv_layers.new(name="UVMap")
        obj.data.uv_layers[0].active_render = True

        for uv in list(obj.data.uv_layers)[1:]:
            obj.data.uv_layers.remove(uv)
        uv0 = obj.data.uv_layers[0]
        uv1 = obj.data.uv_layers.new(name="UV1")
        obj.data.uv_layers.active = uv1

        # High-poly organic imported meshes (>1000 polys) already have clean non-overlapping UV0 charts;
        # copying UV0 -> UV1 avoids shattering them into thousands of sub-pixel smart_project islands.
        copied_uv0 = False
        if len(obj.data.polygons) > 1000 and len(uv0.data) > 0:
            us = [float(d.uv.x) for d in uv0.data]
            vs = [float(d.uv.y) for d in uv0.data]
            if min(us) >= -0.05 and max(us) <= 1.05 and min(vs) >= -0.05 and max(vs) <= 1.05:
                for dst, src in zip(uv1.data, uv0.data):
                    dst.uv = (max(0.0, min(1.0, float(src.uv.x))), max(0.0, min(1.0, float(src.uv.y))))
                copied_uv0 = True

        if not copied_uv0:
            bpy.ops.object.select_all(action="DESELECT")
            obj.select_set(True)
            bpy.context.view_layer.objects.active = obj
            bpy.ops.object.mode_set(mode="EDIT")
            bpy.ops.mesh.select_all(action="SELECT")
            bpy.ops.uv.smart_project(
                angle_limit=angle_limit_rad,
                island_margin=island_margin,
                area_weight=0.0,
                correct_aspect=True,
                scale_to_bounds=False,
            )
            bpy.ops.object.mode_set(mode="OBJECT")

    bpy.ops.object.select_all(action="DESELECT")
    for obj in mesh_list:
        obj.select_set(True)
    bpy.context.view_layer.objects.active = mesh_list[0]
    bpy.ops.object.mode_set(mode="EDIT")
    bpy.ops.mesh.select_all(action="SELECT")
    bpy.ops.uv.average_islands_scale(scale_uv=False, shear=False)
    bpy.ops.uv.pack_islands(
        margin_method="SCALED",
        margin=pack_margin,
        rotate=True,
        scale=True,
    )
    bpy.ops.object.mode_set(mode="OBJECT")

    # Guarantee 0% collapsed UV1 triangles (Gate 2 rejects area2 < 1e-10) on thin/wire meshes.
    # Repair per-polygon (assigning a tiny regular convex ngon) so shared quad loops never re-collapse sibling tris.
    for obj in mesh_list:
        me = obj.data
        uv1_layer = me.uv_layers.get("UV1")
        if uv1_layer is None:
            continue
        me.calc_loop_triangles()
        uvd = uv1_layer.data
        bad_polys: set[int] = set()
        for tri in me.loop_triangles:
            l0, l1, l2 = tri.loops[0], tri.loops[1], tri.loops[2]
            u0, u1, u2 = uvd[l0].uv, uvd[l1].uv, uvd[l2].uv
            area2 = abs((u1.x - u0.x) * (u2.y - u0.y) - (u2.x - u0.x) * (u1.y - u0.y))
            if area2 < 1e-9:
                bad_polys.add(tri.polygon_index)
        for pi in bad_polys:
            poly = me.polygons[pi]
            loops = list(poly.loop_indices)
            n = len(loops)
            if n < 3:
                continue
            cx = max(0.005, min(0.995, sum(float(uvd[li].uv.x) for li in loops) / n))
            cy = max(0.005, min(0.995, sum(float(uvd[li].uv.y) for li in loops) / n))
            rad = 0.002
            for k, li in enumerate(loops):
                ang = (2.0 * math.pi * k) / n
                uvd[li].uv = (cx + rad * math.cos(ang), cy + rad * math.sin(ang))
        if bad_polys:
            print(f"[UV1-REPAIR] {obj.name}: repaired {len(bad_polys)} collapsed UV1 polygons")


def import_ply(filepath: Path | str) -> list[bpy.types.Object]:
    """Import PLY mesh using Blender 5.3 wm.ply_import operator."""
    bpy.ops.wm.ply_import(filepath=str(filepath))
    return [o for o in bpy.context.selected_objects if o.type == "MESH"]


def scale_and_pack_images(max_dim: int = 1024) -> None:
    """Downscale oversized textures and immediately pack into .blend so resolution sticks on reopen."""
    for img in bpy.data.images:
        w, h = img.size[0], img.size[1]
        if w > max_dim or h > max_dim:
            scale = max_dim / float(max(w, h))
            img.scale(max(1, int(round(w * scale))), max(1, int(round(h * scale))))
        if not img.packed_file and img.source in ("FILE", "GENERATED"):
            try:
                img.pack()
            except Exception:
                pass


def clamp_all_materials() -> int:
    """Clamp all Principled BSDF Roughness, Metallic, Base Color RGB to [0.0, 1.0] to pass glTF-Validator."""
    clamped = 0
    for mat in bpy.data.materials:
        if (bpy.app.version < (5, 0) and not getattr(mat, "use_nodes", False)) or mat.node_tree is None:
            continue
        for node in mat.node_tree.nodes:
            if node.type == "BSDF_PRINCIPLED":
                for inp_name in ("Roughness", "Metallic"):
                    inp = node.inputs.get(inp_name)
                    if inp is not None:
                        val = float(inp.default_value)
                        new_val = max(0.0, min(1.0, val))
                        if new_val != val:
                            clamped += 1
                        inp.default_value = new_val
                bc = node.inputs.get("Base Color")
                if bc is not None:
                    v = bc.default_value
                    bc.default_value = (
                        max(0.0, min(1.0, float(v[0]))),
                        max(0.0, min(1.0, float(v[1]))),
                        max(0.0, min(1.0, float(v[2]))),
                        1.0,
                    )
    return clamped


def add_uv_project_modifier(
    obj: bpy.types.Object,
    camera_obj: bpy.types.Object,
    subdiv_levels: int = 4,
) -> None:
    """Headless-safe photo projection via Simple Subdivision + UV_PROJECT (avoids project_from_view poll fail)."""
    sub = obj.modifiers.new(name="Subdiv_UVProj", type="SUBSURF")
    sub.subdivision_type = "SIMPLE"
    sub.levels = subdiv_levels
    sub.render_levels = subdiv_levels

    if len(obj.data.uv_layers) == 0:
        obj.data.uv_layers.new(name="UVMap")
    uvp = obj.modifiers.new(name="UVProject_Cam", type="UV_PROJECT")
    uvp.uv_layer = obj.data.uv_layers[0].name
    uvp.projector_count = 1
    uvp.projectors[0].object = camera_obj
    scene = bpy.context.scene
    uvp.aspect_x = float(scene.render.resolution_x)
    uvp.aspect_y = float(scene.render.resolution_y)
