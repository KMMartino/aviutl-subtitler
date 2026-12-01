"""Read-only integrity checks for the isolated batch's paired-media EXOs."""

from __future__ import annotations

import configparser
import hashlib
import json
from pathlib import Path
import sys


class LayerOverlap(ValueError):
    """Two EXO objects occupy an inclusive frame on the same layer."""


def verify(path: Path, *, paired: bool = True) -> dict[str, object]:
    data = path.read_bytes()
    config = configparser.RawConfigParser(strict=True)
    try:
        config.read_string(data.decode("cp932"))
        header = config["exedit"]
        length = int(header["length"])
        rate = int(header["rate"]) / int(header["scale"])
    except (configparser.Error, KeyError, ValueError, ZeroDivisionError) as exc:
        raise ValueError(f"{path.name}: invalid EXO header") from exc
    objects = [name for name in config.sections() if name.isdigit()]
    media: dict[int, list[tuple[int, int]]] = {layer: [] for layer in range(1, 5 if paired else 3)}
    references: set[str] = set()
    layers: dict[int, list[tuple[int, int]]] = {}
    for name in objects:
        start, end = int(config[name]["start"]), int(config[name]["end"])
        if not 1 <= start <= end <= length:
            raise ValueError(f"{path.name}: object {name} exceeds timeline: {start}..{end}/{length}")
        layer = int(config[name]["layer"])
        layers.setdefault(layer, []).append((start, end))
        if layer in media:
            media_section = config[f"{name}.0"] if f"{name}.0" in config else {}
            expected = "動画ファイル" if layer % 2 else "音声ファイル"
            if media_section.get("_name") != expected or not media_section.get("file"):
                raise ValueError(f"{path.name}: missing {expected} on media layer {layer}")
            media[layer].append((start, end))
    for layer, spans in layers.items():
        ordered = sorted(spans)
        if any(a[1] >= b[0] for a, b in zip(ordered, ordered[1:])):
            raise LayerOverlap(f"{path.name}: overlapping objects on layer {layer}")
    for name in config.sections():
        value = config[name].get("file", "")
        if value:
            if not Path(value).is_file():
                raise ValueError(f"{path.name}: missing media {value}")
            references.add(value)
    ranges = sorted(media[1])
    if not ranges or any(sorted(value) != ranges for value in media.values()):
        raise ValueError(f"{path.name}: media layers disagree")
    if ranges[0][0] != 1 or ranges[-1][1] != length:
        raise ValueError(f"{path.name}: incomplete media coverage")
    if any(left[1] + 1 != right[0] for left, right in zip(ranges, ranges[1:])):
        raise ValueError(f"{path.name}: overlapping or missing media frames")
    return {
        "file": str(path.resolve()),
        "sha256": hashlib.sha256(data).hexdigest(),
        "frames": length,
        "duration_seconds": length / rate,
        "objects": len(objects),
        "media_segments": len(ranges),
        "paired_segments": len(ranges) if paired else 0,
        "media_references": len(references),
        "integrity": "passed",
    }


if __name__ == "__main__":
    for argument in sys.argv[1:]:
        print(json.dumps(verify(Path(argument)), ensure_ascii=False))
