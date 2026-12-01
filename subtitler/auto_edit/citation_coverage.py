"""Collect real source images for legal cells without any local citation evidence."""

from concurrent.futures import ThreadPoolExecutor
from subtitler.editorial_citation_coverage import uncited_cells


def enrich(run, packet):
    cells = uncited_cells(packet)
    # Sampling supports the decision; it does not certify an entire interval or add cut points.
    with ThreadPoolExecutor(max_workers=2) as pool:
        frames = list(
            pool.map(lambda span: run.frame((span[0] + span[1]) / 2, prefix="citation-coverage-frames"), cells)
        )
    known = {row["id"] for row in packet["evidence"]}
    for frame in frames:
        if frame["id"] in known:
            continue
        packet["frames"].append(frame)
        packet["evidence"].append(
            dict(id=frame["id"], kind="native_frame", start_ms=frame["source_ms"], end_ms=frame["source_ms"] + 1)
        )
        known.add(frame["id"])
    packet["frames"].sort(key=lambda frame: (frame["source_ms"], frame["id"]))
    packet["citation_coverage"] = dict(
        native_images_added=len(frames), basis="source-owned image in each otherwise uncited selectable cell"
    )
    if uncited_cells(packet):
        raise ValueError("A legal temporal cell still has no source-owned citation support")
    return packet
