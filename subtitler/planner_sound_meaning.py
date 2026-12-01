"""Expose approximate aligned text near native sound owners without timing claims."""
from typing import Any


def aligned_sound_context(sounds: list[dict[str, Any]], tokens: list[dict[str, Any]]) -> list[dict[str, Any]]:
    rows = []
    usable = [t for t in tokens if t.get("start") is not None and t.get("end") is not None
              and t["start"] < t["end"]]
    for sound in sounds:
        relevant = [t for t in usable if t["start"] * 1000 < sound["end_ms"] and t["end"] * 1000 > sound["start_ms"]]
        rows.append(dict(sound_id=sound["id"], start_ms=sound["start_ms"], end_ms=sound["end_ms"],
                         candidate_text="".join(t["text"] for t in relevant),
                         basis="approximate_ctc_overlap_not_verified_lexical_ownership"))
    return rows
