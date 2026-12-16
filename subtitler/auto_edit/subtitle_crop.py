"""Literal pixel crops from model-observed subtitle layouts; never resize."""

import math
from pathlib import Path
import numpy as np
from PIL import Image, ImageFilter


def _lettering(path):
    with Image.open(path) as image:
        gray = image.convert("L")
    pixels = np.asarray(gray, dtype=np.float32)
    return (pixels > 100) & (pixels - np.asarray(gray.filter(ImageFilter.GaussianBlur(1))) > 27)


def _misplaced(box, agreed, path):
    """Require visible strokes in the consensus band and little evidence at the reported position."""
    strokes = _lettering(path)
    h, w = strokes.shape
    left, right = math.floor(box["left"] * w), math.ceil(box["right"] * w)

    def count(top, bottom):
        return np.count_nonzero(strokes[math.floor(top*h):math.ceil(bottom*h), left:right])

    expected = count(max(r["top"] for r in agreed), min(r["bottom"] for r in agreed))
    observed = count(box["top"], box["bottom"])
    return expected >= 40 and observed < 10


def content_region(region, frames, text):
    """Check a narrow presence strip for a second row above it before comparing words."""
    left, top, right, bottom = region
    height = bottom - top
    if height >= .12:
        return region
    candidates = {}
    for frame in frames:
        caption = text.get(frame["id"], "")
        if "\n" in caption or "／" in caption:
            candidates.setdefault(caption, frame)
    # A line separator is only a hint. Require recurring aligned lettering in
    # two distinct observations before including an extra row for this recording.
    witnesses = []
    for caption in sorted(candidates, key=len, reverse=True)[:8]:
        mask = _lettering(candidates[caption]["path"])
        h, w = mask.shape
        ink = mask[:, w//3:2*w//3].sum(axis=1)
        start = max(0, math.floor((top - height) * h))
        split = math.floor(top * h)
        active = ink > max(5, w * .012)
        above = np.flatnonzero(active[start:split]) + start
        if len(above) < 5 or active[split:math.ceil(bottom*h)].sum() < 5:
            continue
        upper = float(above[0]) / h
        for other in witnesses:
            if abs(upper - other) <= .01:
                return (left, max(0, min(upper, other) - .02), right, bottom)
        witnesses.append(upper)
    return region


def _positive_boxes(layout):
    boxes = [row for row in layout["frames"] if row["has_subtitle"]]
    for row in boxes:
        if not (0 <= row["left"] < row["right"] <= 1 and 0 <= row["top"] < row["bottom"] <= 1):
            raise ValueError("Invalid observed subtitle box")
    return boxes


def consensus_layout(layout, examples):
    """Retain alternate layouts unless four independent examples contradict one isolated box."""
    rows = layout["frames"]
    if [r["frame_id"] for r in rows] != [f["id"] for f in examples]:
        raise ValueError("Subtitle layout ownership mismatch")
    positive = _positive_boxes(layout)
    if len(positive) == 5:
        for i, box in enumerate(positive):
            others = positive[:i] + positive[i+1:]
            if max(r["top"] for r in others) >= min(r["bottom"] for r in others):
                continue
            # A speaker label or second line extending the usual band is legitimate.
            if any(box["top"] < r["bottom"] and box["bottom"] > r["top"] for r in others):
                continue
            if _misplaced(box, others, examples[i]["path"]):
                return {"frames": others}
    return layout


def combined_region(layout, padding=0.02, *, full_width=True):
    boxes = _positive_boxes(layout)
    if not boxes:
        raise ValueError("No subtitle-positive example located a crop region")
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
