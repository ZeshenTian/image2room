"""Validate inputs before running a paid vision request."""
from pathlib import Path

import cv2
import numpy as np
from PIL import Image, ImageOps


def inspect_views(paths: list[Path]) -> None:
    if len(paths) != 1 and not 3 <= len(paths) <= 8:
        raise ValueError("Provide one photo or three to eight views")
    for path in paths:
        with Image.open(path) as source:
            focal = source.getexif().get_ifd(34665).get(41989)
            if focal and float(focal) < 12:
                raise ValueError(f"{path.name}: extreme wide-angle perspective")
            image = ImageOps.exif_transpose(source).convert("L")
        if min(image.size) < 480:
            raise ValueError(f"{path.name}: resolution too low")
        image.thumbnail((1024, 1024))
        pixels = np.asarray(image)
        if cv2.Laplacian(pixels, cv2.CV_64F).var() < 20:
            raise ValueError(f"{path.name}: blurred photo")
        for axis in (pixels, pixels.T):
            band = axis[len(axis)//8:-len(axis)//8]
            flat = (band.std(axis=1) < 2) & ((band.mean(axis=1) < 5) | (band.mean(axis=1) > 250))
            if np.convolve(flat.astype(int), np.ones(4), "valid").max() >= 4:
                raise ValueError(f"{path.name}: possible collage divider")
