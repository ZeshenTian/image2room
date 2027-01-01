"""Keyless layout, failure modes, and v1 compatibility. No network or Blender needed."""
import hashlib
import json
from pathlib import Path
import sys
from unittest.mock import patch

import jsonschema
import pytest

from engine.pipeline import cli
from packages.schema.models import Scene

DEMOS = Path("apps/studio/public/demos")
PHOTO = DEMOS / "cozy-bedroom/before.jpg"
INPUT = Path("examples/first-room/proposals.json")
SCHEMA = json.loads(Path("packages/schema/scene_spec.v1.schema.json").read_text())


@pytest.fixture(autouse=True)
def no_services(monkeypatch):
    for name in ("GEMINI_API_KEY", "OPENAI_API_KEY", "OPENROUTER_API_KEY",
                 "TRIPO_API_KEY", "MESHY_API_KEY", "IMAGE2ROOM_ASSET_ENDPOINT", "IMAGE2ROOM_VLM"):
        monkeypatch.delenv(name, raising=False)
    with patch("subprocess.run", side_effect=AssertionError("unexpected worker or vision process")), \
         patch("engine.pipeline.providers.routing.selected_provider", side_effect=AssertionError("asset lookup")), \
         patch("socket.socket.connect", side_effect=AssertionError("unexpected network")):
        yield


def run_build(output, photo=PHOTO, proposals=INPUT, *, dry=True):
    argv = ["image2room", "build", str(photo), "--out", str(output), "--geometry", "lite", "--quality", "fast"]
    if proposals is not None:
        argv.extend(["--reuse-proposals", str(proposals)])
    if dry:
        argv.append("--dry-run-assets")
    with patch.object(sys, "argv", argv):
        cli.main()


def read_scene(path):
    raw = json.loads(path.read_text())
    jsonschema.validate(raw, SCHEMA)
    spec = Scene.model_validate(raw)
    assert spec.model_dump(mode="json") == raw
    assert spec.furniture
    return spec


def test_first_room_solves_fresh_and_tracks_an_edit(tmp_path):
    data = json.loads(INPUT.read_text())
    assert hashlib.sha256(PHOTO.read_bytes()).hexdigest() == data["source_image_sha256"]
    assert {p.name for p in INPUT.parent.iterdir() if not p.name.startswith(".")} == {"README.md", "proposals.json"}
    assert "furniture" not in data and "room_layout" not in data
    run_build(tmp_path / "original")
    assert (tmp_path / "original/proposals.json").read_bytes() == INPUT.read_bytes()
    scene = read_scene(tmp_path / "original/scene_spec.json")
    assert scene.walkability_precheck["ok"]
    assert {f.id for f in scene.furniture} == {f["id"] for f in data["furniture_proposals"]}
    assert not any(hasattr(f, "asset_path") for f in scene.furniture)
    chair = next(f for f in data["furniture_proposals"] if f["id"] == "reading_chair")
    chair["ground_uv"][0] -= 0.06
    changed = tmp_path / "edited.json"
    changed.write_text(json.dumps(data))
    run_build(tmp_path / "edited", proposals=changed)
    updated = read_scene(tmp_path / "edited/scene_spec.json")
    def x(s):
        return next(f for f in s.furniture if f.id == "reading_chair").position_world_m[0]
    assert x(scene) - x(updated) > 0.05


@pytest.mark.parametrize("bad", [None, "broken", "[]", "{}", '{"geometry": [1]}',
                                 '{"geometry":{"openings":[null]}}',
                                 '{"geometry":{"width_m": "oops"}}', '{"furniture_proposals": [null]}',
                                 '{"furniture_proposals": [{"id": "chair"}]}'])
def test_missing_or_invalid_annotations_fail_locally(tmp_path, bad, capsys):
    path = tmp_path / "broken.json"
    if bad is not None:
        path.write_text(bad)
    with pytest.raises(SystemExit) as exc:
        run_build(tmp_path / "out", proposals=path)
    assert exc.value.code == 2
    assert "--reuse-proposals" in capsys.readouterr().err
    assert not (tmp_path / "out/scene_spec.json").exists()


@pytest.mark.parametrize("bad", [0, -1, "NaN", "Infinity", None])
def test_invalid_annotation_dimensions_fail_before_blender(tmp_path, bad, capsys):
    data = json.loads(INPUT.read_text())
    data["furniture_proposals"][0]["estimated_dims_m"]["height"] = bad
    path = tmp_path / "wrong-dimensions.json"
    path.write_text(json.dumps(data))
    with patch.object(cli, "discover", side_effect=AssertionError("unexpected Blender lookup")):
        with pytest.raises(SystemExit):
            run_build(tmp_path / "out", proposals=path, dry=False)
    assert "furniture_proposals[0]" in capsys.readouterr().err


def test_wrong_photo_does_not_reuse_sample_or_call_vision(tmp_path, capsys):
    # A valid JPEG, byte-distinct from the pinned input.
    second = tmp_path / "other.jpg"
    second.write_bytes(PHOTO.read_bytes() + b"other")
    with pytest.raises(SystemExit) as exc:
        run_build(tmp_path / "out", photo=second)
    assert exc.value.code == 2
    assert "does not match" in capsys.readouterr().err


def test_existing_unbound_proposals_are_still_supported(tmp_path):
    data = json.loads(INPUT.read_text())
    del data["source_image_sha256"]
    path = tmp_path / "unbound.json"
    path.write_text(json.dumps(data))
    run_build(tmp_path / "out", proposals=path)
    read_scene(tmp_path / "out/scene_spec.json")


def test_no_implicit_sample_or_charge_on_unconfigured_build(tmp_path, capsys):
    with pytest.raises(SystemExit) as exc:
        run_build(tmp_path / "out", proposals=None, dry=False)
    assert exc.value.code == 2
    message = capsys.readouterr().err
    assert "GEMINI_API_KEY" in message and "--reuse-proposals" in message


def test_missing_blender_precedes_bake(tmp_path, capsys):
    with patch("engine.pipeline.blender.shutil.which", return_value=None), \
         patch("engine.pipeline.blender.Path.is_file", return_value=False):
        with pytest.raises(SystemExit) as exc:
            run_build(tmp_path / "out", dry=False)
    assert exc.value.code == 2
    assert "BLENDER_BIN" in capsys.readouterr().err


@pytest.mark.parametrize("name,count", [("cozy-bedroom", 13), ("hotel-suite", 27), ("modern-living", 13)])
def test_demo_v1_extensions_survive_roundtrip(name, count):
    scene = read_scene(DEMOS / name / "scene_spec.json")
    assert len(scene.furniture) == count
    assert "quality_applied" in scene.model_extra
    assert len({f.id for f in scene.furniture}) == count


def test_lightmaps_must_contain_two_distinct_bakes(tmp_path):
    from PIL import Image

    day = tmp_path / "lightmap_day.webp"
    evening = tmp_path / "lightmap_evening.webp"
    for path in [day, evening]:
        Image.new("RGB", (32, 32), "black").save(path, lossless=True)
    with pytest.raises(ValueError, match="lightmap_day"):
        cli.check_lightmaps(tmp_path)
    for path in [day, evening]:
        Image.new("RGB", (32, 32), "white").save(path, lossless=True)
    with pytest.raises(ValueError, match="identical"):
        cli.check_lightmaps(tmp_path)
    Image.new("RGB", (16, 16), "gold").save(evening, lossless=True)
    with pytest.raises(ValueError, match="size"):
        cli.check_lightmaps(tmp_path)
    Image.new("RGB", (32, 32), "gold").save(evening, lossless=True)
    cli.check_lightmaps(tmp_path)


def test_legacy_provider_fields_are_preserved_without_loading_assets():
    data = json.loads((DEMOS / "cozy-bedroom/scene_spec.json").read_bytes())
    data["quality_applied"] = "hero"
    data["furniture"][0].update(asset_provider="meshy", asset_path="assets/example/model.glb")
    restored = Scene.model_validate_json(Scene.model_validate(data).model_dump_json())
    assert restored.model_extra["quality_applied"] == "hero"
    assert restored.furniture[0].asset_provider == "meshy"
    assert restored.furniture[0].asset_path == "assets/example/model.glb"
