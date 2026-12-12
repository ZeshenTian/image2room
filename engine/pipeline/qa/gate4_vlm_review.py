"""Score reference photos and three independent render angles."""
import argparse
import json
from pathlib import Path
from statistics import mean
from engine.pipeline.vlm.client import complete
from engine.pipeline.vlm.extract_furniture import encode_image_b64

DIMENSIONS = ["spatial_layout","geometry_physics","materials","lighting","furniture","walkability"]


def review(refs, views, out):
    is_single = len(refs) == 1
    n_refs = len(refs)
    view_map = (
        f"View 0 is the reference photograph; "
        if is_single
        else f"Views 0..{n_refs - 1} are reference photographs of the same room from multiple angles; "
    ) + (
        f"View {n_refs} is the primary camera-matched 3D render; "
        f"View {n_refs + 1} is the top-down cutaway render (ceiling hidden); "
        f"View {n_refs + 2} is the reverse-angle render."
    )
    reverse_note = (
        f"Because only 1 reference photo is provided, the behind-camera wall in View {n_refs + 2} is unseen "
        "and intentionally kept clean/plain — do NOT penalize unseen behind-camera walls; judge strictly on "
        "faithfully reproducing the visible scene in View 0, room geometry, materials, lighting, furniture, and walkability. "
        if is_single
        else f"Multiple reference photos cover opposite walls: strictly verify EVERY reference view (Views 0..{n_refs - 1}), "
             f"including opposite-wall objects, partitions, doors, and furniture across Views {n_refs}, {n_refs + 1}, and {n_refs + 2}. "
    )
    prompt = (
        f"You are an independent QA reviewer evaluating a lightweight real-time WebGL 3D room reconstruction "
        f"(<4 MB GLB, baked lightmaps, 60 FPS target) against {n_refs} reference photograph(s). "
        f"{view_map} {reverse_note}\n"
        "CALIBRATION STANDARD (Important):\n"
        "- 9-10: Near-photorealistic custom-modeled match with exact micro-detail.\n"
        "- 7.5-8.5 (STRONG REAL-TIME WEBGL PASS): Room proportions, perspective, openings/frames, primary wall/floor/textile "
        "materials & patterns, natural daylight direction/reflections, and all major furniture pieces clearly match the reference "
        "at a glance, with clean floor contact and navigable layout in the top-down cutaway. Simplified low-poly proxy silhouettes "
        "or minor decor simplifications expected for <4 MB WebGL MUST score 7.5-8.5 when no serious defect is present.\n"
        "- 6-7 (BORDERLINE): Noticeable mismatch in major material/lighting or obvious missing secondary furniture.\n"
        "- <=4 (SERIOUS DEFECT): Missing major furniture, blank/wrong primary surface material, visible floating/clipping/"
        "reversed geometry, blocked openings, or severe camera skew.\n\n"
        "Score each of these 6 dimensions from 1.0 to 10.0 (decimals like 7.5 or 8.0 encouraged):\n"
        "1. spatial_layout: Room proportions, wall/corner lines, window/door openings, and camera perspective alignment.\n"
        "2. geometry_physics: Solid floor/surface contact, zero floating/clipping, correct wall-facing orientations, clean meshes.\n"
        "3. materials: Wall, ceiling, floor, curtain, and upholstery colors/textures/patterns match the reference.\n"
        "4. lighting: Brightness, daylight direction, reflections, shadows, and atmosphere feel plausible and faithful.\n"
        "5. furniture: All major furniture pieces are present in the right positions with faithful silhouettes/proportions.\n"
        "6. walkability: Navigable floor paths in the top-down cutaway, uncluttered, free of UV/render artifacts.\n"
        "Return JSON with `scores` and concise objective `defects`."
    )
    schema = {"type":"object","additionalProperties":False,"required":["scores","defects"],
              "properties":{"scores":{"type":"object","additionalProperties":False,"required":DIMENSIONS,
                            "properties":{k:{"type":"number","minimum":1,"maximum":10} for k in DIMENSIONS}},
                            "defects":{"type":"array","items":{"type":"string"}}}}
    result,usage = complete(prompt,[encode_image_b64(p) for p in [*refs,*views]],schema=schema)
    scores = [float(result["scores"][k]) for k in DIMENSIONS]
    if not all(1 <= score <= 10 for score in scores):
        raise ValueError("Invalid review score")
    result.update(overall_score=mean(scores), gate_pass=mean(scores)>=7.5 and min(scores)>=5, usage=usage)
    out.write_text(json.dumps(result,indent=2))
    return result["gate_pass"]


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--refs",nargs="+",required=True,type=Path)
    parser.add_argument("--views",nargs=3,required=True,type=Path)
    parser.add_argument("--out",required=True,type=Path)
    args = parser.parse_args()
    raise SystemExit(0 if review(args.refs,args.views,args.out) else 1)
