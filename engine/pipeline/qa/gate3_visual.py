#!/usr/bin/env python3
"""
Step 7 Gate 3: Visual Regression Gate (TorchMetrics SSIM + AlexNet LPIPS + OpenCV Canny Edge Overlay).
Strictly Apache-2.0 / BSD-3-Clause: uses torchmetrics, scikit-image, opencv-python-headless.
NEVER imports banned pyiqa or lpips packages.
"""

from __future__ import annotations

import argparse
import json
import time
from pathlib import Path


def load_rgb_aligned(ref_path: Path, cand_path: Path):
    import numpy as np
    from PIL import Image

    cand_img = Image.open(cand_path).convert("RGB")
    ref_img = Image.open(ref_path).convert("RGB")
    if ref_img.size != cand_img.size:
        ref_img = ref_img.resize(cand_img.size, Image.Resampling.LANCZOS)
    return np.asarray(ref_img, dtype=np.uint8), np.asarray(cand_img, dtype=np.uint8)


def compute_canny_iou(ref_rgb, cand_rgb, dilate_px: int = 3):
    import cv2
    import numpy as np

    g1 = cv2.GaussianBlur(cv2.cvtColor(ref_rgb, cv2.COLOR_RGB2GRAY), (5, 5), 1.2)
    g2 = cv2.GaussianBlur(cv2.cvtColor(cand_rgb, cv2.COLOR_RGB2GRAY), (5, 5), 1.2)
    e1 = cv2.Canny(g1, 60, 150) > 0
    e2 = cv2.Canny(g2, 60, 150) > 0

    raw_inter = np.logical_and(e1, e2).sum()
    raw_union = np.logical_or(e1, e2).sum()
    iou_raw = float(raw_inter / max(1, raw_union))

    k = 2 * dilate_px + 1
    kernel = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (k, k))
    d1 = cv2.dilate(e1.astype(np.uint8), kernel) > 0
    d2 = cv2.dilate(e2.astype(np.uint8), kernel) > 0
    match1 = np.logical_and(e1, d2).sum()
    match2 = np.logical_and(e2, d1).sum()
    tol_iou = float((match1 + match2) / max(1, (e1.sum() + e2.sum())))
    return round(iou_raw, 4), round(tol_iou, 4), e1, e2


def main() -> None:
    ap = argparse.ArgumentParser(description="Gate 3: TorchMetrics SSIM + LPIPS + Canny diagnostic.")
    ap.add_argument("--ref", required=True, help="Reference photo or baseline render")
    ap.add_argument("--cand", required=True, help="Candidate camera-matched render")
    ap.add_argument("--out-json", default="")
    ap.add_argument("--out-overlay", default="", help="Optional Canny edge overlay PNG")
    ap.add_argument("--device", default="auto")
    args = ap.parse_args()

    import numpy as np
    import torch
    from PIL import Image
    from skimage.metrics import structural_similarity as skimage_ssim
    from torchmetrics.image import StructuralSimilarityIndexMeasure
    from torchmetrics.image.lpip import LearnedPerceptualImagePatchSimilarity

    if args.device == "auto":
        device = torch.device("mps" if torch.backends.mps.is_available() else "cpu")
    else:
        device = torch.device(args.device)

    t0 = time.monotonic()
    ssim_metric = StructuralSimilarityIndexMeasure(data_range=1.0).to(device)
    lpips_metric = LearnedPerceptualImagePatchSimilarity(net_type="alex", normalize=True).to(device)

    ref_rgb, cand_rgb = load_rgb_aligned(Path(args.ref), Path(args.cand))
    iou_raw, iou_tol, e1, e2 = compute_canny_iou(ref_rgb, cand_rgb, dilate_px=3)

    t_ref = torch.from_numpy(ref_rgb).permute(2, 0, 1).unsqueeze(0).float().to(device) / 255.0
    t_cand = torch.from_numpy(cand_rgb).permute(2, 0, 1).unsqueeze(0).float().to(device) / 255.0
    with torch.no_grad():
        tm_ssim = float(ssim_metric(t_cand, t_ref).item())
        tm_lpips = float(lpips_metric(t_cand, t_ref).item())
    if device.type == "mps":
        torch.mps.synchronize()
    sk_ssim = float(skimage_ssim(ref_rgb, cand_rgb, channel_axis=-1, data_range=255))

    if args.out_overlay:
        canvas = np.zeros((*e1.shape, 3), dtype=np.uint8)
        canvas[e1] = [0, 220, 0]
        canvas[e2] = [255, 70, 70]
        canvas[np.logical_and(e1, e2)] = [255, 255, 0]
        out_ov = Path(args.out_overlay)
        out_ov.parent.mkdir(parents=True, exist_ok=True)
        Image.fromarray(canvas).save(out_ov)

    report = {
        "ref": str(args.ref),
        "cand": str(args.cand),
        "device": str(device),
        "resolution": f"{cand_rgb.shape[1]}x{cand_rgb.shape[0]}",
        "elapsed_s": round(time.monotonic() - t0, 3),
        "canny_iou_raw": iou_raw,
        "canny_iou_tol3px": iou_tol,
        "torchmetrics_ssim": round(tm_ssim, 4),
        "skimage_ssim": round(sk_ssim, 4),
        "torchmetrics_lpips_alex": round(tm_lpips, 4),
        "note": "Diagnostic metric only (no single Canny IoU cutoff; pair with Gate 1 BVH & Gate 4 Dual-View VLM).",
    }
    if args.out_json:
        Path(args.out_json).parent.mkdir(parents=True, exist_ok=True)
        Path(args.out_json).write_text(json.dumps(report, indent=2), encoding="utf-8")
    print("GATE3=" + json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
