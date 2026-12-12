import json
from unittest.mock import Mock, patch

from PIL import Image

from engine.pipeline.providers.crop_preprocess import crop, prepare_studio_reference
from engine.pipeline.providers.meshy import Meshy
from engine.pipeline.providers.routing import enrich, select_hero_items
from engine.pipeline.providers.tripo import Tripo


def test_meshy(tmp_path):
    image = tmp_path / "crop.png"
    Image.new("RGB", (64, 80)).save(image)
    client = Meshy("test-only")
    client.request = Mock(return_value={"id": "task"})
    assert client.submit(image, "chair modern grey") == "task"
    method, route = client.request.call_args.args
    assert (method, route) == ("POST", "/image-to-3d")
    payload = client.request.call_args.kwargs["json"]
    assert payload["image_url"].startswith("data:image/png;base64,")
    assert payload["should_remesh"] is True
    assert payload["enable_pbr"] is True
    assert payload["target_polycount"] == 6000
    assert payload["texture_prompt"] == "chair modern grey"
    client.request.return_value = {
        "status": "SUCCEEDED",
        "consumed_credits": 25,
        "output": {"model_urls": {"glb": "https://model"}},
    }
    assert client.poll("task") == ("succeeded", "https://model", None, 25)


def test_tripo(tmp_path):
    image = tmp_path / "crop.png"
    Image.new("RGB", (64, 80)).save(image)
    client = Tripo("test-only")
    client.request = Mock(
        side_effect=[
            {"code": 0, "data": {"balance": 120, "frozen": 0}},
            {"code": 0, "data": {"image_token": "token"}},
            {"code": 0, "data": {"task_id": "task"}},
            {
                "code": 0,
                "data": {
                    "status": "success",
                    "output": {"pbr_model": "https://tripo.example/pbr.glb", "rendered_image": "https://tripo.example/prev.png"},
                    "consumed_credit": 25,
                },
            },
        ]
    )
    assert client.check_balance() == 120
    assert client.submit(image, "chair") == "task"
    upload_call, task_call = client.request.call_args_list[1], client.request.call_args_list[2]
    assert upload_call.args == ("POST", "/upload")
    assert task_call.args == ("POST", "/task")
    assert task_call.kwargs["json"]["file"]["file_token"] == "token"
    assert client.poll("task") == ("success", "https://tripo.example/pbr.glb", "https://tripo.example/prev.png", 25)


def test_tripo_zero_balance_graceful_fallback_to_fast(tmp_path, monkeypatch):
    monkeypatch.setenv("TRIPO_API_KEY", "test-only")
    photo = tmp_path / "room.png"
    Image.new("RGB", (640, 480), color=(180, 180, 180)).save(photo)
    scene = {
        "furniture": [
            {"id": "sofa_1", "category": "sofa", "bbox_uv": [0.1, 0.4, 0.6, 0.9], "style_notes": "blue linen sofa"},
        ]
    }
    fake_tripo = Tripo("test-only")
    fake_tripo.request = Mock(return_value={"code": 0, "data": {"balance": 0, "frozen": 0}})
    fake_tripo.submit = Mock(side_effect=AssertionError("submit must not be called when balance is 0"))

    with patch("engine.pipeline.providers.routing.selected_provider", return_value=fake_tripo):
        report = enrich(scene, tmp_path, [photo], "hero", "tripo", max_credits=90, use_studio_ref=False)
    assert scene["quality_applied"] == "fast"
    assert report["quality_applied"] == "fast"
    assert report["reason"] == "insufficient_credits"
    assert report["balance_before"] == 0
    assert report["items"] == []
    assert report["skipped"][0]["reason"] == "insufficient_balance_0"
    assert fake_tripo.submit.call_count == 0


def test_no_key(monkeypatch):
    for provider in ("meshy", "tripo"):
        monkeypatch.delenv(provider.upper() + "_API_KEY", raising=False)
        scene = {"furniture": []}
        report = enrich(scene, None, None, "hero", provider)
        assert scene["quality_applied"] == "fast"
        assert report["reason"] == "missing_provider_key"


def test_crop(tmp_path):
    src = tmp_path / "reference.png"
    Image.new("RGB", (640, 480)).save(src)
    output = crop(src, [0, 0.1, 0.3, 0.7], tmp_path / "out.png")
    with Image.open(output) as im:
        assert im.width == im.height and im.width < 480


def test_studio_ref_fallback(tmp_path, monkeypatch):
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    src = tmp_path / "room.png"
    Image.new("RGB", (640, 480), color=(200, 190, 180)).save(src)
    item = {"id": "armchair_1", "category": "armchair", "bbox_uv": [0.2, 0.3, 0.6, 0.8]}
    ref_path, mode = prepare_studio_reference(src, item, tmp_path / "out", use_studio_ref=True)
    assert ref_path.is_file()
    assert mode == "raw_crop_fallback"


def test_routing_skips_rectilinear_items():
    scene = {
        "furniture": [
            {"id": "tv_cabinet", "category": "tv_cabinet", "bbox_uv": [0.5, 0.5, 1.0, 1.0]},
            {"id": "tv", "category": "tv", "bbox_uv": [0.7, 0.2, 1.0, 0.6]},
            {"id": "radiator", "category": "radiator", "bbox_uv": [0.1, 0.5, 0.4, 0.7]},
            {"id": "curtain", "category": "curtain", "bbox_uv": [0.0, 0.1, 0.5, 0.9]},
            {"id": "pillow", "category": "pillow_set", "bbox_uv": [0.0, 0.6, 0.2, 0.8]},
            {"id": "armchair", "category": "armchair", "bbox_uv": [0.4, 0.5, 0.6, 0.85]},
            {"id": "sofa", "category": "sofa", "bbox_uv": [0.0, 0.5, 0.3, 1.0]},
            {"id": "plant", "category": "plant", "bbox_uv": [0.55, 0.4, 0.7, 0.6]},
        ]
    }
    picked = [i["id"] for i in select_hero_items(scene, "hero", max_items=3)]
    assert picked == ["sofa", "armchair", "plant"]


def test_budget_guard_and_cache_reuse(tmp_path, monkeypatch):
    monkeypatch.setenv("MESHY_API_KEY", "test-only")
    photo = tmp_path / "room.png"
    Image.new("RGB", (640, 480), color=(180, 180, 180)).save(photo)

    scene = {
        "furniture": [
            {"id": "sofa", "category": "sofa", "bbox_uv": [0.0, 0.5, 0.35, 0.98], "style_notes": "blue sofa"},
            {"id": "chair", "category": "armchair", "bbox_uv": [0.4, 0.5, 0.6, 0.85], "style_notes": "shell chair"},
        ]
    }

    fake_provider = Meshy("test-only")
    fake_provider.check_balance = Mock(return_value=500)
    submit_count = {"n": 0}

    def fake_submit(image, prompt):
        submit_count["n"] += 1
        return f"task_{submit_count['n']}"

    fake_provider.submit = fake_submit
    fake_provider.poll = Mock(return_value=("succeeded", "https://assets.example/model.glb", None, 30))

    def fake_download(url, dest):
        dest.write_bytes(b"glTF" + b"\x00" * 32)

    with patch("engine.pipeline.providers.routing.selected_provider", return_value=fake_provider), patch(
        "engine.pipeline.providers.base.download", side_effect=fake_download
    ):
        # Cap at 35 credits -> only 1 of 2 items (30 credits each) should be submitted
        rep = enrich(scene, tmp_path, [photo], "hero", "meshy", max_credits=35, use_studio_ref=False)
        assert submit_count["n"] == 1
        assert len(rep["skipped"]) == 1
        assert rep["skipped"][0]["id"] == "chair"
        assert (tmp_path / "assets" / "provider_usage.json").is_file()

        # Re-run sofa with identical input -> hits local cache (0 additional submits!)
        rep2 = enrich(scene, tmp_path, [photo], "hero", "meshy", item_id="sofa", max_credits=35, use_studio_ref=False)
        assert submit_count["n"] == 1
        assert rep2["items"][0]["cached"] is True

        # Change style_notes slightly -> writes into new content-hash slot cleanly without stale-hash crash
        scene["furniture"][0]["style_notes"] = "blue velvet sofa updated"
        rep3 = enrich(scene, tmp_path, [photo], "hero", "meshy", item_id="sofa", max_credits=35, use_studio_ref=False)
        assert submit_count["n"] == 2
        assert rep3["items"][0]["status"] == "ok"
