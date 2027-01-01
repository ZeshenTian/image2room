import hashlib
import json
from pathlib import Path

from scripts.audit_assets import check


def test_inventory_matches_public_inputs():
    records = json.loads(Path("docs/asset-inventory.json").read_text())
    errors, holds = check(Path("."), records)
    assert not errors
    assert records["examples/first-room/proposals.json"]["status"] == "documented"
    assert records["apps/studio/public/demos/cozy-bedroom/before.jpg"]["status"] == "documented"


def test_inventory_reports_outstanding_rights_and_untracked_media(tmp_path):
    name = "examples/first-room/proposals.json"
    path = tmp_path / name
    path.parent.mkdir(parents=True)
    path.write_bytes(b"{}")
    records = {name: dict(source="fixture", sha256=hashlib.sha256(path.read_bytes()).hexdigest(), status="hold")}
    assert check(tmp_path, records) == ([], [name])
    path.write_bytes(b"[]")
    (path.parent / "hidden.glb").write_bytes(b"test")
    errors, _ = check(tmp_path, records)
    assert len(errors) == 2
    assert any("hidden.glb" in e for e in errors)
    assert any("Digest" in e for e in errors)


def test_demo_rooms_only_use_procedural_assets():
    root = Path("apps/studio/public/demos")
    for room in json.loads((root / "rooms.json").read_bytes())["rooms"]:
        folder = root / room["id"]
        spec = json.loads((folder / "scene_spec.json").read_bytes())
        assert spec["quality_applied"] == "fast"
        assert all(not item.get("asset_path") and not item.get("asset_provider")
                   for item in spec["furniture"])
        assert room["metrics"] == {"glbMb": round((folder / "room.glb").stat().st_size / 1_000_000, 3)}
