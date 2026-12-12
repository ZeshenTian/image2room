"""Natural-language room editing translated into schema-validated ScenePatchOp arrays."""
from __future__ import annotations

import copy
import json
import math
import os
from typing import Any

from pydantic import TypeAdapter

from engine.pipeline.vlm.client import complete
from packages.schema.models import Patch, Scene

PATCH_LIST_ADAPTER = TypeAdapter(list[Patch])


def _aabb_xy(item: dict[str, Any]) -> tuple[float, float, float, float]:
    px, py, _ = item["position_world_m"]
    w, d, _ = item["dims_local_m"]
    yaw = math.radians(float(item.get("yaw_deg", 0.0)))
    c, s = abs(math.cos(yaw)), abs(math.sin(yaw))
    hx = 0.5 * (w * c + d * s)
    hy = 0.5 * (w * s + d * c)
    return (px - hx, px + hx, py - hy, py + hy)


def _check_bounds_and_collisions(scene: dict[str, Any]) -> tuple[list[str], list[dict[str, Any]]]:
    warnings: list[str] = []
    collisions: list[dict[str, Any]] = []
    bounds = scene.get("room_layout", {}).get("bounds", {})
    x_min = float(bounds.get("x_min", -10.0))
    x_max = float(bounds.get("x_max", 10.0))
    y_min = float(bounds.get("y_min", -10.0))
    y_max = float(bounds.get("y_max", 10.0))
    z_max = float(bounds.get("z_max", 3.5))

    floor_items: list[tuple[dict[str, Any], tuple[float, float, float, float]]] = []
    for item in scene.get("furniture", []):
        px, py, pz = item["position_world_m"]
        _, _, h = item["dims_local_m"]
        x0, x1, y0, y1 = _aabb_xy(item)
        if pz < -0.005:
            warnings.append(f"{item['id']} clamped to floor (z={pz:.3f}m -> 0.0m)")
            item["position_world_m"][2] = 0.0
        if pz + h > z_max + 0.05:
            warnings.append(f"{item['id']} exceeds ceiling height ({pz + h:.2f}m > {z_max:.2f}m)")
        if x0 < x_min - 0.05 or x1 > x_max + 0.05 or y0 < y_min - 0.05 or y1 > y_max + 0.05:
            warnings.append(f"{item['id']} extends outside room bounds")
        if item.get("support_type", "floor") == "floor":
            floor_items.append((item, (x0, x1, y0, y1)))

    for i in range(len(floor_items)):
        a, (ax0, ax1, ay0, ay1) = floor_items[i]
        for j in range(i + 1, len(floor_items)):
            b, (bx0, bx1, by0, by1) = floor_items[j]
            ox = min(ax1, bx1) - max(ax0, bx0)
            oy = min(ay1, by1) - max(ay0, by0)
            if ox > 0.03 and oy > 0.03:
                collisions.append(
                    {
                        "a": a["id"],
                        "b": b["id"],
                        "overlap_x_m": round(ox, 3),
                        "overlap_y_m": round(oy, 3),
                    }
                )
    return warnings, collisions


def apply_patch_ops(scene: dict[str, Any], raw_ops: list[dict[str, Any]]) -> dict[str, Any]:
    """Validate ScenePatchOp[] via Pydantic, apply atomically to a copy, and run bounds/collision checks."""
    validated = PATCH_LIST_ADAPTER.validate_python(raw_ops)
    ops_out = [op.model_dump(mode="json") for op in validated]

    preview = copy.deepcopy(scene)
    furniture = preview.setdefault("furniture", [])
    surfaces = preview.setdefault("surfaces", {})
    by_id = {it["id"]: it for it in furniture}
    warnings: list[str] = []

    for op in ops_out:
        kind = op["op"]
        if kind == "add":
            new_item = op["value"]
            if new_item["id"] in by_id:
                raise ValueError(f"Duplicate furniture ID in add op: {new_item['id']}")
            furniture.append(new_item)
            by_id[new_item["id"]] = new_item
            continue

        target_id = op["id"]
        if kind == "recolor":
            if target_id == "walls":
                for sk, sv in surfaces.items():
                    if sk.startswith("wall_") and isinstance(sv, dict):
                        sv["color_hex"] = op["value"]
                continue
            if target_id in surfaces and isinstance(surfaces[target_id], dict):
                surfaces[target_id]["color_hex"] = op["value"]
                continue
            if target_id not in by_id:
                raise ValueError(f"Unknown furniture or surface ID: {target_id}")
            by_id[target_id]["primary_color_hex"] = op["value"]
            continue

        if target_id not in by_id:
            raise ValueError(f"Unknown furniture ID: {target_id}")

        if kind == "move":
            by_id[target_id]["position_world_m"] = [round(float(v), 4) for v in op["value"]]
        elif kind == "resize":
            by_id[target_id]["dims_local_m"] = [round(float(v), 4) for v in op["value"]]
        elif kind == "rotate":
            by_id[target_id]["yaw_deg"] = round(float(op["value"]), 2)
        elif kind == "remove":
            furniture[:] = [it for it in furniture if it["id"] != target_id]
            by_id.pop(target_id, None)

    Scene.model_validate(preview)
    b_warnings, collisions = _check_bounds_and_collisions(preview)
    warnings.extend(b_warnings)
    return {
        "ops": ops_out,
        "preview_scene": preview,
        "warnings": warnings,
        "collisions": collisions,
    }


def _scene_summary(scene: dict[str, Any]) -> dict[str, Any]:
    return {
        "bounds": scene.get("room_layout", {}).get("bounds", {}),
        "surfaces": {
            k: {"material_kind": v.get("material_kind"), "color_hex": v.get("color_hex")}
            for k, v in scene.get("surfaces", {}).items()
            if isinstance(v, dict)
        },
        "furniture": [
            {
                "id": it["id"],
                "category": it["category"],
                "position_world_m": it["position_world_m"],
                "dims_local_m": it["dims_local_m"],
                "yaw_deg": it["yaw_deg"],
                "primary_color_hex": it.get("primary_color_hex"),
                "support_type": it.get("support_type", "floor"),
            }
            for it in scene.get("furniture", [])
        ],
    }


def nl_edit_scene(
    instruction: str,
    scene: dict[str, Any],
    *,
    provider: str | None = None,
) -> dict[str, Any]:
    """Translate a natural-language room editing prompt into validated ScenePatchOp[] + preview."""
    text = (instruction or "").strip()
    if not text:
        raise ValueError("Edit instruction must be non-empty")

    summary = _scene_summary(scene)
    prompt = (
        "You are a 3D interior room editor. Translate the user's natural-language instruction into a JSON object "
        'with keys "ops" (an array of atomic ScenePatchOp objects) and "summary" (short 1-sentence confirmation).\n'
        "Allowed op formats ONLY:\n"
        '  {"op": "move", "id": "<existing_furniture_id>", "value": [x, y, z]}\n'
        '  {"op": "resize", "id": "<existing_furniture_id>", "value": [w, d, h]}\n'
        '  {"op": "rotate", "id": "<existing_furniture_id>", "value": yaw_deg}\n'
        '  {"op": "recolor", "id": "<furniture_id|walls|floor|ceiling|wall_0..>", "value": "#RRGGBB"}\n'
        '  {"op": "remove", "id": "<existing_furniture_id>"}\n'
        '  {"op": "add", "value": {"id": "<slug>", "category": "<cat>", "position_world_m": [x,y,z], '
        '"dims_local_m": [w,d,h], "yaw_deg": 0, "primary_color_hex": "#RRGGBB", "support_type": "floor"}}\n'
        "Rules: keep all moved/added floor items inside room bounds with z=0 and avoid colliding with existing items. "
        "Use exact IDs from the scene below.\n\n"
        f"CURRENT SCENE:\n{json.dumps(summary, indent=2)}\n\n"
        f"USER INSTRUCTION:\n{text}\n"
    )
    schema = {
        "type": "object",
        "additionalProperties": False,
        "required": ["ops", "summary"],
        "properties": {
            "summary": {"type": "string"},
            "ops": {
                "type": "array",
                "items": {
                    "type": "object",
                    "required": ["op"],
                    "properties": {
                        "op": {"type": "string", "enum": ["move", "resize", "rotate", "recolor", "remove", "add"]},
                        "id": {"type": "string"},
                        "value": {},
                    },
                },
            },
        },
    }

    parsed, meta = complete(prompt, [], provider=provider or os.getenv("IMAGE2ROOM_VLM", "gemini"), schema=schema)
    raw_ops = parsed.get("ops") if isinstance(parsed, dict) else None
    if not isinstance(raw_ops, list):
        raise ValueError("VLM response did not contain a valid ops array")
    result = apply_patch_ops(scene, raw_ops)
    result["summary"] = str(parsed.get("summary") or f"Applied {len(result['ops'])} edit(s).")
    result["usage"] = meta
    return result
