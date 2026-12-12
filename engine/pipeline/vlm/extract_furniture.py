#!/usr/bin/env python3
"""
Step 2.5 Stage A: Multi-View Room-Agnostic VLM Structured Furniture & Surface Proposal Extraction.
Calls $VLM_LAYOUT_MODEL (default: gemini-3.8-flash) using environment credentials (never prints API keys).
Supports single-view and multi-view (--images IMG_1 [IMG_2 ...]) rooms across bedroom, living room,
study, and hotel suites.
"""

from __future__ import annotations

import argparse
import base64
import io
import json
from pathlib import Path

from PIL import Image

PROMPT = """You are an expert 3D interior layout & asset analyst.
You are given 1 or more labeled views ([View 0], [View 1], ...) of the SAME interior room.
Scan EVERY view carefully (top-to-bottom, left-to-right, including items partially visible near borders/corners) and output ONE unified JSON specification of:
1. Visible architectural surfaces (`surfaces` + per-view `views_surfaces` + `window_features`).
2. Every distinct furniture piece, floor covering, lamp, wall-mounted item, curtain, TV, shelving unit, luggage, frosted-glass partition, and decor prop visible across ALL views (`furniture_proposals`). Do NOT omit items that only appear in View 1, View 2, or View 3, or partially at the edge of a view (e.g., a second nightstand & lamp beside a second bed, desk chairs, tall shelving, suitcases, ceiling fans/lights, books on desks/beds, trailing plants on wall shelves)!

IMPORTANT RULES:
- `view_index`: integer (0 .. N-1) specifying WHICH view shows this item clearest; `bbox_uv`, `anchor_uv`, `ground_uv`, `wall_side_in_image`, and `facing_in_image` MUST be measured in THAT `view_index` image!
- Avoid duplicate entries for the same physical object seen across two views — pick the single view where it is most complete/unoccluded. (Two distinct twin nightstands/lamps/paintings are separate items with distinct IDs!)
- Image coordinates `(u, v)` are normalized `[0.0, 1.0]` with `(0, 0)` at top-left and `(1, 1)` at bottom-right.
- `anchor_uv`: pick `[u, v]` on the visible solid body/surface of the item in `view_index` so a depth map sampled at `anchor_uv` hits the item cleanly.
- `ground_uv`: `[u, v]` of floor contact if visible, else `null`.
- `bbox_uv`: tight `[u_min, v_min, u_max, v_max]` in `view_index`.
- `estimated_dims_m`: realistic real-world dimensions in meters `{"width": W, "depth": D, "height": H}` (`width` across front face, `depth` front-to-back, `height` vertical).
- `support_type`:
  - `"floor"`: stands on the floor (beds, desks, sofas, chairs, nightstands, wardrobes, TV cabinets, floor lamps, shelving, suitcases, glass partitions).
  - `"floor_cover"`: flat rug on floor.
  - `"surface"`: sits on top of another furniture piece (`support_target_id` MUST name that parent item, e.g., table lamp, vase, open book on desk/nightstand).
  - `"bed_top"`: sits on top of a bed (`support_target_id` MUST name that bed, e.g., `pillow_set`, `bed_runner`, or a `book` stack on a bed corner).
  - `"wall_mount"`: mounted on a wall (`wall_art`, `headboard`, `tv`, `shelf` floating on wall) — NEVER put these on `"surface"` with `null` parent!
  - `"window_trim"`: curtains / drapes hanging over a window or balcony door.
  - `"ceiling_hang"`: ceiling fan / pendant / ceiling light fixture.
- `elevation_m`: height in meters from the floor to the BOTTOM of the item (`0.0` for floor items; `0.58–0.70` for wall headboards above floor; `0.85–1.85` for wall shelves, TVs, paintings; `2.15–2.50` for ceiling fixtures).
- Color, Material & Detail Fidelity (CRITICAL — match photo colors and construction accurately!):
  - `primary_color_hex`: dominant color of main body/surface:
    - For `bed`: duvet/coverlet color (`#f4f3ef` for white duvets — NEVER guess blue for white bedding!).
    - For `sofa` / `armchair`: outer frame/armrest/body color (e.g. dark charcoal `#3f3d40` for a dark grey sofa — NEVER put the light cushion color in `primary_color_hex`!).
    - For `desk` / `table`: tabletop color.
  - `secondary_color_hex`: secondary material color (e.g. seat/back cushions on sofa/chair, stripe color on runner, lower folded quilt, bed base).
  - `frame_color_hex`: frame, legs, bezel, headboard wood, or curtain rod color (e.g. `#273d35` for dark green desk legs, `#222222` for black rod/frame, `#4a3224` for dark wood headboard).
  - `accent_color_hex`: small accent details (e.g. red berries `#8f252a`, throw pillow `#277a83`, trailing plant green `#3e6b40`).
  - `pattern`: `"solid" | "plaid" | "striped" | "wood_grain" | "artwork" | "patchwork" | "botanical" | "geometric"`. Use `"botanical"` for leaf/plant/floral printed curtains, fabrics, or cushions; use `"geometric"` for patterned accent cushions with repeating motifs.
  - `parted_sides`: boolean (`true` if curtains are parted to left/right sides leaving center window visible, `false` if closed).
  - `is_window_mullion_grid`: count the visible window glass pane columns and rows carefully, e.g. `"4x1"` (four tall vertical panes side-by-side), `"3x4"`, `"3x3"`, `"2x2"`, `"2x1"`, `"1x1"`, or `"none"` ONLY if the window is a single undivided glass sheet. Also populate `window_features.mullion_grid` with this exact grid!
  - `pillow_count`: integer `1..3` for `pillow_set` (count actual visible pillows per bed/sofa; typical `1`–`3`, NEVER `6`).
  - `style_notes`: concise cues for parametric geometry: mention `"slatted headboard"` on beds/headboards if wooden slats are visible; `"molded shell wire base"` and `"sheepskin throw"` on molded/Eiffel armchairs with fur throws; `"folding"` / `"open wooden slat backrest"` on wooden-back chairs; `"dome head"` on modern dome floor lamps; `"tapered wood legs"` on mid-century sofas; `"broadleaf monstera"` or `"leafy"` on potted plants; `"brass candlestick"` on candle holders; `"ribbed panel"` on wall radiators; `"woven basket with trailing green plant"` on shelves with plants; `"round glass"` on round glass tables; `"open"` or `"stack"` on books; `"fan"` on ceiling fan lights; `"frosted glass"` on bathroom partitions.
- `category`: choose one of `["bed", "nightstand", "side_table", "coffee_table", "desk", "chair", "armchair", "sofa", "tv_cabinet", "tv", "wardrobe", "shelf", "bookshelf", "table_lamp", "floor_lamp", "rug", "bed_runner", "pillow_set", "curtain", "vase", "plant", "plant_pot", "wall_art", "headboard", "book", "ceiling_light", "suitcase", "glass_partition", "radiator", "candle"]`.
- `asset_tier`: `"hard_surface_bpy"` (beds, desks, tables, cabinets, shelves, wardrobes, tv, headboard, wall_art, ceiling_light, suitcase, glass_partition, book, radiator, candle, modern/shell armchairs), `"poly_haven_cc0"` (carved/antique chairs, ceramic vases, plant_pots), or `"soft_textile_bpy"` (rugs, bed_runners, pillow_sets, curtains).
- Do NOT skip visible wall radiators beneath windows, secondary potted plants, floor plants, or prominent tabletop candlesticks/decor — list each distinct visible item!
- `wall_snap_hint`: `"back_against_wall"`, `"side_against_wall"`, `"corner"`, or `"free_standing"`.
- `wall_side_in_image`: `"back_wall"`, `"left_wall"`, `"right_wall"`, or `"none"` (relative to `view_index`).
- `facing_in_image`: `"away_from_wall"`, `"towards_camera"`, `"towards_left"`, `"towards_right"`, `"towards_front_left"` (angled ~30 deg toward the left side of the photo), `"towards_front_right"` (angled ~30 deg toward the right side of the photo), or `"aligned_with_support"`. Use `"towards_front_left"` / `"towards_front_right"` whenever an accent armchair or lounge chair is angled diagonally rather than facing straight at the camera!
- Do NOT miss floor-standing potted plants tucked behind chairs or in corners (mark `support_type: "floor"`, distinct from tabletop plants on consoles/desks).

Estimate realistic, tight room geometry in metres from primary view (cross-check `width_m` by summing furniture across the width, e.g. left sofa depth + open floor span + right console depth — typical compact European apartments/living rooms with a wide 4-pane window and curtains reaching the corners are 3.3-3.8 m wide and 3.8-4.4 m deep, NOT 4.5-5.5 m; never leave artificial blank wall strips if curtains or furniture reach the corner), with horizon_v normalized top to bottom. Include visible windows as {wall_idx,kind:"window",u_min,u_max,z_min,z_max}, wall indices 0 behind, 1 right, 2 opposite, 3 left. NOTE: on wall 2 (opposite/back wall), u=0 is at the RIGHT corner and u=width_m is at the LEFT corner (counterclockwise along the room perimeter), so a window on the left-center of the back wall has larger u_max near width_m and larger u_min away from the right corner! Also estimate `window_features.recess_m` (0.06 for flush windows, 0.18-0.30 for recessed masonry window alcoves with visible interior side reveals and deep sills).
Return ONLY valid JSON matching this schema:
{
  "geometry": {"width_m": 4.2, "depth_m": 4.2, "height_m": 2.6, "horizon_v": 0.5, "openings": []},
  "room_type": "<bedroom|living_room|study|hotel_room|other>",
  "surfaces": {
    "back_wall": {"material_kind": "<white_plaster|osb_wood|wood_panel|concrete|brick|painted>", "color_hex": "#rrggbb"},
    "left_wall": {"material_kind": "...", "color_hex": "#rrggbb"},
    "right_wall": {"material_kind": "...", "color_hex": "#rrggbb"},
    "floor": {"material_kind": "<concrete|wood_plank|herringbone|wood_parquet|tile|carpet>", "color_hex": "#rrggbb"},
    "ceiling": {"material_kind": "<wood_plank|white_plaster|concrete>", "color_hex": "#rrggbb"}
  },
  "views_surfaces": [
    {
      "view_index": 0,
      "back_wall": {"material_kind": "...", "color_hex": "#rrggbb"},
      "left_wall": {"material_kind": "...", "color_hex": "#rrggbb"},
      "right_wall": {"material_kind": "...", "color_hex": "#rrggbb"}
    }
  ],
  "window_features": {
    "frame_color_hex": "#rrggbb",
    "mullion_grid": "<4x1|3x4|3x3|3x1|2x2|2x1|1x1|none>",
    "recess_m": 0.22
  },
  "furniture_proposals": [
    {
      "id": "<unique_snake_case>",
      "view_index": 0,
      "category": "<category>",
      "asset_tier": "<hard_surface_bpy|poly_haven_cc0|soft_textile_bpy>",
      "bbox_uv": [0.0, 0.0, 0.0, 0.0],
      "anchor_uv": [0.0, 0.0],
      "ground_uv": null,
      "estimated_dims_m": {"width": 0.0, "depth": 0.0, "height": 0.0},
      "support_type": "<floor|floor_cover|surface|bed_top|wall_mount|window_trim|ceiling_hang>",
      "support_target_id": null,
      "elevation_m": 0.0,
      "wall_snap_hint": "<back_against_wall|side_against_wall|corner|free_standing>",
      "wall_side_in_image": "<back_wall|left_wall|right_wall|none>",
      "facing_in_image": "<away_from_wall|towards_camera|towards_left|towards_right|towards_front_left|towards_front_right|aligned_with_support>",
      "primary_color_hex": "#rrggbb",
      "secondary_color_hex": "#rrggbb",
      "frame_color_hex": "#rrggbb",
      "accent_color_hex": "#rrggbb",
      "pattern": "<solid|plaid|striped|wood_grain|artwork|patchwork|botanical|geometric>",
      "parted_sides": false,
      "is_window_mullion_grid": "none",
      "pillow_count": 2,
      "style_notes": "<short description>"
    }
  ]
}"""


def encode_image_b64(img_path: Path, max_dim: int = 1024) -> str:
    img = Image.open(img_path).convert("RGB")
    if max(img.size) > max_dim:
        img.thumbnail((max_dim, max_dim), Image.Resampling.LANCZOS)
    buf = io.BytesIO()
    img.save(buf, format="JPEG", quality=88)
    return base64.b64encode(buf.getvalue()).decode("ascii")


def _normalize_bbox_uv(bbox: list) -> list[float]:
    if not bbox or len(bbox) < 4:
        return [0.0, 0.0, 0.0, 0.0]
    raw = [float(x) for x in bbox[:4]]
    u0, v0, u1, v1 = [max(0.0, min(1.0, x / 1000.0 if x > 1.5 else x)) for x in raw]
    return [round(min(u0, u1), 4), round(min(v0, v1), 4), round(max(u0, u1), 4), round(max(v0, v1), 4)]


def main() -> None:
    ap = argparse.ArgumentParser(description="Extract structured multi-view VLM furniture & surface proposals.")
    ap.add_argument("--images", nargs="+", default=[], help="1 or more room images in view_index order")
    ap.add_argument("--image", default="", help="Single image alias (backward-compatible)")
    ap.add_argument("--out-json", required=True)
    ap.add_argument("--meta-json", required=True)
    args = ap.parse_args()

    img_list = [Path(p) for p in args.images]
    if args.image and not img_list:
        img_list = [Path(args.image)]
    if not img_list:
        ap.error("Provide --images <IMG_1> [<IMG_2> ...] or --image <IMG>")

    from engine.pipeline.vlm.client import complete
    parsed, meta = complete(PROMPT, [encode_image_b64(path) for path in img_list])
    for prop in parsed.get("furniture_proposals", []):
        if isinstance(prop, dict) and "bbox_uv" in prop:
            prop["bbox_uv"] = _normalize_bbox_uv(prop["bbox_uv"])
    out_path = Path(args.out_json)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(parsed, indent=2), encoding="utf-8")

    meta["views_sent"] = [p.name for p in img_list]
    meta["proposal_count"] = len(parsed.get("furniture_proposals", []))
    Path(args.meta_json).parent.mkdir(parents=True, exist_ok=True)
    Path(args.meta_json).write_text(json.dumps(meta, indent=2), encoding="utf-8")
    print(json.dumps(meta, indent=2))


if __name__ == "__main__":
    main()
