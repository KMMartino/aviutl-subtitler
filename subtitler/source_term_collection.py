"""Confirm collected spellings against a separate literal source transcription."""

from typing import Any


def confirmed_source_terms(
    candidates: list[dict[str, Any]],
    literal_frames: list[dict[str, Any]],
    native_frames: list[dict[str, Any]],
    *,
    source_id: str,
) -> list[dict[str, Any]]:
    if not source_id:
        raise ValueError("Vocabulary needs a source identity")
    frames = {f["id"]: f for f in native_frames}
    if len(frames) != len(native_frames):
        raise ValueError("Duplicate native vocabulary frames")
    literals = {f["frame_id"]: f["legible_text"] for f in literal_frames}
    if len(literals) != len(literal_frames) or set(literals) != set(frames):
        raise ValueError("Independent text must cover exactly the supplied native frames")
    output: list[dict[str, Any]] = []
    seen: set[tuple[str, str]] = set()
    for candidate in candidates:
        term = candidate["surface"].strip()
        if not term or candidate["clarity"] != "clear":
            continue
        ids = candidate["evidence_frame_ids"]
        if not ids or len(set(ids)) != len(ids) or set(ids) - set(frames):
            raise ValueError("Collected vocabulary cites invalid native frames")
        for identity in ids:
            if term not in literals[identity] or (term, identity) in seen:
                continue
            seen.add((term, identity))
            stamp = frames[identity]["source_ms"]
            if type(stamp) is not int or stamp < 0:
                raise ValueError("Invalid vocabulary source timestamp")
            output.append(dict(
                term=term, reading="", source_id=source_id,
                evidence_scope_ms=[stamp, stamp + 1], status="confirmed",
                provenance="machine_collected", evidence_frame_id=identity,
                reading_status="not_collected", confirmation="independent_literal_match",
            ))
    return output
