"""Approximate a level-camera shell from the horizon and VLM room estimates."""
import math

from PIL import Image, ImageOps


def estimate(image, proposals):
    with Image.open(image) as source:
        width, height = ImageOps.exif_transpose(source).size
        focal = float(source.getexif().get_ifd(34665).get(41989, 0) or 24)
    info = proposals.get("geometry") or {}
    w, d, h = [max(lo, min(hi, float(info.get(key, default)))) for key, default, lo, hi in (
        ("width_m", 5, 2, 20), ("depth_m", 5, 2, 20), ("height_m", 2.7, 2, 6))]
    horizon = max(0.1, min(0.9, float(info.get("horizon_v", 0.5))))
    fx = width * focal / 36
    pitch = math.atan2((0.5 - horizon)*height, fx)
    c, s = math.cos(pitch), math.sin(pitch)
    bounds = dict(x_min=-w/2, x_max=w/2, y_min=0, y_max=d, z_min=0, z_max=h)
    camera = dict(image_width=width, image_height=height, fx_px=fx, fy_px=fx, cx_px=width/2,
                  cy_px=height/2, lens_mm_36=focal, hfov_deg=math.degrees(2*math.atan(18/focal)),
                  matrix_world=[[1,0,0,0],[0,s,-c,.18],[0,c,s,1.55],[0,0,0,1]])
    camera["wall_indices"] = {"left_wall": 3, "right_wall": 1, "back_wall": 2}
    return dict(bounds=bounds, openings=info.get("openings", [])), camera
