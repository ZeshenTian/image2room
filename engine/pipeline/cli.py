"""Local photo-to-room build, refine, and rebake entry point."""
import argparse
import hashlib
import json
import math
from pathlib import Path
import subprocess
import sys

from .blender import discover, run_worker
from .geometry.lite_perspective import estimate
from .layout_solver import solve_scene_layout
from .providers.routing import enrich
from .triage import inspect_views
from .vlm.client import require_api_key

ROOT = Path(__file__).resolve().parent
NODE = ROOT.parent / "node_tools"


def read_proposals(path: Path, photos: list[Path]) -> tuple[dict, bytes]:
    """Validate reusable input before writing files or starting any service."""
    try:
        raw = path.read_bytes()
        data = json.loads(raw.decode("utf-8"))
    except (OSError, ValueError) as exc:
        raise ValueError(f"--reuse-proposals: cannot read {path.name} as UTF-8 JSON") from exc
    if not isinstance(data, dict) or not isinstance(data.get("furniture_proposals", []), list):
        raise ValueError("--reuse-proposals: expected a JSON object with a furniture_proposals array")
    # Old, unbound VLM outputs and geometry-only inputs remain valid.
    if "furniture_proposals" not in data and not data.get("geometry"):
        raise ValueError("--reuse-proposals: missing furniture_proposals or geometry")
    geometry = data.get("geometry", {})
    if geometry is None and "source_image_sha256" not in data:
        geometry = {}
    try:
        if not isinstance(geometry, dict) or not isinstance(geometry.get("openings", []), list):
            raise ValueError
        if not all(isinstance(op, dict) for op in geometry.get("openings", [])):
            raise ValueError
        for field in ("width_m", "depth_m", "height_m", "horizon_v"):
            if field in geometry:
                value = float(geometry[field])
                if not math.isfinite(value) or (field != "horizon_v" and value <= 0):
                    raise ValueError
    except (TypeError, ValueError, OverflowError) as exc:
        raise ValueError("--reuse-proposals: check geometry dimensions, horizon_v and openings") from exc
    if "source_image_sha256" in data:
        if len(photos) != 1 or data["source_image_sha256"] != hashlib.sha256(photos[0].read_bytes()).hexdigest():
            raise ValueError("--reuse-proposals: photo does not match source_image_sha256. "
                             "Use the original, unmodified example photo or matching annotations.")
        if not data.get("furniture_proposals"):
            raise ValueError("--reuse-proposals: missing furniture_proposals for the annotated photo")
    ids = set()
    for index, item in enumerate(data.get("furniture_proposals", [])):
        error = f"--reuse-proposals: invalid furniture_proposals[{index}]"
        if not isinstance(item, dict) or not all(
            isinstance(item.get(key), str) and item[key].strip() for key in ("id", "category")
        ):
            raise ValueError(f"{error}: expected id and category")
        if item["id"] in ids:
            raise ValueError(f"{error}: duplicate id")
        ids.add(item["id"])
        try:
            int(item.get("view_index") or 0)
            for field, size in (("anchor_uv", 2), ("bbox_uv", 4), ("ground_uv", 2)):
                if field == "ground_uv" and item.get(field) is None:
                    continue
                if not isinstance(item[field], list) or len(item[field]) < size:
                    raise ValueError
                if not all(math.isfinite(float(v)) for v in item[field][:size]):
                    raise ValueError
            for field in ("width", "depth", "height"):
                value = float(item["estimated_dims_m"][field])
                if not math.isfinite(value) or value <= 0:
                    raise ValueError
        except (KeyError, ValueError, TypeError, OverflowError) as exc:
            raise ValueError(f"{error}: check view_index, anchor_uv, bbox_uv, ground_uv and estimated_dims_m") from exc
    return data, raw


def build(args):
    photos = [Path(path).resolve() for path in args.images]
    if args.geometry == "lite" and len(photos) != 1:
        raise ValueError("Use metric geometry to register multiple views")
    inspect_views(photos)
    if args.reuse_proposals:
        data, raw = read_proposals(args.reuse_proposals, photos)
    else:
        require_api_key()
    if not args.dry_run_assets:
        blender = discover()
    out = args.out.resolve()
    out.mkdir(exist_ok=True, parents=True)
    proposals = out / "proposals.json"
    if args.reuse_proposals:
        if proposals.resolve() != args.reuse_proposals.resolve():
            proposals.write_bytes(raw)
    else:
        subprocess.run(
            [
                sys.executable,
                "-m",
                "engine.pipeline.vlm.extract_furniture",
                "--images",
                *photos,
                "--out-json",
                proposals,
                "--meta-json",
                out / "usage.json",
            ],
            check=True,
        )
        data = json.loads(proposals.read_text(encoding="utf-8"))
    spec = out / "scene_spec.json"
    if args.geometry == "lite":
        layout, camera = estimate(photos[0], data)
        scene = solve_scene_layout(layout, [camera], None, data)
        scene.pop("_walk_debug")
        spec.write_text(json.dumps(scene, indent=2), encoding="utf-8")
    else:
        from .geometry.metric_pro import solve

        solve(photos, out, proposals, spec)
    scene = json.loads(spec.read_text(encoding="utf-8"))
    report = enrich(
        scene,
        out,
        photos,
        args.quality,
        args.provider,
        max_credits=args.max_credits,
        max_items=args.max_hero_items,
        use_studio_ref=not args.no_studio_ref,
        dry_run=args.dry_run_assets,
    )
    spec.write_text(json.dumps(scene, indent=2), encoding="utf-8")
    from packages.schema.models import Scene

    Scene.model_validate_json(spec.read_text(encoding="utf-8"))
    if args.dry_run_assets:
        print(json.dumps(report, indent=2))
        return
    bake_scene(blender, spec, out, samples=args.bake_samples)


def check_lightmaps(out: Path) -> None:
    """A successful render process can still write an empty compositor result."""
    from PIL import Image, ImageChops

    maps = []
    for tag in ("day", "evening"):
        path = out / f"lightmap_{tag}.webp"
        try:
            with Image.open(path) as source:
                image = source.convert("RGB")
        except OSError as exc:
            raise ValueError(f"Cannot decode {path.name}. Check the Blender bake output.") from exc
        if not image.getbbox():
            raise ValueError(f"{path.name} is black. Check Blender's compositor output and rebake.")
        maps.append(image)
    if maps[0].size != maps[1].size:
        raise ValueError("Day and evening lightmaps differ in size. Rebake both maps.")
    if not ImageChops.difference(*maps).getbbox():
        raise ValueError("Day and evening lightmaps are identical. Check the lighting and rebake.")


def bake_scene(blender, spec, out, samples: int = 48):
    blend = out / "room.blend"
    baked = out / "baked.blend"
    run_worker(blender, "assemble_and_light", "--scene-spec", spec, "--out-blend", blend)
    run_worker(blender, "gate1_bvh", "--input", blend, "--out-json", out / "gate1.json")
    if not json.loads((out / "gate1.json").read_text(encoding="utf-8"))["gate_pass"]:
        raise RuntimeError("Room failed structural checks. See gate1.json")
    run_worker(
        blender,
        "bake_lightmaps",
        "--blend",
        blend,
        "--tag",
        "day",
        "--res",
        1024,
        "--samples",
        samples,
        "--out-dir",
        out,
        "--save-blend",
        baked,
    )
    lightmap = out / "lightmap_day.webp"
    (out / f"lightmap_day_1024_{samples}.webp").replace(lightmap)
    run_worker(
        blender,
        "bake_lightmaps",
        "--blend",
        baked,
        "--tag",
        "evening",
        "--res",
        1024,
        "--samples",
        samples,
        "--out-dir",
        out,
    )
    (out / f"lightmap_evening_1024_{samples}.webp").replace(out / "lightmap_evening.webp")
    check_lightmaps(out)
    raw, final = out / "raw.glb", out / "room.glb"
    run_worker(
        blender,
        "export_clean_glb",
        "--blend",
        baked,
        "--out-glb",
        raw,
        "--meta-out",
        out / "camera.json",
    )
    for script, argv in [
        ("compress_glb", [raw, final]),
        ("gate2_glb_static", ["--glb", final, "--out-json", out / "gate2.json"]),
    ]:
        subprocess.run(
            ["node", NODE / (script + ".mjs"), *argv, "--tools-dir", NODE, "--lightmap", lightmap],
            check=True,
        )


def refine(args):
    out = args.room.resolve()
    path = out / "scene_spec.json"
    scene = json.loads(path.read_text(encoding="utf-8"))
    item_ids = list(args.items or [])
    if args.item and args.item not in item_ids:
        item_ids.append(args.item)
    if not item_ids:
        raise ValueError("Provide --item <id> or --items <id1> [<id2> ...]")
    report = enrich(
        scene,
        out,
        args.images,
        "hero",
        args.provider,
        item_ids,
        max_credits=args.max_credits,
        use_studio_ref=not args.no_studio_ref,
        dry_run=args.dry_run_assets,
    )
    if args.dry_run_assets:
        print(json.dumps(report, indent=2))
        return
    candidate = out / "refined_scene.json"
    candidate.write_text(json.dumps(scene, indent=2), encoding="utf-8")
    bake_scene(discover(), candidate, out, samples=args.bake_samples)
    candidate.replace(path)


def rebake(args):
    out = args.room.resolve()
    spec = out / "scene_spec.json"
    from packages.schema.models import Scene

    Scene.model_validate_json(spec.read_text(encoding="utf-8"))
    bake_scene(discover(), spec, out, samples=args.bake_samples)


def edit(args):
    out = args.room.resolve()
    spec_path = out / "scene_spec.json"
    scene = json.loads(spec_path.read_text(encoding="utf-8"))
    from .vlm.nl_editor import apply_patch_ops, nl_edit_scene

    if args.ops_json:
        ops = json.loads(Path(args.ops_json).read_text(encoding="utf-8"))
        result = apply_patch_ops(scene, ops)
    else:
        if not args.prompt:
            raise ValueError("Provide --prompt '<instruction>' or --ops-json <file.json>")
        result = nl_edit_scene(args.prompt, scene, provider=args.provider)

    if args.collisions_strict and result["collisions"]:
        raise RuntimeError(f"Edit blocked by collisions: {result['collisions']}")
    if not args.dry_run:
        spec_path.write_text(json.dumps(result["preview_scene"], indent=2), encoding="utf-8")
        if args.rebake:
            bake_scene(discover(), spec_path, out, samples=args.bake_samples)
    print(json.dumps({k: v for k, v in result.items() if k != "preview_scene"}, indent=2))


def studio(args):
    from .studio_server import run_server

    run_server(host=args.host, port=args.port, workspace_dir=args.workspace)


def verify(args):
    out = args.room.resolve()
    glb = out / "room.glb"
    lm = out / "lightmap_day.webp"
    cam = out / "camera.json"
    if not glb.is_file():
        raise FileNotFoundError(f"Missing {glb}")
    if (out / "lightmap_evening.webp").exists():
        check_lightmaps(out)
    results: dict[str, bool] = {}

    if (out / "room.blend").is_file() and not args.skip_gate1:
        run_worker(discover(), "gate1_bvh", "--input", out / "room.blend", "--out-json", out / "gate1.json")
        results["gate1"] = bool(json.loads((out / "gate1.json").read_text(encoding="utf-8")).get("gate_pass"))

    subprocess.run(
        ["node", NODE / "gate2_glb_static.mjs", "--glb", glb, "--lightmap", lm, "--out-json", out / "gate2.json", "--tools-dir", NODE],
        check=True,
    )
    results["gate2"] = bool(json.loads((out / "gate2.json").read_text(encoding="utf-8")).get("gate_pass"))

    if not args.skip_gate5:
        subprocess.run(
            [
                "node",
                NODE / "gate5_webgl_qa.mjs",
                "--glb",
                glb,
                "--lightmap",
                lm,
                "--cam-meta",
                cam,
                "--out-dir",
                out / "gpu",
                "--out-json",
                out / "gate5.json",
                "--tools-dir",
                NODE,
            ],
            check=True,
        )
        results["gate5"] = bool(json.loads((out / "gate5.json").read_text(encoding="utf-8")).get("gate_pass"))

    print(json.dumps({"room": str(out), "gates": results, "all_pass": all(results.values())}, indent=2))
    if not all(results.values()):
        raise SystemExit(1)


def main():
    parser = argparse.ArgumentParser(prog="image2room")
    cmd = parser.add_subparsers(required=True)

    p = cmd.add_parser("build")
    p.add_argument("images", nargs="+")
    p.add_argument("--out", required=True, type=Path)
    p.add_argument("--geometry", choices=["lite", "metric"], default="lite")
    p.add_argument("--quality", choices=["fast", "hero", "ultra"], default="fast")
    p.add_argument("--provider", choices=["meshy", "tripo", "custom"], default="meshy")
    p.add_argument("--max-credits", type=int, default=120)
    p.add_argument("--max-hero-items", type=int, default=None)
    p.add_argument("--no-studio-ref", action="store_true")
    p.add_argument("--dry-run-assets", action="store_true")
    p.add_argument("--reuse-proposals", type=Path, default=None,
                   help="Use existing photo annotations instead of online vision. Pair with --quality fast for local assets.")
    p.add_argument("--bake-samples", type=int, default=48)
    p.set_defaults(run=build)

    p = cmd.add_parser("refine")
    p.add_argument("room", type=Path)
    p.add_argument("--item", default=None)
    p.add_argument("--items", nargs="+", default=None)
    p.add_argument("--provider", required=True, choices=["meshy", "tripo", "custom"])
    p.add_argument("--images", nargs="+", type=Path)
    p.add_argument("--max-credits", type=int, default=120)
    p.add_argument("--no-studio-ref", action="store_true")
    p.add_argument("--dry-run-assets", action="store_true")
    p.add_argument("--bake-samples", type=int, default=48)
    p.set_defaults(run=refine)

    p = cmd.add_parser("rebake")
    p.add_argument("room", type=Path)
    p.add_argument("--bake-samples", type=int, default=48)
    p.set_defaults(run=rebake)

    p = cmd.add_parser("edit")
    p.add_argument("room", type=Path)
    p.add_argument("--prompt", default=None)
    p.add_argument("--ops-json", type=Path, default=None)
    p.add_argument("--provider", default=None)
    p.add_argument("--dry-run", action="store_true")
    p.add_argument("--rebake", action="store_true")
    p.add_argument("--collisions-strict", action="store_true")
    p.add_argument("--bake-samples", type=int, default=48)
    p.set_defaults(run=edit)

    p = cmd.add_parser("studio")
    p.add_argument("--host", default="127.0.0.1")
    p.add_argument("--port", type=int, default=8787)
    p.add_argument("--workspace", type=Path, default=None)
    p.set_defaults(run=studio)

    p = cmd.add_parser("verify")
    p.add_argument("room", type=Path)
    p.add_argument("--skip-gate1", action="store_true")
    p.add_argument("--skip-gate5", action="store_true")
    p.set_defaults(run=verify)

    args = parser.parse_args()
    try:
        args.run(args)
    except (ValueError, FileNotFoundError, RuntimeError) as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    main()
