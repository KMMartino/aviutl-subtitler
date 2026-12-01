"""Compile dense visual-state evidence without dilating ordinary action anchors.

Inputs are the original candidate frames and a graph partitioning those frames.
No observations, images, graph records, or earlier selections are changed. The
soft budget follows source duration; declared significant events, explicit
transitions and uncertainty may exceed it. Full dense evidence remains the
caller's retrieval source.
"""

from __future__ import annotations

from bisect import bisect_left
from math import ceil
from typing import Any


GRAPH_STATES = ("menu", "traversal", "combat", "scripted_sequence", "transition", "uncertain")


def graph_schema(frames: list[dict[str, Any]]) -> dict[str, Any]:
    """Bind a strict chronological state-graph contract to candidate identities."""
    if not frames:
        raise ValueError("A graph request requires candidate frames")
    identities = [frame["id"] for frame in frames]
    properties = {
        "first_frame_id": {"type": "string", "enum": identities},
        "last_frame_id": {"type": "string", "enum": identities},
        "state": {"type": "string", "enum": list(GRAPH_STATES)},
        "summary_ja": {"type": "string"},
        "significant_frame_ids": {"type": "array", "items": {"type": "string", "enum": identities}},
    }
    episode = {"type": "object", "properties": properties,
               "required": list(properties), "additionalProperties": False}
    return {"type": "object", "properties": {
        "episodes": {"type": "array", "minItems": 1, "maxItems": len(frames), "items": episode}},
        "required": ["episodes"], "additionalProperties": False}


def validate_graph(frames: list[dict[str, Any]], graph: dict[str, Any]) -> None:
    """Reject missing, overlapping, reordered and foreign evidence partitions."""
    if not frames:
        raise ValueError("Graph validation requires candidate frames")
    identities = [frame["id"] for frame in frames]
    times = [frame["source_ms"] for frame in frames]
    if (any(not isinstance(identity, str) or not identity for identity in identities)
            or len(set(identities)) != len(identities)
            or any(type(time) is not int or time < 0 for time in times)
            or any(right <= left for left, right in zip(times, times[1:]))):
        raise ValueError("Candidate identities must be unique and times strictly increasing integers")
    lookup = {identity: index for index, identity in enumerate(identities)}
    expected = 0
    try:
        episodes = graph["episodes"]
        if not isinstance(episodes, list) or not episodes:
            raise ValueError("Graph needs a complete episode partition")
        for episode in episodes:
            first = lookup[episode["first_frame_id"]]
            last = lookup[episode["last_frame_id"]]
            points = [lookup[identity] for identity in episode["significant_frame_ids"]]
            if first != expected or last < first or any(not first <= point <= last for point in points):
                raise ValueError("Graph must partition candidates exactly with significant references inside each episode")
            if episode["state"] not in GRAPH_STATES or not isinstance(episode["summary_ja"], str):
                raise ValueError("Graph state or summary has an invalid type/value")
            expected = last + 1
    except (KeyError, TypeError) as error:
        raise ValueError("Graph contains a missing field or foreign frame reference") from error
    if expected != len(frames):
        raise ValueError("Graph must cover the first through last candidate exactly")


def compile_graph(
    frames: list[dict[str, Any]], graph: dict[str, Any], *, source_id: str,
    source_digest: str, scope_ms: tuple[int, int],
) -> dict[str, Any]:
    """Resolve full provenance into a durable absolute-time factual graph.

    Intervals partition sampled evidence. They are not certified transition/cut
    endpoints and confer no instruction to retain or omit any source material.
    """
    validate_graph(frames, graph)
    start, end = scope_ms
    if start < 0 or end <= start or any(not start <= frame["source_ms"] < end for frame in frames):
        raise ValueError("Graph scope must contain every source frame")
    lookup = {frame["id"]: frame for frame in frames}
    raw = graph["episodes"]
    episodes = []
    for index, episode in enumerate(raw):
        a = start if index == 0 else lookup[episode["first_frame_id"]]["source_ms"]
        b = end if index == len(raw) - 1 else lookup[raw[index + 1]["first_frame_id"]]["source_ms"]
        significant = sorted(set(episode["significant_frame_ids"]), key=lambda identity: lookup[identity]["source_ms"])
        episodes.append({
            "id": f"{source_id}:visual-state:{index:04}", "source_id": source_id,
            "start_ms": a, "end_ms": b, "state": episode["state"], "summary_ja": episode["summary_ja"],
            "significant_times_ms": [lookup[identity]["source_ms"] for identity in significant],
            "provenance": {"first_frame_id": episode["first_frame_id"],
                           "last_frame_id": episode["last_frame_id"], "significant_frame_ids": significant},
        })
    return {"source_id": source_id, "source_digest": source_digest, "scope_ms": [start, end],
            "episodes": episodes, "interpretation": "Sampled visual facts; no editorial preservation policy."}


def graph_context(packet_scope: tuple[int, int] | list[int], graph: dict[str, Any]) -> dict[str, Any]:
    """Project intersecting factual records without hidden-frame/image citations."""
    start, end = packet_scope
    if end <= start:
        raise ValueError("Packet scope must be a positive half-open interval")
    episodes = []
    for episode in graph.get("episodes", []):
        if episode["start_ms"] >= end or episode["end_ms"] <= start:
            continue
        episodes.append({
            key: episode[key] for key in ("id", "source_id", "start_ms", "end_ms", "state", "summary_ja")
        } | {"significant_times_ms": [time for time in episode["significant_times_ms"] if start <= time < end]})
    return {"source_id": graph["source_id"], "source_digest": graph["source_digest"],
            "scope_ms": [start, end], "episodes": episodes,
            "interpretation": "Dense sampled visual facts, not edit instructions; full frame provenance is stored separately."}


def select_frames(
    frames: list[dict[str, Any]],
    graph: dict[str, Any],
    *,
    observations: list[dict[str, Any]] | None = None,
    preserve_significant: bool = True,
    preserve_dialogue_turns: bool = True,
    target_spacing_ms: int = 3500,
    stable_gap_ms: int = 10000,
) -> dict[str, Any]:
    """Return chronological ``selected_ids`` and source-backed diagnostics.

    Keep all explicit transition/uncertain episode frames and their immediate
    context. Other state changes retain the two frames that bracket the change.
    Preserve each graph-declared significant ID exactly once before filling
    coverage gaps; significance never creates an implicit neighboring burst.
    The duration-derived budget is diagnostic, not permission to discard events.
    Explicit preserve_significant=False retains the aggressive experimental
    spacing mode. Optional observations protect every explicit non-stable
    transition_state and its bracketing context as well. By default, scripted
    character-subtitle content changes retain one representative frame each.
    """
    if target_spacing_ms <= 0 or stable_gap_ms < target_spacing_ms:
        raise ValueError("Require positive target spacing and a larger stable gap")
    if not frames:
        if graph.get("episodes") or observations:
            raise ValueError("Evidence cannot refer to an empty candidate stream")
        return {"selected_ids": [], "diagnostics": {"candidate_count": 0, "selected_count": 0}}
    identities = [frame["id"] for frame in frames]
    times = [frame["source_ms"] for frame in frames]
    if len(set(identities)) != len(identities) or any(b <= a for a, b in zip(times, times[1:])):
        raise ValueError("Candidate IDs must be unique and source times strictly increasing")
    lookup = {identity: index for index, identity in enumerate(identities)}
    episodes = graph.get("episodes", [])
    parsed = []
    significant: set[int] = set()
    expected = 0
    for episode in episodes:
        try:
            first = lookup[episode["first_frame_id"]]
            last = lookup[episode["last_frame_id"]]
            points = {lookup[identity] for identity in episode.get("significant_frame_ids", [])}
        except KeyError as error:
            raise ValueError("Graph contains a missing or unknown frame reference") from error
        if first != expected or last < first or any(not first <= point <= last for point in points):
            raise ValueError("Graph must partition candidates exactly, with significant IDs inside their episode")
        parsed.append((first, last, episode["state"]))
        significant.update(points)
        expected = last + 1
    if expected != len(frames):
        raise ValueError("Graph must cover the complete candidate stream")

    reasons: dict[int, set[str]] = {}

    def keep(index: int, reason: str) -> None:
        if 0 <= index < len(frames):
            reasons.setdefault(index, set()).add(reason)

    keep(0, "source_endpoint")
    keep(len(frames) - 1, "source_endpoint")
    for first, last, state in parsed:
        if state in {"transition", "uncertain"}:
            for index in range(first, last + 1):
                keep(index, state)
            keep(first - 1, state + "_context")
            keep(last + 1, state + "_context")
    for previous, following in zip(parsed, parsed[1:]):
        if previous[2] != following[2]:
            keep(previous[1], "state_boundary")
            keep(following[0], "state_boundary")

    observation_markers: set[int] = set()
    seen_observations: set[str] = set()
    for observation in observations or []:
        identity = observation["frame_id"]
        if identity not in lookup or identity in seen_observations:
            raise ValueError("Observation IDs must be unique candidate references")
        seen_observations.add(identity)
        state = observation.get("transition_state", "stable")
        if state != "stable":
            index = lookup[identity]
            observation_markers.add(index)
            keep(index, "observed_transition")
    # Dilate only real transition runs, once, rather than every event/anchor.
    for index in observation_markers:
        if index - 1 not in observation_markers:
            keep(index - 1, "observed_transition_context")
        if index + 1 not in observation_markers:
            keep(index + 1, "observed_transition_context")
    dialogue_turns: list[int] = []
    if preserve_dialogue_turns:
        previous_subtitle: str | None = None
        for observation in sorted(observations or [], key=lambda row: lookup[row["frame_id"]]):
            is_dialogue = (observation.get("activity") == "scripted_sequence"
                           and observation.get("dialogue_role") == "character_subtitle")
            text = " ".join(observation.get("screen_text_ja", "").split()) if is_dialogue else ""
            if not text:
                # An interruption ends the previous visible turn. An identical
                # later line can still be a new turn and needs its own evidence.
                previous_subtitle = None
            elif text != previous_subtitle:
                index = lookup[observation["frame_id"]]
                keep(index, "dialogue_turn")
                dialogue_turns.append(index)
                previous_subtitle = text
    if preserve_significant:
        for index in significant:
            keep(index, "graph_significant")
    protected_count = len(reasons)

    def nearest_frame(moment: float, first: int, last: int) -> int:
        position = bisect_left(times, moment, first, last + 1)
        candidates = [index for index in (position - 1, position) if first <= index <= last]
        return min(candidates, key=lambda index: (abs(times[index] - moment), index))

    # Coverage is a maximum gap, not a mandate to keep an episode's endpoint
    # neighbors. Prefer an already-cited significant frame near the midpoint.
    while True:
        ordered = sorted(reasons)
        gaps = [(times[right] - times[left], left, right) for left, right in zip(ordered, ordered[1:])
                if right > left + 1]
        gap, left, right = max(gaps, default=(0, 0, 0))
        if gap <= stable_gap_ms:
            break
        midpoint = (times[left] + times[right]) / 2
        central = [index for index in significant - reasons.keys()
                   if left < index < right and abs(times[index] - midpoint) <= gap / 4]
        point = (min(central, key=lambda index: (abs(times[index] - midpoint), index))
                 if central else nearest_frame(midpoint, left + 1, right - 1))
        keep(point, "stable_coverage")

    duration = times[-1] - times[0]
    soft_target = min(len(frames), ceil(duration / target_spacing_ms) + 1)
    while not preserve_significant and len(reasons) < soft_target:
        candidates = significant - reasons.keys()
        if not candidates:
            break
        # Temporal spacing provides repeatable compression without guessing the
        # meaning of Japanese free-text summaries or treating combat as fades.
        distances = {index: min(abs(times[index] - times[chosen]) for chosen in reasons)
                     for index in candidates}
        point = max(candidates, key=lambda index: (distances[index], -index))
        if distances[point] < target_spacing_ms:
            break
        keep(point, "graph_significant")

    selected = sorted(reasons)
    deferred = sorted(significant - reasons.keys())
    gaps = [times[right] - times[left] for left, right in zip(selected, selected[1:])]
    return {
        "selected_ids": [identities[index] for index in selected],
        "diagnostics": {
            "candidate_count": len(frames),
            "selected_count": len(selected),
            "soft_target": soft_target,
            "protected_count": protected_count,
            "budget_excess": max(0, len(selected) - soft_target),
            "maximum_selected_gap_ms": max(gaps, default=0),
            "target_spacing_ms": target_spacing_ms,
            "stable_gap_ms": stable_gap_ms,
            "preserve_significant": preserve_significant,
            "preserve_dialogue_turns": preserve_dialogue_turns,
            "dialogue_turn_count": len(dialogue_turns),
            "dialogue_turn_ids": [identities[index] for index in dialogue_turns],
            "significant_count": len(significant),
            "deferred_significant_ids": [identities[index] for index in deferred],
            "selection_reasons": {identities[index]: sorted(reasons[index]) for index in selected},
            "policy": ("preserve-significant; protect-transition-runs-and-state-brackets; sparse-stable-anchors"
                       if preserve_significant else
                       "aggressive-significant-spacing; protect-transition-runs-and-state-brackets; sparse-stable-anchors"),
            "dense_evidence_requires_retrieval": True,
        },
    }
