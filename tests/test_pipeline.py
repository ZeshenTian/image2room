import ast
import json
from pathlib import Path
from unittest.mock import MagicMock, patch

import numpy as np
import pytest
from PIL import Image
from pydantic import TypeAdapter, ValidationError

from engine.pipeline.blender import discover
from engine.pipeline.geometry.lite_perspective import estimate
from engine.pipeline.layout_solver import solve_scene_layout
from engine.pipeline.triage import inspect_views
from engine.pipeline.vlm.client import complete
from engine.pipeline.vlm.extract_furniture import _normalize_bbox_uv
from packages.schema.models import Patch, Scene


def test_licenses():
    roots = [Path("packages"), Path("engine/pipeline")]
    for root in roots:
        for path in root.rglob("*.py"):
            for node in ast.walk(ast.parse(path.read_text())):
                if isinstance(node, ast.Import):
                    assert all(alias.name.split(".")[0] not in {"bpy", "bmesh"} for alias in node.names)
                if isinstance(node, ast.ImportFrom):
                    assert (node.module or "").split(".")[0] not in {"bpy", "bmesh"}


@pytest.fixture
def image(tmp_path):
    p = tmp_path / "room.png"
    pixels = np.random.default_rng(17).integers(0,255,(600,800),dtype=np.uint8)
    Image.fromarray(pixels).save(p)
    return p


def test_triage(image):
    inspect_views([image])
    with Image.open(image) as src:
        src.paste(255,(0,300,800,311))
        src.save(image)
    with pytest.raises(ValueError, match="collage"):
        inspect_views([image])
    Image.new("RGB",(800,600)).save(image)
    with pytest.raises(ValueError, match="blur"):
        inspect_views([image])


def test_scene(image):
    layout, cam = estimate(image, {})
    scene = solve_scene_layout(layout, [cam], None, {})
    scene.pop("_walk_debug")
    assert Scene.model_validate(scene).room_layout.bounds["z_max"] > 2
    assert scene["walkability_precheck"]["ok"]


def test_patch_shape():
    with pytest.raises(ValidationError):
        TypeAdapter(Patch).validate_python(dict(op="resize",id="chair",value=[1,0,-1]))
    assert _normalize_bbox_uv([800,900,200,100]) == [.2,.1,.8,.9]


@pytest.mark.parametrize("provider", ["openai","openrouter","gemini"])
def test_vision_contract(provider, monkeypatch):
    monkeypatch.setenv(provider.upper()+"_API_KEY","example")
    payload = ({"candidates":[{"content":{"parts":[{"text":"{}"}]}}]}
               if provider=="gemini" else {"choices":[{"message":{"content":"{}"}}]})
    with patch("urllib.request.urlopen") as op:
        op.return_value.__enter__.return_value.read.return_value=json.dumps(payload)
        value, meta=complete("Inspect",["fakeimage"],provider)
        request=op.call_args.args[0]
        assert "fakeimage" in request.data.decode()
        assert "example" not in request.full_url
        assert value=={} and meta["provider"]==provider
        assert op.call_args.kwargs["timeout"]==300


def test_coincident_furniture_separates(image):
    layout, camera = estimate(image, {})
    prop = dict(category="chair", asset_tier="hard_surface_bpy", bbox_uv=[.3,.3,.7,.8],
                anchor_uv=[.5,.8], support_type="floor", estimated_dims_m=dict(width=.5,depth=.5,height=.8))
    data = {"furniture_proposals":[dict(prop,id="left_chair"),dict(prop,id="right_chair")]}
    result = solve_scene_layout(layout,[camera],None,data)
    a,b = result["furniture"]
    pa,pb = a["position_world_m"],b["position_world_m"]
    assert max(abs(pa[i]-pb[i]) for i in (0,1)) >= .5


def test_published_schema(image):
    import jsonschema
    layout, cam = estimate(image,{})
    scene = solve_scene_layout(layout,[cam],None,{})
    scene.pop("_walk_debug")
    schema = json.loads(Path("packages/schema/scene_spec.v1.schema.json").read_text())
    jsonschema.validate(scene,schema)
    with pytest.raises(jsonschema.ValidationError):
        jsonschema.validate({**scene,"schema_version":"unknown"},schema)


def test_lite_ground_uv_and_diagonal_facing(image):
    layout, cam = estimate(image, {"geometry": {"width_m": 4.0, "depth_m": 4.6, "height_m": 2.65, "horizon_v": 0.52}})
    data = {
        "furniture_proposals": [
            {
                "id": "accent_chair",
                "category": "armchair",
                "asset_tier": "hard_surface_bpy",
                "bbox_uv": [0.45, 0.50, 0.62, 0.86],
                "anchor_uv": [0.53, 0.64],
                "ground_uv": [0.53, 0.86],
                "estimated_dims_m": {"width": 0.65, "depth": 0.65, "height": 0.82},
                "support_type": "floor",
                "wall_snap_hint": "free_standing",
                "facing_in_image": "towards_front_left",
            }
        ]
    }
    scene = solve_scene_layout(layout, [cam], None, data)
    chair = scene["furniture"][0]
    # Ground-plane intersection places chair forward of the 4.6m back wall, and angled ~148 deg toward front-left
    assert chair["position_world_m"][1] < 4.1
    assert 130.0 <= chair["yaw_deg"] <= 165.0
    assert "facing:towards_front_left" in chair["constraints_applied"]


def test_tv_cabinet_window_corner_clearance_and_length_cap(image):
    layout, cam = estimate(
        image,
        {
            "geometry": {
                "width_m": 3.6,
                "depth_m": 4.3,
                "height_m": 2.6,
                "horizon_v": 0.5,
                "openings": [
                    {"wall_idx": 2, "kind": "window", "u_min": 1.25, "u_max": 3.35, "z_min": 0.9, "z_max": 2.25}
                ],
            }
        },
    )
    data = {
        "furniture_proposals": [
            {
                "id": "tv_cabinet_credenza",
                "category": "tv_cabinet",
                "asset_tier": "hard_surface_bpy",
                "bbox_uv": [0.545, 0.562, 1.0, 1.0],
                "anchor_uv": [0.732, 0.734],
                "estimated_dims_m": {"width": 2.6, "depth": 0.44, "height": 0.5},
                "support_type": "floor",
                "wall_snap_hint": "back_against_wall",
                "wall_side_in_image": "right_wall",
                "facing_in_image": "towards_left",
            }
        ]
    }
    scene = solve_scene_layout(layout, [cam], None, data)
    cab = scene["furniture"][0]
    assert cab["dims_local_m"][0] <= 2.30
    # Must stay at least 0.22m clear of the back window wall (y_max = 4.3)
    assert cab["position_world_m"][1] + 0.5 * cab["dims_local_m"][0] <= 4.3 - 0.22
    assert "window_corner_clear" in cab["constraints_applied"]
