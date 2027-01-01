"""FastAPI Local Studio server route, NL edit, SSE streaming, and security tests."""
import json
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient

from engine.pipeline.studio_server import create_app


def _seed_demo(demos_dir: Path):
    room_dir = demos_dir / "modern-living"
    room_dir.mkdir(parents=True, exist_ok=True)
    spec = {
        "schema_version": "scene_spec.v1",
        "room_layout": {
            "polygon_xy_m": [[-1.8, 0.0], [1.8, 0.0], [1.8, 4.3], [-1.8, 4.3]],
            "bounds": {"x_min": -1.8, "x_max": 1.8, "y_min": 0.0, "y_max": 4.3, "z_min": 0.0, "z_max": 2.6},
        },
        "camera": {"lens_mm_36": 24.0},
        "surfaces": {
            "wall_0": {"material_kind": "white_plaster", "color_hex": "#F5F3EE"},
            "floor": {"material_kind": "herringbone", "color_hex": "#B68C5C"},
        },
        "furniture": [
            {
                "id": "sofa_blue",
                "category": "sofa",
                "position_world_m": [-1.3, 2.4, 0.0],
                "dims_local_m": [1.9, 0.85, 0.78],
                "yaw_deg": -90.0,
                "primary_color_hex": "#1B589B",
                "support_type": "floor",
            }
        ],
    }
    (room_dir / "scene_spec.json").write_text(json.dumps(spec), encoding="utf-8")
    (room_dir / "room.glb").write_bytes(b"glTF" + b"\x00" * 16)
    (demos_dir / "rooms.json").write_text(
        json.dumps({"rooms": [{"id": "modern-living", "title": "Modern Living", "baseUrl": "./demos/modern-living"}]}),
        encoding="utf-8",
    )


def test_health_and_rooms(tmp_path):
    demos = tmp_path / "demos"
    ws = tmp_path / "ws"
    _seed_demo(demos)
    app = create_app(workspace_dir=ws, demos_dir=demos, static_dist_dir=tmp_path / "no-dist")
    client = TestClient(app)

    r = client.get("/api/health")
    assert r.status_code == 200
    body = r.json()
    assert body["ok"] is True
    assert body["mode"] == "local-studio"

    r_rooms = client.get("/api/rooms")
    assert r_rooms.status_code == 200
    assert r_rooms.json()["rooms"][0]["id"] == "modern-living"


def test_nl_edit_and_rebake_sse_contract(tmp_path):
    demos = tmp_path / "demos"
    ws = tmp_path / "ws"
    _seed_demo(demos)
    app = create_app(workspace_dir=ws, demos_dir=demos, static_dist_dir=tmp_path / "no-dist")
    client = TestClient(app)

    fake_vlm = (
        {"summary": "Recolored sofa to olive green.", "ops": [{"op": "recolor", "id": "sofa_blue", "value": "#556B2F"}]},
        {"provider": "gemini", "model": "mock"},
    )
    with patch("engine.pipeline.vlm.nl_editor.complete", return_value=fake_vlm):
        r = client.post("/api/rooms/modern-living/nl-edit", json={"instruction": "Make the sofa olive green"})
    assert r.status_code == 200
    data = r.json()
    assert data["ops"][0]["value"] == "#556B2F"
    assert data["preview_scene"]["furniture"][0]["primary_color_hex"] == "#556B2F"

    def fake_bake(blender, spec_path, out_dir, samples=48):
        (out_dir / "room.glb").write_bytes(b"glTF" + b"\x00" * 16)

    with patch("engine.pipeline.cli.bake_scene", side_effect=fake_bake), patch(
        "engine.pipeline.studio_server.discover", return_value="/usr/bin/blender"
    ):
        r_rb = client.post("/api/rooms/modern-living/rebake", json={"scene_spec": data["preview_scene"]})
        assert r_rb.status_code == 200
        job_id = r_rb.json()["job_id"]
        with client.stream("GET", f"/api/jobs/{job_id}/events") as stream:
            payload = "".join(chunk for chunk in stream.iter_text())
        assert "event: completed" in payload
        assert "Dual lightmaps and GLB rebuilt" in payload


def test_path_traversal_blocked(tmp_path):
    app = create_app(workspace_dir=tmp_path / "ws", demos_dir=tmp_path / "demos", static_dist_dir=tmp_path / "no-dist")
    client = TestClient(app)
    assert client.get("/local-rooms/..%2Fetc/passwd").status_code in (400, 404)
    assert client.get("/api/rooms/bad..id/nl-edit").status_code in (400, 404, 405)


def test_mode_probe_does_not_wait_for_blender(tmp_path):
    client = TestClient(create_app(workspace_dir=tmp_path, static_dist_dir=tmp_path / "no-dist"))
    with patch("engine.pipeline.studio_server._detect_blender_info") as detect:
        assert client.get("/api/health?probe=1").json() == {"ok": True, "mode": "local-studio"}
        detect.assert_not_called()


def test_viewer_only_serves_room_files(tmp_path):
    room = tmp_path / "first-room"
    room.mkdir()
    (room / "camera.json").write_text("{}")
    (room / "proposals.json").write_text("{}")
    (room / "room.glb").write_bytes(b"glTF")
    (room / "before.jpg").symlink_to("proposals.json")
    (tmp_path / "alias").symlink_to(room, target_is_directory=True)
    client = TestClient(create_app(workspace_dir=tmp_path, static_dist_dir=tmp_path / "no-dist"))
    for path in ["first-room/proposals.json", "first-room/before.jpg", "alias/camera.json"]:
        assert client.get("/local-rooms/" + path).status_code == 404
    resp = client.get("/local-rooms/first-room/camera.json", headers={"Origin": "https://example.org"})
    assert resp.json() == {}
    assert "access-control-allow-origin" not in resp.headers
    (room / "scene_spec.json").symlink_to("proposals.json")
    for name in ["alias", "first-room"]:
        assert client.post(f"/api/rooms/{name}/apply-ops", json={"ops": []}).status_code == 404
    assert not [r for r in client.get("/api/rooms").json()["rooms"] if r["source"] == "local"]


def test_photo_validation_before_creating_workspace_files(tmp_path):
    client = TestClient(create_app(workspace_dir=tmp_path))
    photo = Path("apps/studio/public/demos/cozy-bedroom/before.jpg").read_bytes()
    good = ("files", ("room.jpg", photo, "image/jpeg"))
    assert client.post("/api/build", files=[good], headers={"Origin": "https://example.org"}).status_code == 403
    for invalid in [("bad.jpg", b"broken", "image/jpeg"), ("room.png", photo, "image/png"),
                    ("room.jpg", photo, "text/plain")]:
        assert client.post("/api/build", files=[("files", invalid)]).status_code == 400
    assert client.post("/api/build", files=[good, good]).status_code == 400
    assert not list(tmp_path.iterdir())
    with patch("engine.pipeline.studio_server.threading"):
        response = client.post("/api/build", files=[good], headers={"Origin": "http://testserver"})
    assert response.status_code == 200
    room = tmp_path / response.json()["room_id"]
    assert (room / "source/view_00.jpg").read_bytes() == photo
