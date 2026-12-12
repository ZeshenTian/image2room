"""Hero 3D asset routing with organic-category selection, studio-ref cleanup, budget guard, and concurrency."""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor, as_completed
import hashlib
import json
import os
from pathlib import Path

from .crop_preprocess import prepare_studio_reference
from .custom_http import CustomHTTP
from .meshy import Meshy
from .tripo import Tripo

# Categories that stay sharper and lighter with parametric/PBR geometry rather than AI 3D meshes.
PROCEDURAL_ONLY_CATEGORIES = {
    "tv",
    "tv_cabinet",
    "curtain",
    "rug",
    "ceiling_light",
    "radiator",
    "shelf",
    "glass_partition",
    "wall_art",
    "headboard",
    "book",
    "bed_runner",
    "pillow_set",
}

HERO_PRIORITY_TIER = {
    "armchair": 3,
    "sofa": 3,
    "chair": 2,
    "bed": 2,
    "plant": 2,
    "plant_pot": 2,
    "vase": 1,
    "floor_lamp": 1,
    "table_lamp": 1,
    "coffee_table": 1,
}


def selected_provider(name: str):
    if name == "custom":
        endpoint = os.getenv("IMAGE2ROOM_ASSET_ENDPOINT")
        return CustomHTTP(endpoint) if endpoint else None
    key = os.getenv(name.upper() + "_API_KEY")
    return {"meshy": Meshy, "tripo": Tripo}[name](key) if key else None


def select_hero_items(scene: dict, quality: str, item_ids: list[str] | None = None, max_items: int | None = None) -> list[dict]:
    items = scene.get("furniture", [])
    if item_ids:
        wanted = set(item_ids)
        matched = [i for i in items if i["id"] in wanted]
        missing = wanted - {i["id"] for i in matched}
        if missing:
            raise ValueError(f"Unknown furniture ID(s): {', '.join(sorted(missing))}")
        return matched

    candidates = [i for i in items if (i.get("category") or "").lower() not in PROCEDURAL_ONLY_CATEGORIES]

    def priority(i: dict):
        cat = (i.get("category") or "").lower()
        tier = HERO_PRIORITY_TIER.get(cat, 0)
        bbox = i.get("bbox_uv") or [0.0, 0.0, 0.0, 0.0]
        area = max(0.0, float(bbox[2]) - float(bbox[0])) * max(0.0, float(bbox[3]) - float(bbox[1]))
        return (tier, area)

    limit = max_items if max_items is not None else (3 if quality == "hero" else 6)
    return sorted(candidates, key=priority, reverse=True)[:limit]


def _build_prompt(item: dict) -> str:
    cat = str(item.get("category", "furniture")).replace("_", " ")
    notes = str(item.get("style_notes", "") or "").strip()
    c1 = item.get("primary_color_hex") or ""
    c2 = item.get("secondary_color_hex") or ""
    parts = [cat]
    if notes:
        parts.append(notes)
    if c1:
        parts.append(f"primary color {c1}")
    if c2 and c2 != c1:
        parts.append(f"secondary color {c2}")
    return ", ".join(parts)


def enrich(
    scene: dict,
    room: Path | None,
    photos: list[Path] | None,
    quality: str,
    provider_name: str,
    item_id: str | list[str] | None = None,
    *,
    max_credits: int = 120,
    max_items: int | None = None,
    use_studio_ref: bool = True,
    dry_run: bool = False,
) -> dict:
    if quality == "fast":
        return {"quality_applied": "fast", "items": [], "estimated_credits": 0}
    provider = selected_provider(provider_name)
    if not provider:
        scene["quality_applied"] = "fast"
        return {"quality_applied": "fast", "reason": "missing_provider_key", "items": [], "estimated_credits": 0}

    item_ids = None
    if isinstance(item_id, str) and item_id:
        item_ids = [item_id]
    elif isinstance(item_id, (list, tuple)) and item_id:
        item_ids = list(item_id)

    targets = select_hero_items(scene, quality, item_ids=item_ids, max_items=max_items)
    balance_before = None if dry_run else provider.check_balance()

    # Step 1: Prepare crops / studio references and apply credit budget guard before submission.
    prepared: list[dict] = []
    planned_credits = 0
    per_job_cost = provider.estimated_credits()
    skipped: list[dict] = []

    for item in targets:
        slug = hashlib.sha256(item["id"].encode("utf-8")).hexdigest()[:16]
        folder = room / "assets" / provider_name / slug
        prompt = _build_prompt(item)
        image = None
        ref_source = "text_only"
        if photos and item.get("bbox_uv"):
            v_idx = min(len(photos) - 1, max(0, int(item.get("view_index", 0) or 0)))
            image, ref_source = prepare_studio_reference(
                photos[v_idx],
                item,
                folder,
                use_studio_ref=use_studio_ref,
            )

        cached_model = provider.is_cached(folder, image, prompt)
        if cached_model is not None:
            prepared.append(
                {
                    "item": item,
                    "folder": folder,
                    "image": image,
                    "prompt": prompt,
                    "ref_source": ref_source,
                    "cached": True,
                    "est_cost": 0,
                }
            )
            continue

        if max_credits is not None and (planned_credits + per_job_cost) > max_credits:
            skipped.append({"id": item["id"], "reason": f"budget_cap_{max_credits}"})
            continue
        if balance_before is not None and (planned_credits + per_job_cost) > balance_before:
            skipped.append({"id": item["id"], "reason": f"insufficient_balance_{balance_before}"})
            continue

        planned_credits += per_job_cost
        prepared.append(
            {
                "item": item,
                "folder": folder,
                "image": image,
                "prompt": prompt,
                "ref_source": ref_source,
                "cached": False,
                "est_cost": per_job_cost,
            }
        )

    report = {
        "provider": provider_name,
        "quality_requested": quality,
        "dry_run": dry_run,
        "max_credits": max_credits,
        "balance_before": balance_before,
        "estimated_new_credits": planned_credits,
        "items": [],
        "skipped": skipped,
    }

    if dry_run:
        for job in prepared:
            report["items"].append(
                {
                    "id": job["item"]["id"],
                    "category": job["item"]["category"],
                    "ref_source": job["ref_source"],
                    "ref_path": job["image"].relative_to(room).as_posix() if job["image"] else None,
                    "cached": job["cached"],
                    "estimated_credits": job["est_cost"],
                    "prompt": job["prompt"],
                }
            )
        usage_path = room / "assets" / "provider_usage.json"
        usage_path.parent.mkdir(parents=True, exist_ok=True)
        usage_path.write_text(json.dumps(report, indent=2), encoding="utf-8")
        return report

    def _run_one(job: dict) -> dict:
        item = job["item"]
        try:
            model = provider.generate(job["folder"], job["image"], job["prompt"])
            receipt_path = model.parent / "task.json"
            credits_used = None
            elapsed_s = None
            if receipt_path.is_file():
                rec = json.loads(receipt_path.read_text(encoding="utf-8"))
                credits_used = rec.get("consumed_credits")
                elapsed_s = rec.get("elapsed_s")
            return {
                "ok": True,
                "item": item,
                "model": model,
                "ref_source": job["ref_source"],
                "ref_path": job["image"].relative_to(room).as_posix() if job["image"] else None,
                "cached": job["cached"],
                "consumed_credits": 0 if job["cached"] else credits_used,
                "elapsed_s": elapsed_s,
            }
        except Exception as exc:
            return {
                "ok": False,
                "item": item,
                "ref_source": job["ref_source"],
                "error": str(exc),
            }

    succeeded = 0
    workers = min(3, max(1, len(prepared)))
    with ThreadPoolExecutor(max_workers=workers) as pool:
        futures = [pool.submit(_run_one, job) for job in prepared]
        for fut in as_completed(futures):
            res = fut.result()
            item = res["item"]
            if res["ok"]:
                item["asset_path"] = res["model"].relative_to(room).as_posix()
                item["asset_provider"] = provider_name
                succeeded += 1
                report["items"].append(
                    {
                        "id": item["id"],
                        "category": item["category"],
                        "status": "ok",
                        "asset_path": item["asset_path"],
                        "ref_source": res["ref_source"],
                        "ref_path": res["ref_path"],
                        "cached": res["cached"],
                        "consumed_credits": res["consumed_credits"],
                        "elapsed_s": res["elapsed_s"],
                    }
                )
            else:
                report["items"].append(
                    {
                        "id": item["id"],
                        "category": item["category"],
                        "status": "fallback_procedural",
                        "ref_source": res["ref_source"],
                        "error": res["error"],
                    }
                )

    report["balance_after"] = provider.check_balance() if prepared else balance_before
    scene["quality_applied"] = quality if succeeded > 0 else "fast"
    report["quality_applied"] = scene["quality_applied"]
    if succeeded == 0:
        if any(str(s.get("reason", "")).startswith("insufficient_balance") for s in skipped):
            report["reason"] = "insufficient_credits"
        elif any(str(s.get("reason", "")).startswith("budget_cap") for s in skipped):
            report["reason"] = "budget_cap_exceeded"
        elif not targets:
            report["reason"] = "no_eligible_hero_items"

    if room is not None:
        usage_path = room / "assets" / "provider_usage.json"
        usage_path.parent.mkdir(parents=True, exist_ok=True)
        usage_path.write_text(json.dumps(report, indent=2), encoding="utf-8")
    return report
