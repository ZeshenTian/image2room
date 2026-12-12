"""Tests for natural-language room editing, patch validation, and collision checks."""
from unittest.mock import patch

import pytest
from pydantic import ValidationError

from engine.pipeline.vlm.nl_editor import apply_patch_ops, nl_edit_scene


def _sample_scene():
    return {
        "schema_version": "scene_spec.v1",
        "room_layout": {
            "polygon_xy_m": [[-2.0, 0.0], [2.0, 0.0], [2.0, 4.0], [-2.0, 4.0]],
            "bounds": {"x_min": -2.0, "x_max": 2.0, "y_min": 0.0, "y_max": 4.0, "z_min": 0.0, "z_max": 2.6},
        },
        "camera": {"lens_mm_36": 24.0},
        "surfaces": {
            "wall_0": {"material_kind": "white_plaster", "color_hex": "#EAE6DF"},
            "wall_1": {"material_kind": "white_plaster", "color_hex": "#EAE6DF"},
            "floor": {"material_kind": "herringbone", "color_hex": "#B68C5C"},
            "ceiling": {"material_kind": "white_plaster", "color_hex": "#F5F5F2"},
        },
        "furniture": [
            {
                "id": "sofa_1",
                "category": "sofa",
                "position_world_m": [-1.2, 2.0, 0.0],
                "dims_local_m": [1.8, 0.85, 0.8],
                "yaw_deg": -90.0,
                "primary_color_hex": "#1A5699",
                "support_type": "floor",
            },
            {
                "id": "chair_1",
                "category": "armchair",
                "position_world_m": [0.8, 2.5, 0.0],
                "dims_local_m": [0.7, 0.7, 0.8],
                "yaw_deg": 180.0,
                "primary_color_hex": "#ECEAE4",
                "support_type": "floor",
            },
        ],
    }


def test_apply_valid_patch_ops_and_surface_recolor():
    scene = _sample_scene()
    res = apply_patch_ops(
        scene,
        [
            {"op": "recolor", "id": "sofa_1", "value": "#3B6E5C"},
            {"op": "recolor", "id": "walls", "value": "#E6DDD0"},
            {"op": "rotate", "id": "chair_1", "value": 145.0},
            {"op": "move", "id": "chair_1", "value": [0.6, 2.6, 0.0]},
        ],
    )
    assert res["collisions"] == []
    assert res["warnings"] == []
    # Original scene must remain untouched
    assert scene["furniture"][0]["primary_color_hex"] == "#1A5699"
    preview = res["preview_scene"]
    assert preview["furniture"][0]["primary_color_hex"] == "#3B6E5C"
    assert preview["surfaces"]["wall_0"]["color_hex"] == "#E6DDD0"
    assert preview["surfaces"]["wall_1"]["color_hex"] == "#E6DDD0"
    assert preview["furniture"][1]["yaw_deg"] == 145.0


def test_apply_patch_detects_collision_and_bounds():
    scene = _sample_scene()
    res = apply_patch_ops(scene, [{"op": "move", "id": "chair_1", "value": [-1.1, 2.0, 0.0]}])
    assert len(res["collisions"]) == 1
    assert {res["collisions"][0]["a"], res["collisions"][0]["b"]} == {"sofa_1", "chair_1"}

    res_oob = apply_patch_ops(scene, [{"op": "move", "id": "chair_1", "value": [2.4, 2.0, -0.2]}])
    assert any("outside room bounds" in w for w in res_oob["warnings"])
    assert any("clamped to floor" in w for w in res_oob["warnings"])
    assert res_oob["preview_scene"]["furniture"][1]["position_world_m"][2] == 0.0


def test_apply_patch_rejects_invalid_schema_and_unknown_ids():
    scene = _sample_scene()
    with pytest.raises(ValidationError):
        apply_patch_ops(scene, [{"op": "recolor", "id": "sofa_1", "value": "not-a-hex"}])
    with pytest.raises(ValueError, match="Unknown furniture"):
        apply_patch_ops(scene, [{"op": "move", "id": "ghost_table", "value": [0.0, 1.0, 0.0]}])


def test_nl_edit_scene_vlm_contract():
    scene = _sample_scene()
    fake_vlm = (
        {
            "summary": "Changed sofa to warm terracotta and added a small oak coffee table.",
            "ops": [
                {"op": "recolor", "id": "sofa_1", "value": "#B85D3B"},
                {
                    "op": "add",
                    "value": {
                        "id": "coffee_table_new",
                        "category": "coffee_table",
                        "position_world_m": [0.0, 2.0, 0.0],
                        "dims_local_m": [0.9, 0.55, 0.42],
                        "yaw_deg": 0.0,
                        "primary_color_hex": "#A87948",
                        "support_type": "floor",
                    },
                },
            ],
        },
        {"provider": "gemini", "model": "mock"},
    )
    with patch("engine.pipeline.vlm.nl_editor.complete", return_value=fake_vlm):
        out = nl_edit_scene("Make the sofa terracotta and add a coffee table", scene)
    assert len(out["ops"]) == 2
    assert out["collisions"] == []
    assert any(it["id"] == "coffee_table_new" for it in out["preview_scene"]["furniture"])
    assert out["preview_scene"]["furniture"][0]["primary_color_hex"] == "#B85D3B"
