"""Local photo-to-room build, refine, and rebake entry point."""
import argparse
import json
from pathlib import Path
import subprocess
import sys

from .blender import discover, run_worker
from .geometry.lite_perspective import estimate
from .layout_solver import solve_scene_layout
from .providers.routing import enrich
from .triage import inspect_views

ROOT = Path(__file__).resolve().parent
NODE = ROOT.parent / "node_tools"


def build(args):
    photos = [Path(path).resolve() for path in args.images]
    if args.geometry == "lite" and len(photos) != 1:
        raise ValueError("Use metric geometry to register multiple views")
    inspect_views(photos)
    out = args.out.resolve()
    out.mkdir(exist_ok=True, parents=True)
    proposals = out / "proposals.json"
    if args.reuse_proposals:
        src_prop = Path(args.reuse_proposals).resolve()
        proposals.write_text(src_prop.read_text(encoding="utf-8"), encoding="utf-8")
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
    blender = discover()
    bake_scene(blender, spec, out, samples=args.bake_samples)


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
                "--camera-meta",
                cam,
                "--viewer",
                NODE / "viewer.html",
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
    p.add_argument("--reuse-proposals", type=Path, default=None)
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
    args.run(args)


if __name__ == "__main__":
    main()
