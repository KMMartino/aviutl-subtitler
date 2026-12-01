"""Require a concrete incoming event instead of treating silent entry as success."""
from typing import Any


PUNCTUAL_TARGET_MS = 200
PUNCTUAL_LIMIT_MS = 400
ESTABLISHING_LIMIT_MS = 5000
ACTIVE_BUILDUP_MINIMUM_MS = 3000
ENTRY_MODES = ("punctual_event", "essential_establishing", "active_buildup", "motion_continuity")

ENTRY_PACING_CONTRACT = (
    "Provide exactly one entry_context_audits item for each keep section immediately "
    "following a remove section, or opening after an omitted neighbor (except a fixed "
    "cutscene or deterministic continuous keep_whole plan). Optional audits may describe "
    "other keep entries. Every audit "
    "start_id must name a keep section start; never audit remove or narrate sections "
    "or duplicate a start_id. Every supplied audit must cite an event frame within "
    "that keep section and explain its viewer-relevant entry purpose. Cite the actual "
    "onset of a punctual event, the payoff for essential establishing or active buildup, "
    "or an incoming motion frame near the cut for motion continuity."
)


def neighbor_omissions(index, roster):
    """Read the touching edges of represented owners; gaps have unknown selection."""
    start, end = roster[index][0]
    left, right = roster.get(index - 1), roster.get(index + 1)
    return dict(left_neighbor_omitted=left[2] if left and left[0][1] == start else None,
                right_neighbor_omitted=right[1] if right and right[0][0] == end else None)


def selection_edges(owners):
    return {i: (packet["scope_ms"], sections[0]["treatment"] == "remove", sections[-1]["treatment"] == "remove")
            for i, plan, packet in owners if (sections := plan["sections"])}


def needs_opening_audit(plan: dict[str, Any], packet: dict[str, Any]) -> bool:
    sections = plan["sections"]
    if not sections or sections[0]["treatment"] != "keep":
        return False
    if (packet.get("fixed_passage") or {}).get("kind") == "cutscene" or (
            packet.get("treatment_route") or {}).get("route") == "cutscene":
        return False
    return not (packet.get("keep_whole") and not packet.get("retry_decisions") and len(sections) == 1
                and plan.get("continuation_status", "sufficient_context") == "sufficient_context")


def validate_entry_pacing(audits: list[dict[str, Any]], plan: dict[str, Any], packet: dict[str, Any]) -> None:
    frames = {f["id"]: f for f in packet["frames"]}
    sections = plan["sections"]
    entries = [r for i, r in enumerate(sections) if i and r["treatment"] == "keep" and sections[i-1]["treatment"] == "remove"]
    if (packet.get("neighbor_omissions") or {}).get("left_neighbor_omitted") and needs_opening_audit(plan, packet):
        entries.append(sections[0])
    kept = {r["start_id"]: r for r in sections if r["treatment"] == "keep"}
    by_start = {a["start_id"]: a for a in audits}
    if len(by_start) != len(audits):
        raise ValueError("Duplicate incoming pacing audit start_id; provide one audit per keep entry")
    missing = {r["start_id"] for r in entries} - set(by_start)
    if missing:
        raise ValueError(f"Missing incoming pacing audits for keep entries after remove or an omitted neighbor: {sorted(missing)}")
    unexpected = set(by_start) - set(kept)
    if unexpected:
        raise ValueError(f"Incoming pacing audit start_id must name a keep section, not narrate/remove: {sorted(unexpected)}")
    # Narration can compress source time, so returning to original footage has
    # meaningful entry pacing too. Optional audits receive the same checks as cuts.
    for start_id, audit in by_start.items():
        row = kept[start_id]
        focus = audit["entry_value"]
        frame = frames.get(focus["event_frame_id"])
        if frame is None or not row["start_ms"] <= frame["source_ms"] < row["end_ms"]:
            raise ValueError("Incoming event must be visible in its retained section")
        if not focus["reason"].strip():
            raise ValueError("Incoming pacing needs a viewer-relevant reason")
        lead = frame["source_ms"] - row["start_ms"]
        mode = focus["mode"]
        # Native audio edges and sampled video timestamps use different grids.
        # One exported frame is an integrity tolerance, not extra edit padding.
        frame_handle_ms = 1000 / packet.get("export_rate", 60)
        if mode in {"punctual_event", "motion_continuity"} and lead > PUNCTUAL_LIMIT_MS + frame_handle_ms:
            raise ValueError("Immediate entry leaves excessive lead-in")
        if mode == "essential_establishing" and lead > ESTABLISHING_LIMIT_MS + frame_handle_ms:
            raise ValueError("Establishing entry exceeds the time allowed to register its specific detail")
        if mode == "active_buildup" and lead < ACTIVE_BUILDUP_MINIMUM_MS:
            raise ValueError("Active buildup needs at least 3000ms before the payoff begins")
        if mode not in ENTRY_MODES:
            raise ValueError("Unknown incoming pacing purpose")
