"""Crop and optional studio-white reference preparation for 3D asset providers."""
from __future__ import annotations

import base64
import hashlib
import io
import json
import os
from pathlib import Path
import time
import urllib.error
import urllib.request

from PIL import Image, ImageOps


def crop(photo, bbox, out):
    """Tightly crop an item bounding box from a room photo and pad to square."""
    with Image.open(photo) as src:
        img = ImageOps.exif_transpose(src).convert("RGB")
    w, h = img.size
    x0, y0, x1, y1 = bbox
    dx, dy = (x1 - x0) * 0.06, (y1 - y0) * 0.06
    bounds = (
        max(0, int((x0 - dx) * w)),
        max(0, int((y0 - dy) * h)),
        min(w, round((x1 + dx) * w)),
        min(h, round((y1 + dy) * h)),
    )
    if bounds[2] - bounds[0] < 8 or bounds[3] - bounds[1] < 8:
        raise ValueError("Crop too small for generation")
    cut = img.crop(bounds)
    cut.thumbnail((1024, 1024))
    cut = ImageOps.pad(cut, (max(cut.size),) * 2, color="white")
    out.parent.mkdir(parents=True, exist_ok=True)
    cut.save(out)
    return out


def _encode_jpeg_b64(path: Path, max_dim: int = 1024) -> str:
    with Image.open(path) as src:
        img = ImageOps.exif_transpose(src).convert("RGB")
    if max(img.size) > max_dim:
        img.thumbnail((max_dim, max_dim), Image.Resampling.LANCZOS)
    buf = io.BytesIO()
    img.save(buf, format="JPEG", quality=90)
    return base64.b64encode(buf.getvalue()).decode("ascii")


def _generate_studio_image_gemini(
    room_photo: Path,
    crop_path: Path,
    item: dict,
    out_path: Path,
) -> Path | None:
    """Isolate a single furniture piece onto a pure white studio background via Gemini Image API."""
    api_key = os.getenv("GEMINI_API_KEY")
    if not api_key:
        return None
    model = os.getenv("IMAGE2ROOM_STUDIO_IMAGE_MODEL", "gemini-3.1-flash-image")
    category = str(item.get("category", "furniture")).replace("_", " ")
    notes = str(item.get("style_notes", "") or "").strip()
    c1 = item.get("primary_color_hex") or ""
    c2 = item.get("secondary_color_hex") or ""
    frame_c = item.get("frame_color_hex") or ""
    bbox = item.get("bbox_uv") or [0.0, 0.0, 1.0, 1.0]
    edge_truncated = bbox[0] <= 0.02 or bbox[2] >= 0.98 or bbox[1] <= 0.02 or bbox[3] >= 0.98

    edge_note = (
        "This furniture piece is partially cut off by the edge of the room photo; "
        "cleanly reconstruct the complete, symmetrical full-size furniture piece (both armrests, all legs, full cushions) "
        "faithful to its visible design and proportions. "
        if edge_truncated
        else "Preserve its exact silhouette, legs, throws/cushions, and proportions faithfully. "
    )
    color_hints = ", ".join(x for x in (c1, c2, frame_c) if x)
    prompt = (
        f"You are preparing a clean studio product photograph for 3D mesh reconstruction. "
        f"Image 1 is the full interior room for context; Image 2 is the cropped target item: "
        f"a {category} ({notes or 'interior furniture'}; reference colors: {color_hints or 'as shown'}). "
        f"Generate ONE photorealistic studio product photograph of ONLY this single {category}, "
        f"completely isolated on a pure uniform solid white (#FFFFFF) seamless background with zero floor shadows, "
        f"no walls, no curtains, no radiator, no floor, and no neighboring furniture or plants. "
        f"{edge_note}"
        f"Show the entire object uncropped with generous white margin around all sides from a clear front three-quarter angle "
        f"under soft even studio lighting so every surface, material texture, and leg is clearly visible."
    )

    payload = {
        "contents": [
            {
                "parts": [
                    {"text": "Image 1 (full room context):"},
                    {"inline_data": {"mime_type": "image/jpeg", "data": _encode_jpeg_b64(room_photo, 1024)}},
                    {"text": "Image 2 (target furniture crop):"},
                    {"inline_data": {"mime_type": "image/jpeg", "data": _encode_jpeg_b64(crop_path, 768)}},
                    {"text": prompt},
                ]
            }
        ],
        "generationConfig": {
            "responseModalities": ["IMAGE"],
            "temperature": 0.2,
        },
    }
    url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
    req = urllib.request.Request(
        url,
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json", "x-goog-api-key": api_key},
    )

    for attempt in range(2):
        try:
            with urllib.request.urlopen(req, timeout=120) as resp:
                data = json.load(resp)
            for cand in data.get("candidates", []):
                for part in cand.get("content", {}).get("parts", []):
                    inline = part.get("inlineData") or part.get("inline_data")
                    if inline and inline.get("data"):
                        raw_bytes = base64.b64decode(inline["data"])
                        with Image.open(io.BytesIO(raw_bytes)) as gen_im:
                            clean = gen_im.convert("RGB")
                            clean.thumbnail((1024, 1024), Image.Resampling.LANCZOS)
                            clean = ImageOps.pad(clean, (max(clean.size),) * 2, color="white")
                            out_path.parent.mkdir(parents=True, exist_ok=True)
                            clean.save(out_path, format="PNG")
                        return out_path
            return None
        except (urllib.error.HTTPError, urllib.error.URLError, TimeoutError, ValueError, OSError):
            if attempt == 0:
                time.sleep(2)
                continue
            return None
    return None


def prepare_studio_reference(
    photo: Path,
    item: dict,
    out_dir: Path,
    use_studio_ref: bool = True,
) -> tuple[Path, str]:
    """Prepare a clean 1024x1024 reference PNG for 3D generation, cached by content signature."""
    out_dir.mkdir(parents=True, exist_ok=True)
    raw_crop = crop(photo, item["bbox_uv"], out_dir / "crop.png")
    if not use_studio_ref:
        return raw_crop, "raw_crop"

    sig_payload = json.dumps(
        {
            "crop_sha": hashlib.sha256(raw_crop.read_bytes()).hexdigest()[:16],
            "category": item.get("category"),
            "style_notes": item.get("style_notes"),
            "primary_color_hex": item.get("primary_color_hex"),
            "secondary_color_hex": item.get("secondary_color_hex"),
            "model": os.getenv("IMAGE2ROOM_STUDIO_IMAGE_MODEL", "gemini-3.1-flash-image"),
        },
        sort_keys=True,
    ).encode("utf-8")
    sig = hashlib.sha256(sig_payload).hexdigest()[:12]
    studio_path = out_dir / f"studio_ref_{sig}.png"
    if studio_path.is_file() and studio_path.stat().st_size > 1024:
        return studio_path, "studio_ref_cached"

    generated = _generate_studio_image_gemini(photo, raw_crop, item, studio_path)
    if generated is not None and generated.is_file():
        return generated, "studio_ref_gemini"
    return raw_crop, "raw_crop_fallback"
