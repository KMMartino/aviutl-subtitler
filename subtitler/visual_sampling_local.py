"""Local, deterministic frame filtering; no model or canonical backend dependency."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

import numpy as np
from PIL import Image, ImageOps


CONFIG: dict[str, int | float | str] = {
    "version": "local-regional-rgb-v1",
    "width": 480,
    "height": 270,
    "tile_width": 20,
    "tile_height": 15,
    "max_gap_ms": 3500,
    "pixel_change_threshold": 0.10,
    "global_mean_threshold": 0.025,
    "global_changed_fraction_threshold": 0.12,
    "tile_mean_threshold": 0.030,
    "tile_changed_fraction_threshold": 0.12,
}


def _load(path: str) -> np.ndarray:
    with Image.open(path) as original:
        image = ImageOps.exif_transpose(original).convert("RGB")
        image = image.resize(
            (int(CONFIG["width"]), int(CONFIG["height"])),
            Image.Resampling.BILINEAR,
        )
        return np.asarray(image, dtype=np.float32) / 255.0


def _difference(current: np.ndarray, reference: np.ndarray) -> dict[str, Any]:
    # The largest RGB difference also detects colored UI on equal-luminance scenery.
    delta = np.max(np.abs(current - reference), axis=2)
    strong = delta >= float(CONFIG["pixel_change_threshold"])
    tile_height, tile_width = int(CONFIG["tile_height"]), int(CONFIG["tile_width"])
    rows, cols = delta.shape[0] // tile_height, delta.shape[1] // tile_width
    tiles = delta.reshape(rows, tile_height, cols, tile_width)
    strong_tiles = strong.reshape(rows, tile_height, cols, tile_width)
    means = tiles.mean(axis=(1, 3))
    fractions = strong_tiles.mean(axis=(1, 3))
    notable_tiles = (means >= float(CONFIG["tile_mean_threshold"])) & (
        fractions >= float(CONFIG["tile_changed_fraction_threshold"])
    )
    tile_rows, tile_cols = np.where(notable_tiles)
    global_mean = float(delta.mean())
    global_fraction = float(strong.mean())
    global_change = global_mean >= float(CONFIG["global_mean_threshold"]) or (
        global_fraction >= float(CONFIG["global_changed_fraction_threshold"])
    )
    # Whole-image tiles cover central menus too; no game-specific subtitle rectangle.
    return {
        "global_mean": round(global_mean, 6),
        "global_changed_fraction": round(global_fraction, 6),
        "max_tile_mean": round(float(means.max()), 6),
        "max_tile_changed_fraction": round(float(fractions.max()), 6),
        "changed_tile_count": int(notable_tiles.sum()),
        "changed_tiles": [[int(row), int(col)] for row, col in zip(tile_rows, tile_cols)],
        "global_change": global_change,
        "regional_change": bool(notable_tiles.any()),
    }


def select_frames(frames: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    """Select chronological absolute-path records with string id and source_ms.

    No interpolation is performed. If candidates themselves contain gaps above
    3500ms, diagnostics explicitly report that the coverage guarantee is impossible.
    Both adjacent and retained-reference differences guard brief events and gradual
    changes. Thresholds are fixed in CONFIG and returned with every result.
    """
    records = list(frames)
    seen: set[str] = set()
    previous_time = -1
    for record in records:
        identity, time, path = record["id"], record["source_ms"], record["path"]
        if not isinstance(identity, str) or not identity or identity in seen:
            raise ValueError("Frame IDs must be nonempty unique strings")
        if isinstance(time, bool) or not isinstance(time, int) or time < 0:
            raise ValueError("source_ms must be a nonnegative integer")
        if time <= previous_time:
            raise ValueError("Frames must be in strictly increasing source_ms order")
        if not Path(path).is_absolute():
            raise ValueError("Frame paths must be absolute")
        seen.add(identity)
        previous_time = time

    selected: list[str] = []
    selected_times: list[int] = []
    decisions: list[dict[str, Any]] = []
    previous_image: np.ndarray | None = None
    retained_image: np.ndarray | None = None
    maximum_gap = int(CONFIG["max_gap_ms"])
    unsupported_gaps = [
        {"start_ms": left["source_ms"], "end_ms": right["source_ms"]}
        for left, right in zip(records, records[1:])
        if right["source_ms"] - left["source_ms"] > maximum_gap
    ]
    for index, record in enumerate(records):
        current = _load(str(record["path"]))
        reasons: list[str] = []
        comparisons: dict[str, Any] = {}
        if index == 0:
            reasons.append("first")
        else:
            assert previous_image is not None and retained_image is not None
            comparisons["previous_candidate"] = _difference(current, previous_image)
            comparisons["last_selected"] = _difference(current, retained_image)
            if any(score["global_change"] for score in comparisons.values()):
                reasons.append("global_change")
            if any(score["regional_change"] for score in comparisons.values()):
                reasons.append("regional_change")
            # With a 1s grid, choose at 3s, before the next candidate would give 4s.
            # This also works for irregular candidate spacing within the guarantee.
            if record["source_ms"] - selected_times[-1] >= maximum_gap or (
                index + 1 < len(records)
                and records[index + 1]["source_ms"] - selected_times[-1] > maximum_gap
            ):
                reasons.append("coverage")
        if index == len(records) - 1:
            reasons.append("last")
        if reasons:
            selected.append(record["id"])
            selected_times.append(record["source_ms"])
            retained_image = current
        decisions.append(
            {
                "id": record["id"],
                "source_ms": record["source_ms"],
                "selected": bool(reasons),
                "reasons": reasons or ["near_duplicate"],
                "comparisons": comparisons,
            }
        )
        previous_image = current

    observed_gap = max(
        (right - left for left, right in zip(selected_times, selected_times[1:])),
        default=0,
    )
    return {
        "selected_ids": selected,
        "diagnostics": {
            "config": dict(CONFIG),
            "candidate_count": len(records),
            "selected_count": len(selected),
            "discarded_count": len(records) - len(selected),
            "max_selected_gap_ms": observed_gap,
            "coverage_satisfied": observed_gap <= maximum_gap,
            "unsupported_candidate_gaps": unsupported_gaps,
            "decisions": decisions,
        },
    }
