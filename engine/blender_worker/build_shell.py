# SPDX-License-Identifier: GPL-3.0-or-later
#!/usr/bin/env python3
"""
Watertight Polygon & Rectangular Room Shell Builder for Blender 5.3.0.
Accepts BOTH non-rectangular `polygon_xy_m` AND rectangular `bounds` in `layout_spec.json`.
Supports per-wall materials (`mat_idx = wall_idx`), multi-opening frames, exterior balcony slats,
0 non-manifold edges, 0 boundary edges, and 0% collapsed UVs.
Can be imported by assemble_and_light.py OR executed standalone via `blender -b --python`.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

import bmesh
import bpy
from mathutils import Matrix, Vector
from mathutils.geometry import tessellate_polygon

SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

import compat as b53  # noqa: E402


def get_or_create_collection(name: str) -> bpy.types.Collection:
    coll = bpy.data.collections.get(name)
    if coll is None:
        coll = bpy.data.collections.new(name)
        bpy.context.scene.collection.children.link(coll)
    return coll


def link_to_collection(obj: bpy.types.Object, coll: bpy.types.Collection) -> None:
    for c in list(obj.users_collection):
        c.objects.unlink(obj)
    coll.objects.link(obj)


def make_principled_material(
    name: str, base_color: tuple[float, float, float, float], roughness: float = 0.85
) -> bpy.types.Material:
    mat = bpy.data.materials.new(name=name)
    if bpy.app.version < (5, 0) and hasattr(mat, "use_nodes"):
        mat.use_nodes = True
    nt = mat.node_tree
    bsdf = next((n for n in nt.nodes if n.type == "BSDF_PRINCIPLED"), None)
    if bsdf is None:
        bsdf = nt.nodes.new("ShaderNodeBsdfPrincipled")
    bsdf.inputs["Base Color"].default_value = base_color
    bsdf.inputs["Roughness"].default_value = max(0.0, min(1.0, roughness))
    return mat


def _ensure_ccw_poly(layout: dict) -> list[list[float]]:
    poly = layout.get("polygon_xy_m")
    if poly and len(poly) >= 3:
        pts = [[float(p[0]), float(p[1])] for p in poly]
        area = 0.0
        for i in range(len(pts)):
            x0, y0 = pts[i]
            x1, y1 = pts[(i + 1) % len(pts)]
            area += x0 * y1 - x1 * y0
        if area < 0.0:
            pts = list(reversed(pts))
        return pts
    b = layout["bounds"]
    return [
        [float(b["x_min"]), float(b["y_min"])],
        [float(b["x_max"]), float(b["y_min"])],
        [float(b["x_max"]), float(b["y_max"])],
        [float(b["x_min"]), float(b["y_max"])],
    ]


def add_prism_local(
    bm: bmesh.types.BMesh,
    origin: Vector,
    t_hat: Vector,
    n_out: Vector,
    u0: float,
    u1: float,
    v0: float,
    v1: float,
    z0: float,
    z1: float,
    mat_idx: int = 0,
) -> None:
    """Add an axis-aligned box in local (u along t_hat, v along n_out, z up) frame."""
    if u1 <= u0 + 1e-5 or v1 <= v0 + 1e-5 or z1 <= z0 + 1e-5:
        return

    def pt(u: float, v: float, z: float) -> Vector:
        p = origin + t_hat * u + n_out * v
        return Vector((p.x, p.y, z))

    coords = [
        pt(u0, v0, z0), pt(u1, v0, z0), pt(u1, v1, z0), pt(u0, v1, z0),
        pt(u0, v0, z1), pt(u1, v0, z1), pt(u1, v1, z1), pt(u0, v1, z1),
    ]
    verts = [bm.verts.new(c) for c in coords]
    for f_idx in [(0, 3, 2, 1), (4, 5, 6, 7), (0, 1, 5, 4), (2, 3, 7, 6), (3, 0, 4, 7), (1, 2, 6, 5)]:
        face = bm.faces.new([verts[i] for i in f_idx])
        face.material_index = mat_idx
        face.smooth = False


def add_polygon_slab(bm: bmesh.types.BMesh, poly_xy: list[list[float]], z0: float, z1: float, mat_idx: int = 0) -> None:
    """Create a watertight extruded prism from a closed 2D CCW polygon."""
    pts2d = [Vector((p[0], p[1], 0.0)) for p in poly_xy]
    tris = tessellate_polygon([pts2d])
    bot_verts = [bm.verts.new((p[0], p[1], z0)) for p in poly_xy]
    top_verts = [bm.verts.new((p[0], p[1], z1)) for p in poly_xy]
    for i0, i1, i2 in tris:
        p0, p1, p2 = pts2d[i0], pts2d[i1], pts2d[i2]
        if (p1 - p0).cross(p2 - p0).length < 1e-6:
            continue
        f_bot = bm.faces.new([bot_verts[i0], bot_verts[i2], bot_verts[i1]])
        f_bot.material_index = mat_idx
        f_bot.smooth = False
        f_top = bm.faces.new([top_verts[i0], top_verts[i1], top_verts[i2]])
        f_top.material_index = mat_idx
        f_top.smooth = False
    n = len(poly_xy)
    for i in range(n):
        j = (i + 1) % n
        f_side = bm.faces.new([bot_verts[i], bot_verts[j], top_verts[j], top_verts[i]])
        f_side.material_index = mat_idx
        f_side.smooth = False


def assign_box_uvs(mesh: bpy.types.Mesh, tex_scale: float = 0.5) -> None:
    uv_layer = mesh.uv_layers.active or mesh.uv_layers.new(name="UVMap")
    for poly in mesh.polygons:
        n = poly.normal
        ax, ay, az = abs(n.x), abs(n.y), abs(n.z)
        for loop_idx in poly.loop_indices:
            co = mesh.vertices[mesh.loops[loop_idx].vertex_index].co
            if az >= ax and az >= ay:
                uv_layer.data[loop_idx].uv = (co.x * tex_scale, co.y * tex_scale)
            elif ax >= ay:
                uv_layer.data[loop_idx].uv = (co.y * tex_scale, co.z * tex_scale)
            else:
                uv_layer.data[loop_idx].uv = (co.x * tex_scale, co.z * tex_scale)


def finalize_bmesh(
    name: str,
    bm: bmesh.types.BMesh,
    mats: list[bpy.types.Material],
    coll: bpy.types.Collection,
    tex_scale: float = 0.5,
    preserve_uvs: bool = False,
) -> bpy.types.Object:
    bmesh.ops.recalc_face_normals(bm, faces=bm.faces)
    mesh = bpy.data.meshes.new(name)
    bm.to_mesh(mesh)
    bm.free()
    for m in mats:
        mesh.materials.append(m)
    if not preserve_uvs or not mesh.uv_layers:
        assign_box_uvs(mesh, tex_scale=tex_scale)
    obj = bpy.data.objects.new(name, mesh)
    link_to_collection(obj, coll)
    return obj


def compute_outer_polygon(poly_xy: list[list[float]], wt: float) -> list[list[float]]:
    """Compute exact mitered outer polygon offset by wt outward for a CCW orthogonal polygon."""
    n = len(poly_xy)
    out = []
    for i in range(n):
        p_prev = Vector((poly_xy[(i - 1) % n][0], poly_xy[(i - 1) % n][1], 0.0))
        p_cur = Vector((poly_xy[i][0], poly_xy[i][1], 0.0))
        p_next = Vector((poly_xy[(i + 1) % n][0], poly_xy[(i + 1) % n][1], 0.0))
        t_prev = (p_cur - p_prev).normalized()
        t_next = (p_next - p_cur).normalized()
        n_out_prev = Vector((t_prev.y, -t_prev.x, 0.0))
        n_out_next = Vector((t_next.y, -t_next.x, 0.0))
        p_outer = p_cur + wt * (n_out_prev + n_out_next)
        out.append([round(p_outer.x, 5), round(p_outer.y, 5)])
    return out


def _resolve_opening_for_wall(op: dict, wi: int, pa: Vector, t_hat: Vector, n_out: Vector) -> tuple[bool, float, float]:
    if "wall_idx" in op:
        if int(op["wall_idx"]) != wi:
            return False, 0.0, 0.0
        return True, float(op["u_min"]), float(op["u_max"])
    side = op.get("wall")
    if not side:
        return False, 0.0, 0.0
    n_in = -n_out
    match = (
        (side == "north" and n_in.y < -0.7)
        or (side == "south" and n_in.y > 0.7)
        or (side == "east" and n_in.x < -0.7)
        or (side == "west" and n_in.x > 0.7)
    )
    if not match:
        return False, 0.0, 0.0
    if side in ("north", "south"):
        p0 = Vector((float(op["u_min"]), pa.y, 0.0))
        p1 = Vector((float(op["u_max"]), pa.y, 0.0))
    else:
        p0 = Vector((pa.x, float(op["u_min"]), 0.0))
        p1 = Vector((pa.x, float(op["u_max"]), 0.0))
    u0 = float((p0 - pa).dot(t_hat))
    u1 = float((p1 - pa).dot(t_hat))
    return True, min(u0, u1), max(u0, u1)


def build_polygon_shell_objects(
    layout: dict,
    shell_coll: bpy.types.Collection,
    wall_mats: list[bpy.types.Material] | None = None,
    mat_floor: bpy.types.Material | None = None,
    mat_ceil: bpy.types.Material | None = None,
    mat_frame: bpy.types.Material | None = None,
    mat_ext: bpy.types.Material | None = None,
    mat_backdrop: bpy.types.Material | None = None,
    mat_sill: bpy.types.Material | None = None,
) -> list[dict]:
    """Build watertight polygon shell + return wall segment metadata for opening lighting."""
    poly_xy = _ensure_ccw_poly(layout)
    n_verts = len(poly_xy)
    z1 = float(layout.get("z_max", layout.get("bounds", {}).get("z_max", 2.70)))
    openings = layout.get("openings", [])
    has_window = any("window" in str(op.get("kind", "")) for op in openings)
    default_recess = float(layout.get("window_recess_m", 0.25 if has_window else 0.0))
    recess_m = max(0.0, min(0.32, default_recess))
    default_wt = max(0.22, recess_m + 0.10) if has_window else 0.22
    wt = max(0.18, float(layout.get("wall_thickness", default_wt)))
    ft = float(layout.get("floor_thickness", 0.12))
    ct = float(layout.get("ceiling_thickness", 0.12))

    if mat_floor is None:
        mat_floor = make_principled_material("Mat_Floor", (0.45, 0.40, 0.36, 1.0), 0.75)
    if mat_ceil is None:
        mat_ceil = make_principled_material("Mat_Ceiling", (0.92, 0.92, 0.90, 1.0), 0.90)
    if mat_frame is None:
        mat_frame = make_principled_material("Mat_Opening_Frame", (0.18, 0.16, 0.14, 1.0), 0.50)
    if mat_ext is None:
        mat_ext = make_principled_material("Mat_Exterior_Balcony", (0.78, 0.75, 0.70, 1.0), 0.75)
    if mat_backdrop is None:
        mat_backdrop = make_principled_material("Mat_Window_Backdrop", (0.90, 0.92, 0.89, 1.0), 0.95)
        nt_b = mat_backdrop.node_tree
        bsdf_b = next((n for n in nt_b.nodes if n.type == "BSDF_PRINCIPLED"), None)
        if bsdf_b is not None:
            em_c = bsdf_b.inputs.get("Emission Color")
            em_s = bsdf_b.inputs.get("Emission Strength")
            if em_c is not None:
                # Subtle sunlit outdoor vertical gradient (soft pale garden horizon -> warm daylight sky) avoids flat blown-out white
                tc = nt_b.nodes.new("ShaderNodeTexCoord")
                sep = nt_b.nodes.new("ShaderNodeSeparateXYZ")
                ramp = nt_b.nodes.new("ShaderNodeValToRGB")
                ramp.color_ramp.elements[0].position = 0.12
                ramp.color_ramp.elements[0].color = (0.52, 0.65, 0.46, 1.0)
                e_mid = ramp.color_ramp.elements.new(0.36)
                e_mid.color = (0.78, 0.86, 0.90, 1.0)
                ramp.color_ramp.elements[-1].position = 0.78
                ramp.color_ramp.elements[-1].color = (0.70, 0.82, 0.93, 1.0)
                nt_b.links.new(tc.outputs["Generated"], sep.inputs["Vector"])
                nt_b.links.new(sep.outputs["Z"], ramp.inputs["Fac"])
                nt_b.links.new(ramp.outputs["Color"], em_c)
            if em_s is not None:
                em_s.default_value = 0.95
    if mat_sill is None:
        mat_sill = mat_frame
    if not wall_mats:
        default_w = make_principled_material("Mat_Wall", (0.78, 0.82, 0.84, 1.0), 0.85)
        wall_mats = [default_w] * n_verts

    outer_xy = compute_outer_polygon(poly_xy, wt)

    bm_floor = bmesh.new()
    add_polygon_slab(bm_floor, outer_xy, -ft, 0.0, mat_idx=0)
    finalize_bmesh("Floor", bm_floor, [mat_floor], shell_coll)

    bm_ceil = bmesh.new()
    add_polygon_slab(bm_ceil, outer_xy, z1, z1 + ct, mat_idx=0)
    finalize_bmesh("Ceiling", bm_ceil, [mat_ceil], shell_coll)

    is_convex = []
    for i in range(n_verts):
        p0 = Vector((poly_xy[(i - 1) % n_verts][0], poly_xy[(i - 1) % n_verts][1], 0.0))
        p1 = Vector((poly_xy[i][0], poly_xy[i][1], 0.0))
        p2 = Vector((poly_xy[(i + 1) % n_verts][0], poly_xy[(i + 1) % n_verts][1], 0.0))
        d1 = (p1 - p0).normalized()
        d2 = (p2 - p1).normalized()
        is_convex.append((d1.x * d2.y - d1.y * d2.x) > 0.0)

    bm_walls = bmesh.new()
    bm_frames = bmesh.new()
    bm_ext = bmesh.new()
    bm_backdrop = bmesh.new()
    fw = 0.055
    wall_meta: list[dict] = []

    for wi in range(n_verts):
        pa = Vector((poly_xy[wi][0], poly_xy[wi][1], 0.0))
        pb = Vector((poly_xy[(wi + 1) % n_verts][0], poly_xy[(wi + 1) % n_verts][1], 0.0))
        d = pb - pa
        L = float(d.length)
        if L < 1e-4:
            continue
        t_hat = d.normalized()
        n_out = Vector((t_hat.y, -t_hat.x, 0.0))
        is_horiz = abs(t_hat.x) > abs(t_hat.y)

        if is_horiz:
            u_start = -wt if is_convex[wi] else 0.0
            u_end = L + (wt if is_convex[(wi + 1) % n_verts] else 0.0)
        else:
            u_start = wt if not is_convex[wi] else 0.0
            u_end = L - (wt if not is_convex[(wi + 1) % n_verts] else 0.0)

        w_ops_raw = []
        for op in openings:
            matched, u0, u1 = _resolve_opening_for_wall(op, wi, pa, t_hat, n_out)
            if matched:
                op_copy = dict(op)
                op_copy["_u0"] = u0
                op_copy["_u1"] = u1
                w_ops_raw.append(op_copy)
        w_ops = sorted(w_ops_raw, key=lambda o: o["_u0"])

        cur_u = u_start
        resolved_ops = []
        for op in w_ops:
            ou0 = max(0.05, op["_u0"])
            ou1 = min(L - 0.05, op["_u1"])
            if ou1 <= ou0 + 0.25 or ou0 < cur_u - 0.02:
                continue
            oz0 = max(0.0, float(op["z_min"]))
            oz1 = min(z1 - 0.04, float(op["z_max"]))
            if oz1 <= oz0 + 0.30:
                continue
            add_prism_local(bm_walls, pa, t_hat, n_out, cur_u, ou0, 0.0, wt, 0.0, z1, mat_idx=wi)
            add_prism_local(bm_walls, pa, t_hat, n_out, ou0, ou1, 0.0, wt, 0.0, oz0, mat_idx=wi)
            add_prism_local(bm_walls, pa, t_hat, n_out, ou0, ou1, 0.0, wt, oz1, z1, mat_idx=wi)
            is_win = "window" in op.get("kind", "")
            op_recess = max(0.0, min(wt - 0.10, float(op.get("recess_m", recess_m)))) if is_win else 0.0
            vf0 = op_recess if op_recess > 0.01 else -0.005
            vf1 = wt - 0.002
            add_prism_local(bm_frames, pa, t_hat, n_out, ou0, ou1, vf0, vf1, oz0, oz0 + fw)
            add_prism_local(bm_frames, pa, t_hat, n_out, ou0, ou1, vf0, vf1, oz1 - fw, oz1)
            add_prism_local(bm_frames, pa, t_hat, n_out, ou0, ou0 + fw, vf0, vf1, oz0 + fw, oz1 - fw)
            add_prism_local(bm_frames, pa, t_hat, n_out, ou1 - fw, ou1, vf0, vf1, oz0 + fw, oz1 - fw)
            if is_win and oz0 > 0.35:
                # Recessed wooden windowsill spans from interior proud lip across the plaster alcove to the recessed frame
                sill_v1 = min(vf1, vf0 + 0.055) if op_recess > 0.01 else vf1
                add_prism_local(bm_frames, pa, t_hat, n_out, ou0 - 0.04, ou1 + 0.04, -0.028, sill_v1, oz0 - 0.024, oz0 + 0.014, mat_idx=1)

            m_grid = op.get("mullion_grid", "")
            cols_m, rows_m = 0, 0
            if isinstance(m_grid, str) and "x" in m_grid.lower():
                parts_m = m_grid.lower().split("x")
                try:
                    cols_m, rows_m = max(0, int(parts_m[0])), max(0, int(parts_m[1]))
                except ValueError:
                    cols_m, rows_m = 0, 0
            elif isinstance(m_grid, (list, tuple)) and len(m_grid) == 2:
                cols_m, rows_m = max(0, int(m_grid[0])), max(0, int(m_grid[1]))

            is_glazed = is_win or ("balcony" in op.get("kind", ""))
            if is_glazed and cols_m >= 1 and rows_m >= 1 and (cols_m > 1 or rows_m > 1):
                mw = 0.042 if cols_m <= 4 and rows_m == 1 else 0.026
                frame_span = max(0.04, vf1 - vf0)
                v0_m, v1_m = vf0 + frame_span * 0.22, vf0 + frame_span * 0.78
                iu0, iu1 = ou0 + fw, ou1 - fw
                iz0, iz1 = oz0 + fw, oz1 - fw
                u_mids = [iu0 + (iu1 - iu0) * (ci / cols_m) for ci in range(1, cols_m)]
                for um in u_mids:
                    add_prism_local(bm_frames, pa, t_hat, n_out, um - mw * 0.5, um + mw * 0.5, v0_m, v1_m, iz0, iz1)
                # Split horizontal bars cleanly between vertical mullions (non-overlapping -> zero black intersection squares!)
                u_spans = [iu0]
                for um in u_mids:
                    u_spans.append(um - mw * 0.5)
                    u_spans.append(um + mw * 0.5)
                u_spans.append(iu1)
                # Inner sash stiles/rails + slim vertical casement frames and latch handles for authentic multi-pane look
                sash_w = 0.024
                for si in range(0, len(u_spans), 2):
                    su0, su1 = u_spans[si], u_spans[si + 1]
                    if su1 > su0 + 0.14:
                        add_prism_local(bm_frames, pa, t_hat, n_out, su0, su1, v0_m + 0.004, v1_m - 0.004, iz0, iz0 + sash_w)
                        add_prism_local(bm_frames, pa, t_hat, n_out, su0, su1, v0_m + 0.004, v1_m - 0.004, iz1 - sash_w, iz1)
                        add_prism_local(bm_frames, pa, t_hat, n_out, su0, su0 + sash_w * 0.85, v0_m + 0.004, v1_m - 0.004, iz0 + sash_w, iz1 - sash_w)
                        add_prism_local(bm_frames, pa, t_hat, n_out, su1 - sash_w * 0.85, su1, v0_m + 0.004, v1_m - 0.004, iz0 + sash_w, iz1 - sash_w)
                        # Crisp casement latch handle on alternating inner vertical stiles
                        if (si // 2) % 2 == 0:
                            hz0 = iz0 + (iz1 - iz0) * 0.36
                            add_prism_local(bm_frames, pa, t_hat, n_out, su1 - sash_w * 0.8, su1 - sash_w * 0.25, v0_m - 0.018, v0_m + 0.004, hz0, hz0 + 0.085)
                for ri in range(1, rows_m):
                    # Uppermost horizontal bar on tall >=3-row windows acts as transom rail (~72% height)
                    if rows_m >= 3 and ri == rows_m - 1:
                        frac_z = 0.72
                        bar_h = mw * 1.45
                    elif rows_m >= 3:
                        frac_z = 0.72 * (ri / (rows_m - 1))
                        bar_h = mw
                    else:
                        frac_z = ri / rows_m
                        bar_h = mw
                    zm = iz0 + (iz1 - iz0) * frac_z
                    for si in range(0, len(u_spans), 2):
                        su0, su1 = u_spans[si], u_spans[si + 1]
                        if su1 > su0 + 0.01:
                            add_prism_local(bm_frames, pa, t_hat, n_out, su0, su1, v0_m + 0.002, v1_m - 0.002, zm - bar_h * 0.5, zm + bar_h * 0.5)

            if op.get("kind") in ("window", "balcony_door"):
                # Soft sunlit exterior backdrop behind window with planar [0,1] UVs so sky/treeline align to panes
                bu0, bu1 = ou0 - 0.35, ou1 + 0.35
                bz0, bz1 = max(0.0, oz0 - 0.25), min(z1 + 0.35, oz1 + 0.25)
                before_f = set(bm_backdrop.faces)
                add_prism_local(bm_backdrop, pa, t_hat, n_out, bu0, bu1, wt + 0.55, wt + 0.59, bz0, bz1)
                uv_bg = bm_backdrop.loops.layers.uv.verify()
                span_u = max(0.2, bu1 - bu0)
                span_z = max(0.2, bz1 - bz0)
                for f in bm_backdrop.faces:
                    if f in before_f:
                        continue
                    f.normal_update()
                    for lp in f.loops:
                        co = lp.vert.co
                        u_loc = float((co - pa).dot(t_hat))
                        v_loc = float((co - pa).dot(n_out))
                        uu = max(0.0, min(1.0, (u_loc - bu0) / span_u))
                        vv = max(0.0, min(1.0, (co.z - bz0) / span_z))
                        # Offset thin box rim faces along depth so UV0 never collapses on side edges
                        if abs(f.normal.dot(n_out)) < 0.5:
                            d_frac = max(0.0, min(1.0, (v_loc - (wt + 0.55)) / 0.04))
                            if abs(f.normal.z) > 0.5:
                                vv = 0.02 + 0.06 * d_frac
                            else:
                                uu = 0.02 + 0.06 * d_frac
                        lp[uv_bg].uv = (uu, vv)

            if "balcony" in op.get("kind", ""):
                bu0 = ou0 - 0.4
                bu1 = ou1 + 0.4
                bv0 = wt + 0.85
                add_prism_local(bm_ext, pa, t_hat, n_out, bu0, bu1, bv0, bv0 + 0.04, 0.92, 0.96)
                px = bu0
                while px <= bu1:
                    add_prism_local(bm_ext, pa, t_hat, n_out, px, px + 0.035, bv0, bv0 + 0.035, 0.0, 0.94)
                    px += 0.14

            resolved_ops.append({
                "kind": op.get("kind", "window"),
                "u_min": ou0,
                "u_max": ou1,
                "z_min": oz0,
                "z_max": oz1,
            })
            cur_u = ou1

        add_prism_local(bm_walls, pa, t_hat, n_out, cur_u, u_end, 0.0, wt, 0.0, z1, mat_idx=wi)
        wall_meta.append({
            "wall_idx": wi,
            "pa": pa,
            "pb": pb,
            "length": L,
            "t_hat": t_hat,
            "n_out": n_out,
            "wt": wt,
            "openings": resolved_ops,
        })

    finalize_bmesh("Walls", bm_walls, wall_mats, shell_coll)
    if len(bm_frames.verts) > 0:
        finalize_bmesh("Opening_Frames", bm_frames, [mat_frame, mat_sill], shell_coll)
    else:
        bm_frames.free()

    if len(bm_ext.verts) > 0:
        ext_obj = finalize_bmesh("outside_balcony_slats", bm_ext, [mat_ext], shell_coll)
        ext_obj.visible_shadow = False
    else:
        bm_ext.free()

    if len(bm_backdrop.verts) > 0:
        bg_obj = finalize_bmesh("window_exterior_backdrop", bm_backdrop, [mat_backdrop], shell_coll, preserve_uvs=True)
        bg_obj.visible_shadow = False
        bg_obj.visible_diffuse = False
        # Keep glossy visibility ON so varnished wood/tile floors reflect bright window daylight naturally
        bg_obj.visible_glossy = True
        bg_obj.visible_transmission = False
    else:
        bm_backdrop.free()

    return wall_meta


def audit_scene(ply_test_verts: int = 0) -> dict:
    shell_objs = [o for o in bpy.data.collections["01_Shell"].objects if o.type == "MESH"]
    total_tris = 0
    collapsed_uvs = 0
    total_uv_tris = 0
    non_ortho_faces = 0
    non_manifold_edges = 0
    boundary_edges = 0
    deps = bpy.context.evaluated_depsgraph_get()

    for o in shell_objs:
        bm = bmesh.new()
        bm.from_mesh(o.data)
        for e in bm.edges:
            if not e.is_manifold:
                non_manifold_edges += 1
            if e.is_boundary:
                boundary_edges += 1
        bm.free()

        me = o.evaluated_get(deps).to_mesh()
        me.calc_loop_triangles()
        total_tris += len(me.loop_triangles)
        uv = me.uv_layers.active
        for poly in me.polygons:
            n = poly.normal
            if max(abs(n.x), abs(n.y), abs(n.z)) < 0.999:
                non_ortho_faces += 1
        if uv is not None:
            for tri in me.loop_triangles:
                pts_uv = [uv.data[li].uv for li in tri.loops]
                area = abs(
                    (pts_uv[1].x - pts_uv[0].x) * (pts_uv[2].y - pts_uv[0].y)
                    - (pts_uv[2].x - pts_uv[0].x) * (pts_uv[1].y - pts_uv[0].y)
                ) * 0.5
                total_uv_tris += 1
                if area <= 1e-8:
                    collapsed_uvs += 1
        o.evaluated_get(deps).to_mesh_clear()

    cam_coll = bpy.data.collections.get("03_Cameras") or bpy.data.collections.get("04_Cameras")
    cams = [o.name for o in cam_coll.objects] if cam_coll else []

    return {
        "shell_objects": [o.name for o in shell_objs],
        "total_tris": total_tris,
        "collapsed_uv_tris": collapsed_uvs,
        "total_uv_tris": total_uv_tris,
        "collapsed_uv_pct": round(100.0 * collapsed_uvs / max(1, total_uv_tris), 4),
        "non_ortho_faces": non_ortho_faces,
        "non_manifold_edges": non_manifold_edges,
        "boundary_edges": boundary_edges,
        "ply_import_test_verts": ply_test_verts,
        "cameras_imported": cams,
    }


def main() -> None:
    argv = sys.argv[sys.argv.index("--") + 1 :] if "--" in sys.argv else []
    parser = argparse.ArgumentParser(description="Build watertight polygon/rectangular room shell in Blender 5.3.0.")
    parser.add_argument("--layout", required=True)
    parser.add_argument("--cameras", required=True)
    parser.add_argument("--output", required=True)
    parser.add_argument("--audit-out", default="")
    parser.add_argument("--default-cam", default="")
    args = parser.parse_args(argv)

    layout = json.loads(Path(args.layout).read_text(encoding="utf-8"))
    cams_raw = json.loads(Path(args.cameras).read_text(encoding="utf-8"))
    cams = {"Camera_Main": cams_raw} if "matrix_world" in cams_raw else cams_raw

    bpy.ops.wm.read_factory_settings(use_empty=True)
    scene = bpy.context.scene
    scene.unit_settings.system = "METRIC"
    scene.unit_settings.scale_length = 1.0

    ply_test_verts = 0
    ply_path = layout.get("ply_anchored", "")
    if ply_path and Path(ply_path).exists():
        imported = b53.import_ply(ply_path)
        if imported:
            ply_test_verts = len(imported[0].data.vertices)
            mesh_tmp = imported[0].data
            bpy.data.objects.remove(imported[0], do_unlink=True)
            bpy.data.meshes.remove(mesh_tmp)

    shell_coll = get_or_create_collection("01_Shell")
    cam_coll = get_or_create_collection("03_Cameras")
    build_polygon_shell_objects(layout, shell_coll)

    for _, c in cams.items():
        cname = c.get("name", "Camera_Main")
        cd = bpy.data.cameras.new(cname)
        cd.sensor_fit = "HORIZONTAL"
        cd.sensor_width = float(c.get("sensor_width_mm", 36.0))
        iw = max(1, int(c.get("image_width", 1440)))
        ih = max(1, int(c.get("image_height", 1080)))
        cd.sensor_height = cd.sensor_width * (ih / float(iw))
        cd.lens = float(c["lens_mm_36"])
        cd.clip_start = 0.05
        cd.clip_end = 100.0
        co = bpy.data.objects.new(cname, cd)
        link_to_collection(co, cam_coll)
        co.matrix_world = Matrix(c["matrix_world"])
        if cname == args.default_cam or scene.camera is None:
            scene.camera = co
            scene.render.resolution_x = int(c["image_width"])
            scene.render.resolution_y = int(c["image_height"])
            scene.render.resolution_percentage = 100

    b53.enforce_cpu_cycles(scene, samples=32, use_denoising=True, threads=8)
    b53.setup_world_sky(scene, name="RoomWorld", bg_strength=0.8)

    light_coll = get_or_create_collection("04_Lights")
    bounds = layout["bounds"]
    z1 = float(layout.get("z_max", bounds.get("z_max", 2.7)))
    cx = 0.5 * (bounds["x_min"] + bounds["x_max"])
    cy = 0.5 * (bounds["y_min"] + bounds["y_max"])
    ld = bpy.data.lights.new("Interior_Area", type="AREA")
    ld.energy = 120.0
    ld.size = 2.0
    lobj = bpy.data.objects.new("Interior_Area", ld)
    lobj.location = (cx, cy, z1 - 0.15)
    link_to_collection(lobj, light_coll)

    b53.clamp_all_materials()
    audit = audit_scene(ply_test_verts)
    out_path = Path(args.output)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    bpy.ops.wm.save_as_mainfile(filepath=str(out_path))
    if args.audit_out:
        Path(args.audit_out).parent.mkdir(parents=True, exist_ok=True)
        Path(args.audit_out).write_text(json.dumps(audit, indent=2), encoding="utf-8")
    print(json.dumps(audit, indent=2))


if __name__ == "__main__":
    main()
