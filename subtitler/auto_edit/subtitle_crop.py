"""Literal pixel crops from model-observed subtitle layouts; never resize."""

import math
from pathlib import Path
from PIL import Image


def combined_region(layout, padding=0.02, *, full_width=True):
    boxes = [row for row in layout["frames"] if row["has_subtitle"]]
    if not boxes:
        raise ValueError("No subtitle-positive example located a crop region")
    for row in boxes:
        if not (0 <= row["left"] < row["right"] <= 1 and 0 <= row["top"] < row["bottom"] <= 1):
            raise ValueError("Invalid observed subtitle box")
    box = (
        max(0, min(r["left"] for r in boxes) - padding),
        max(0, min(r["top"] for r in boxes) - padding),
        min(1, max(r["right"] for r in boxes) + padding),
        min(1, max(r["bottom"] for r in boxes) + padding),
    )
    if full_width:
        # A few example lines locate the vertical layout, not the maximum length
        # of future subtitle text. Keep horizontal room without scaling pixels.
        box = (0, box[1], 1, box[3])
    if (box[2] - box[0]) * (box[3] - box[1]) >= 0.5:
        raise ValueError("Located region is too broad for a useful subtitle crop")
    return box


def crop_frame(source, target, region):
    target = Path(target)
    target.parent.mkdir(parents=True, exist_ok=True)
    with Image.open(source) as image:
        width, height = image.size
        left, top, right, bottom = region
        if not (0 <= left < right <= 1 and 0 <= top < bottom <= 1):
            raise ValueError("Invalid subtitle crop region")
        box = (math.floor(left * width), math.floor(top * height), math.ceil(right * width), math.ceil(bottom * height))
        result = image.crop(box)
        result.save(target, quality=95)
        return dict(original_size=[width, height], crop_size=list(result.size), pixel_box=box)
