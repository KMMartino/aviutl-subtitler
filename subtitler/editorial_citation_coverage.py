"""Identify selectable temporal cells that lack source-owned citation support."""
from typing import Any


def uncited_cells(packet: dict[str, Any]) -> list[tuple[float, float]]:
    points = sorted({row["source_ms"] for row in packet["boundaries"]})
    refs = packet["evidence"]
    cells = []
    for start, end in zip(points, points[1:]):
        if not any((start <= ref["start_ms"] < end) if ref["kind"] == "native_frame"
                   else ref["start_ms"] < end and ref["end_ms"] > start for ref in refs):
            cells.append((start, end))
    return cells
