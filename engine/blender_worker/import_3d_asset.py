# SPDX-License-Identifier: GPL-3.0-or-later
"""Dedicated AI-generated GLB importer (Meshy/Tripo) with orientation alignment, PBR preservation, and UV0 zero-collapse repair."""
from __future__ import annotations

from collections import deque
import math
from pathlib import Path

import bmesh
import bpy
from mathutils import Vector
import numpy as np

from furniture_builders import link_to_collection


def _cleanup_objects(objs: list[bpy.types.Object]) -> None:
    for obj in objs:
        data = obj.data
        bpy.data.objects.remove(obj, do_unlink=True)
        if data and getattr(data, "users", 0) == 0 and isinstance(data, bpy.types.Mesh):
            bpy.data.meshes.remove(data)


def _apply_transform(obj: bpy.types.Object, location: bool = False, rotation: bool = False, scale: bool = False) -> None:
    bpy.ops.object.select_all(action="DESELECT")
    obj.select_set(True)
    bpy.context.view_layer.objects.active = obj
    bpy.ops.object.transform_apply(location=location, rotation=rotation, scale=scale)


def _rotate_z(obj: bpy.types.Object, deg: float) -> None:
    if abs(deg) < 1e-4:
        return
    obj.rotation_mode = "XYZ"
    obj.rotation_euler = (0.0, 0.0, math.radians(deg))
    _apply_transform(obj, rotation=True)


def _world_bounds(obj: bpy.types.Object) -> tuple[list[Vector], tuple[float, float], tuple[float, float], tuple[float, float]]:
    pts = [obj.matrix_world @ v.co for v in obj.data.vertices]
    xs = [p.x for p in pts]
    ys = [p.y for p in pts]
    zs = [p.z for p in pts]
    return pts, (min(xs), max(xs)), (min(ys), max(ys)), (min(zs), max(zs))


def _remove_tiny_debris_islands(obj: bpy.types.Object) -> None:
    """Keep legitimate multi-part furniture assemblies while pruning stray floating specks."""
    bm = bmesh.new()
    try:
        bm.from_mesh(obj.data)
        bm.faces.ensure_lookup_table()
        if not bm.faces:
            raise ValueError("Imported asset contains no faces")
        visited: set[int] = set()
        islands: list[tuple[float, int, list[bmesh.types.BMFace]]] = []
        total_area = 0.0
        for f in bm.faces:
            if f.index in visited:
                continue
            q = deque([f])
            visited.add(f.index)
            comp_faces: list[bmesh.types.BMFace] = []
            comp_verts: set[int] = set()
            comp_area = 0.0
            while q:
                cur = q.popleft()
                comp_faces.append(cur)
                comp_area += cur.calc_area()
                for v in cur.verts:
                    comp_verts.add(v.index)
                    for nf in v.link_faces:
                        if nf.index not in visited:
                            visited.add(nf.index)
                            q.append(nf)
            total_area += comp_area
            islands.append((comp_area, len(comp_verts), comp_faces))

        if len(islands) > 1 and total_area > 1e-6:
            to_delete: list[bmesh.types.BMFace] = []
            for area, vcount, faces in islands:
                if area < 0.005 * total_area and vcount < 24:
                    to_delete.extend(faces)
            if to_delete and len(to_delete) < len(bm.faces):
                bmesh.ops.delete(bm, geom=to_delete, context="FACES")
        bm.to_mesh(obj.data)
    finally:
        bm.free()


def _align_orientation(obj: bpy.types.Object, item: dict) -> None:
    """Align imported asset major horizontal axis to dims_local_m and seat front to +Y."""
    explicit_yaw = item.get("asset_yaw_offset_deg")
    if explicit_yaw is not None:
        _rotate_z(obj, float(explicit_yaw))
        return

    cat = (item.get("category") or "").lower()
    tw, td, _ = [float(v) for v in item["dims_local_m"]]
    pts, (x0, x1), (y0, y1), (z0, z1) = _world_bounds(obj)
    cur_w, cur_d, cur_h = x1 - x0, y1 - y0, z1 - z0

    # 1) Align elongated footprint axis (e.g. wide sofa or credenza) to local X
    if tw > td * 1.25 and cur_d > cur_w * 1.25:
        _rotate_z(obj, 90.0)
        pts, (x0, x1), (y0, y1), (z0, z1) = _world_bounds(obj)
        cur_w, cur_d, cur_h = x1 - x0, y1 - y0, z1 - z0
    elif td > tw * 1.25 and cur_w > cur_d * 1.25:
        _rotate_z(obj, 90.0)
        pts, (x0, x1), (y0, y1), (z0, z1) = _world_bounds(obj)
        cur_w, cur_d, cur_h = x1 - x0, y1 - y0, z1 - z0

    # 2) Orient seating backrest toward -Y so front seat faces +Y
    if cat in ("sofa", "armchair", "chair") and cur_h > 1e-4 and cur_w > 1e-4 and cur_d > 1e-4:
        x_mid = 0.5 * (x0 + x1)
        y_mid = 0.5 * (y0 + y1)
        upper = [p for p in pts if p.z > z0 + 0.58 * cur_h]
        if upper:
            dx_up = (sum(p.x for p in upper) / len(upper) - x_mid) / cur_w
            dy_up = (sum(p.y for p in upper) / len(upper) - y_mid) / cur_d
            is_squareish = (0.78 <= (tw / max(td, 1e-4)) <= 1.28) and (0.78 <= (cur_w / max(cur_d, 1e-4)) <= 1.28)
            if is_squareish and abs(dx_up) > abs(dy_up) * 1.2 and abs(dx_up) > 0.04:
                # Backrest currently sits on +X (dx_up > 0) -> rotate -90 deg to move +X to -Y;
                # Backrest on -X (dx_up < 0) -> rotate +90 deg to move -X to -Y.
                _rotate_z(obj, -90.0 if dx_up > 0.0 else 90.0)
            elif dy_up > 0.03:
                _rotate_z(obj, 180.0)


def _scale_and_ground(obj: bpy.types.Object, item: dict) -> None:
    """Scale preserving proportions within target OBB bounds, then center XY and ground min_z = 0."""
    _, (x0, x1), (y0, y1), (z0, z1) = _world_bounds(obj)
    cur_w, cur_d, cur_h = x1 - x0, y1 - y0, z1 - z0
    tw, td, th = [float(v) for v in item["dims_local_m"]]
    if cur_w <= 1e-4 or cur_d <= 1e-4 or cur_h <= 1e-4:
        raise ValueError("Imported asset has degenerate bounding box")

    s_w, s_d, s_h = tw / cur_w, td / cur_d, th / cur_h
    s_uni = min(s_w, s_d, s_h)
    # Allow up to +/-12% aspect adjustment (+/-24% vertical for wide-leaf plants) while staying strictly inside target OBB
    cat = (item.get("category") or "").lower()
    z_boost = 1.24 if cat in ("plant", "plant_pot") else 1.12
    sx = min(s_w, s_uni * 1.12)
    sy = min(s_d, s_uni * 1.12)
    sz = min(s_h, s_uni * z_boost)
    obj.scale = (sx, sy, sz)
    _apply_transform(obj, scale=True)

    _, (x0, x1), (y0, y1), (z0, _) = _world_bounds(obj)
    obj.location += Vector((-0.5 * (x0 + x1), -0.5 * (y0 + y1), -z0))
    _apply_transform(obj, location=True)


def _clean_decimate_and_repair_uv0(obj: bpy.types.Object, max_tris: int = 8000) -> None:
    """Triangulate, decimate above mobile budget, and repair any collapsed UV0 triangles to 0%."""
    if len(obj.data.polygons) > max_tris:
        mod = obj.modifiers.new(name="Decimate_Budget", type="DECIMATE")
        mod.ratio = max(0.06, float(max_tris - 1200) / float(len(obj.data.polygons)))
        if hasattr(mod, "use_collapse_triangulate"):
            mod.use_collapse_triangulate = True
        bpy.ops.object.select_all(action="DESELECT")
        obj.select_set(True)
        bpy.context.view_layer.objects.active = obj
        bpy.ops.object.modifier_apply(modifier=mod.name)

    bm = bmesh.new()
    try:
        bm.from_mesh(obj.data)
        bmesh.ops.dissolve_degenerate(bm, dist=1e-4, edges=list(bm.edges))
        bmesh.ops.triangulate(bm, faces=list(bm.faces))
        # Preserve Meshy's authored outward normals (recalc_face_normals flips thin fur/leaf shells)

        uv_layer = bm.loops.layers.uv.active or bm.loops.layers.uv.new("UVMap")
        repaired = 0
        # Repair any face whose UV0 triangle area is below Gate 2's 1e-10 threshold
        for face in list(bm.faces):
            if len(face.loops) != 3:
                continue
            u0 = face.loops[0][uv_layer].uv
            u1 = face.loops[1][uv_layer].uv
            u2 = face.loops[2][uv_layer].uv
            area2 = abs((u1.x - u0.x) * (u2.y - u0.y) - (u2.x - u0.x) * (u1.y - u0.y))
            if area2 < 1e-9:
                n = face.normal
                ax, ay, az = abs(n.x), abs(n.y), abs(n.z)
                proj = []
                for loop in face.loops:
                    co = loop.vert.co
                    if az >= ax and az >= ay:
                        proj.append((co.x, co.y))
                    elif ax >= ay:
                        proj.append((co.y, co.z))
                    else:
                        proj.append((co.x, co.z))
                pa, pb, pc = proj
                p_area2 = abs((pb[0] - pa[0]) * (pc[1] - pa[1]) - (pc[0] - pa[0]) * (pb[1] - pa[1]))
                if p_area2 >= 1e-8:
                    # Anchor around existing UV0 point (clamped inside [0.02, 0.98]) with tiny non-degenerate span
                    cx = max(0.02, min(0.95, float(u0.x)))
                    cy = max(0.02, min(0.95, float(u0.y)))
                    scale = 0.02 / max(0.05, math.sqrt(p_area2))
                    for loop, (px, py) in zip(face.loops, proj):
                        loop[uv_layer].uv = (
                            max(0.005, min(0.995, cx + (px - pa[0]) * scale)),
                            max(0.005, min(0.995, cy + (py - pa[1]) * scale)),
                        )
                else:
                    # Fallback valid micro-triangle inside existing texel neighborhood
                    cx = max(0.02, min(0.95, float(u0.x)))
                    cy = max(0.02, min(0.95, float(u0.y)))
                    face.loops[0][uv_layer].uv = (cx, cy)
                    face.loops[1][uv_layer].uv = (cx + 0.004, cy)
                    face.loops[2][uv_layer].uv = (cx, cy + 0.004)
                repaired += 1

        bm.to_mesh(obj.data)
        if repaired:
            print(f"[AI-ASSET] {obj.name}: repaired {repaired} collapsed UV0 triangles")
    finally:
        bm.free()


def _sanitize_materials_and_textures(
    obj: bpy.types.Object,
    new_images: list[bpy.types.Image],
    category: str = "",
) -> None:
    """Preserve original PBR textures while clamping BSDF params and capping texture dimensions."""
    color_imgs: set[bpy.types.Image] = set()
    orm_imgs: set[bpy.types.Image] = set()
    non_color_imgs: set[bpy.types.Image] = set()

    for slot in obj.material_slots:
        mat = slot.material
        if not mat or not mat.node_tree:
            continue
        # Keep double-sided rendering enabled so thin organic fur/leaf shells never show backface holes in Three.js
        mat.use_backface_culling = False
        bsdf = next((n for n in mat.node_tree.nodes if n.type == "BSDF_PRINCIPLED"), None)
        if bsdf is None:
            continue
        for inp_name in ("Roughness", "Metallic"):
            inp = bsdf.inputs.get(inp_name)
            if inp is not None:
                inp.default_value = max(0.0, min(1.0, float(inp.default_value)))
        trans = bsdf.inputs.get("Transmission Weight")
        if trans is not None and not trans.is_linked and float(trans.default_value) > 0.1:
            trans.default_value = 0.0
        alpha = bsdf.inputs.get("Alpha")
        if alpha is not None and not alpha.is_linked and float(alpha.default_value) < 0.99:
            alpha.default_value = 1.0
        if category == "sofa":
            # Eliminate white Fresnel specular haze and white Sheen wash on deep woven upholstery
            spec_lvl = bsdf.inputs.get("Specular IOR Level")
            if spec_lvl is not None and not spec_lvl.is_linked:
                spec_lvl.default_value = 0.14
            sheen = bsdf.inputs.get("Sheen Weight")
            if sheen is not None and not sheen.is_linked:
                sheen.default_value = 0.0

        bc_in = bsdf.inputs.get("Base Color")
        if bc_in and bc_in.is_linked:
            src = bc_in.links[0].from_node
            if src.type == "TEX_IMAGE" and src.image is not None:
                color_imgs.add(src.image)

        rough_in = bsdf.inputs.get("Roughness")
        if rough_in and rough_in.is_linked:
            r_src = rough_in.links[0].from_node
            if r_src.type == "SEPARATE_COLOR" and r_src.inputs["Color"].is_linked:
                tex_n = r_src.inputs["Color"].links[0].from_node
                if tex_n.type == "TEX_IMAGE" and tex_n.image is not None:
                    orm_imgs.add(tex_n.image)
            elif r_src.type == "TEX_IMAGE" and r_src.image is not None:
                orm_imgs.add(r_src.image)

        for node in mat.node_tree.nodes:
            if node.type == "TEX_IMAGE" and node.image is not None and node.image not in color_imgs:
                non_color_imgs.add(node.image)

    for img in new_images:
        w, h = img.size[0], img.size[1]
        if w <= 0 or h <= 0:
            continue
        max_dim = 512 if (img in non_color_imgs and img not in color_imgs) else 1024
        if w > max_dim or h > max_dim:
            scale = max_dim / float(max(w, h))
            nw = max(1, int(round(w * scale)))
            nh = max(1, int(round(h * scale)))
            try:
                img.scale(nw, nh)
                img.pack()
            except Exception:
                pass
        elif not img.packed_file and img.source in ("FILE", "GENERATED"):
            try:
                img.pack()
            except Exception:
                pass

        # Enhance upholstered Meshy sofas with rich saturation + natural woven linen micro-grain
        if category == "sofa" and img in color_imgs:
            try:
                iw, ih = img.size[0], img.size[1]
                buf = np.empty(iw * ih * 4, dtype=np.float32)
                img.pixels.foreach_get(buf)
                arr = buf.reshape((ih, iw, 4))
                rgb = np.clip(arr[:, :, :3], 0.0, 1.0)
                is_fabric = rgb[:, :, 2] > (rgb[:, :, 0] * 1.15)
                rng = np.random.default_rng(42)
                # Subtle organic linen thread grain (no regular checkerboard grid)
                grain = 1.0 + rng.normal(0.0, 0.032, size=(ih, iw)).astype(np.float32)
                grain += 0.018 * rng.normal(0.0, 1.0, size=(ih, 1)).astype(np.float32)
                grain += 0.018 * rng.normal(0.0, 1.0, size=(1, iw)).astype(np.float32)
                luma = (0.2126 * rgb[:, :, 0] + 0.7152 * rgb[:, :, 1] + 0.0722 * rgb[:, :, 2])[:, :, None]
                sat = np.clip(luma + (rgb - luma) * 1.32, 0.0, 1.0)
                deepened = np.clip(np.power(sat, 1.15) * 0.90 * grain[:, :, None], 0.0, 1.0)
                arr[:, :, :3] = np.where(is_fabric[:, :, None], deepened, rgb)
                img.pixels.foreach_set(arr.ravel())
                img.pack()
            except Exception:
                pass
        if category == "sofa" and img in non_color_imgs and img not in orm_imgs:
            try:
                iw, ih = img.size[0], img.size[1]
                buf = np.empty(iw * ih * 4, dtype=np.float32)
                img.pixels.foreach_get(buf)
                arr = buf.reshape((ih, iw, 4))
                rng = np.random.default_rng(99)
                arr[:, :, 0] = np.clip(arr[:, :, 0] + rng.normal(0.0, 0.025, size=(ih, iw)).astype(np.float32), 0.0, 1.0)
                arr[:, :, 1] = np.clip(arr[:, :, 1] + rng.normal(0.0, 0.025, size=(ih, iw)).astype(np.float32), 0.0, 1.0)
                img.pixels.foreach_set(arr.ravel())
                img.pack()
            except Exception:
                pass
        if category == "sofa" and img in orm_imgs:
            try:
                iw, ih = img.size[0], img.size[1]
                buf = np.empty(iw * ih * 4, dtype=np.float32)
                img.pixels.foreach_get(buf)
                arr = buf.reshape((ih, iw, 4))
                # glTF ORM packs Roughness in Green (channel 1) and Metallic in Blue (channel 2)
                arr[:, :, 1] = np.clip(np.maximum(arr[:, :, 1], 0.82), 0.0, 1.0)
                arr[:, :, 2] = np.minimum(arr[:, :, 2], 0.03)
                img.pixels.foreach_set(arr.ravel())
                img.pack()
            except Exception:
                pass


def import_asset(item: dict, collection: bpy.types.Collection, room: Path | str) -> bpy.types.Object:
    folder = Path(room).resolve()
    path = (folder / item["asset_path"]).resolve()
    if not path.is_relative_to(folder) or path.suffix.lower() != ".glb" or not path.is_file():
        raise ValueError("Asset must be a GLB inside the room directory")

    before_objs = set(bpy.data.objects)
    before_imgs = set(bpy.data.images)
    bpy.ops.import_scene.gltf(filepath=str(path))
    bpy.context.view_layer.update()

    new_objs = [o for o in bpy.data.objects if o not in before_objs]
    new_imgs = [img for img in bpy.data.images if img not in before_imgs]
    meshes = [o for o in new_objs if o.type == "MESH" and len(o.data.polygons) > 0]
    if not meshes:
        _cleanup_objects(new_objs)
        raise ValueError(f"Imported GLB has no mesh geometry: {path.name}")

    for o in meshes:
        mw = o.matrix_world.copy()
        o.parent = None
        o.matrix_world = mw
    for o in new_objs:
        if o not in meshes:
            bpy.data.objects.remove(o, do_unlink=True)

    bpy.ops.object.select_all(action="DESELECT")
    for o in meshes:
        o.select_set(True)
    bpy.context.view_layer.objects.active = meshes[0]
    bpy.ops.object.transform_apply(location=False, rotation=True, scale=True)
    if len(meshes) > 1:
        bpy.ops.object.join()
        asset_obj = bpy.context.view_layer.objects.active
    else:
        asset_obj = meshes[0]

    asset_obj.name = item["id"]
    asset_obj.data.name = f"{item['id']}_Mesh"
    # glTF importer sets QUATERNION mode; switch to XYZ so Euler yaw rotations always take effect
    asset_obj.rotation_mode = "XYZ"

    _align_orientation(asset_obj, item)
    _scale_and_ground(asset_obj, item)
    _clean_decimate_and_repair_uv0(asset_obj, max_tris=8000)
    _sanitize_materials_and_textures(asset_obj, new_imgs, category=(item.get("category") or "").lower())
    link_to_collection(asset_obj, collection)
    return asset_obj
