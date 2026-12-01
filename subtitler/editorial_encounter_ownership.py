"""Classify source episodes before giving the partitioner authority over gaps."""
from pathlib import Path
import json
import re
from bisect import bisect_left, bisect_right
from math import ceil, floor
from typing import Any

from .editorial_source_structure import resolve_source_units

RETRY_KINDS = ("boss_retries", "wave_retries")
ENCOUNTER_KINDS = ("boss_battle", *RETRY_KINDS)
MIN_SPLIT_ORDINARY_MS = 5_000
DETECTION_POLICY = """Identify major encounters from the source events.
Choose a boss_battle when one major opponent has a clear fight arc without an evidenced
restart. Use boss_retries for repeated attempts at the same boss, including its phases.
If replayed waves are the lead-in to retrying one major boss, use boss_retries for the full arc.
Use wave_retries only when defeat, reset or abandonment leads to restarting the same wave
sequence. New waves in one uninterrupted fight, regular combat and a boss phase change alone
are not retries. For a retry cite an earlier attempt, intervening reset and resumed attempt
as three ordered event IDs. Treat later resets and strategy changes as part of the same
encounter. Keep the complete arc through its win, reward, abandonment or end of recording.
Include preparation between attempts when it serves this encounter. Separate unrelated battles.
Review every reset lead, especially brief chains between much longer boss fights. 
Decide if evidence confirms a restart; these leads are clues. Use the first and last events containing the encounter edges. All supporting event IDs must
fall between those bounds, inclusive. A cinematic can occur inside the same encounter.
Return an empty list for any kind with no supported case. Describe each complete span in Japanese."""
GAP_POLICY = """The locked passages already have ownership. Partition only the remaining gaps,
using each gap's selectable boundaries. Cover each gap exactly once in order. A unit's
edges grant ownership, not permission to cut. Drafts for adjacent gaps can read context
from locked cutscenes, boss battles, boss_retries and wave_retries; leave those passages intact.
Partition ordinary gameplay at substantive observed activity changes. Give independent traversal,
backtracking, menus or inventory, waiting, and wind-downs their own ownership apart from distinct
combat encounters, interactions or discoveries. Keep tightly coupled phases of one task together,
such as obtaining an item and immediately reading its description. Use connected_thoughts to avoid
placing an ownership edge inside a continuing spoken thought. Choose natural, activity-complete
units. Distinct activities may typically run 30–90 seconds; duration is never a target. Keep one
continuing fight or activity together across minor changes. Every unit in a split gap must be at
least 5 seconds long; always fold any shorter fragment or brief pickup under 5 seconds into an
adjacent ordinary unit (it can still be kept or trimmed inside that unit). Use concise Japanese."""


def obj(**fields: Any) -> dict[str, Any]:
    return dict(type="object", properties=fields, required=list(fields), additionalProperties=False)


def enum(values: list[str] | tuple[str, ...]) -> dict[str, Any]:
    return dict(type="string", enum=list(values))


def is_cinematic_confirmation(value: dict[str, Any]) -> bool:
    return value.get("category") == "cinematic" and value.get("is_cutscene") is True


def detection_schema(events: list[dict[str, Any]]) -> dict[str, Any]:
    ref = enum([r["id"] for r in events])
    return obj(spans=dict(type="array", items=obj(
        kind=enum(ENCOUNTER_KINDS), first_id=ref, last_id=ref,
        evidence_ids=dict(type="array", items=ref, minItems=1),
        retry_sequence_ids=dict(type="array", items=ref, maxItems=3),
        purpose_ja=dict(type="string", minLength=1))))


def resolve_detections(value: dict[str, Any], events: list[dict[str, Any]]) -> dict[str, Any]:
    ordered = sorted(events, key=lambda r: (r["start_ms"], r["end_ms"]))
    positions = {e["id"]: i for i, e in enumerate(ordered)}
    spans: list[dict[str, Any]] = []
    for row in value["spans"]:
        if row["kind"] not in ENCOUNTER_KINDS:
            raise ValueError("Unsupported encounter type")
        first, last = positions[row["first_id"]], positions[row["last_id"]]
        refs = row["evidence_ids"]
        sequence = row["retry_sequence_ids"]
        if first > last or not refs or len(set(refs)) != len(refs) or not row["purpose_ja"].strip():
            raise ValueError("Passage needs ordered edges and distinct supporting evidence")
        if any(not first <= positions[ref] <= last for ref in (*refs, *sequence)):
            raise ValueError("Passage evidence falls outside its source envelope")
        if row["kind"] in RETRY_KINDS:
            indices = [positions[ref] for ref in sequence]
            if len(indices) != 3 or not indices[0] < indices[1] < indices[2]:
                raise ValueError("Retry needs ordered attempt, reset and resumed attempt evidence")
        elif sequence:
            raise ValueError("Only a retry passage has an attempt/reset/resume sequence")
        spans.append(dict(row, start_ms=ordered[first]["start_ms"], end_ms=ordered[last]["end_ms"]))
    spans.sort(key=lambda r: (r["start_ms"], r["end_ms"]))
    if any(a["end_ms"] > b["start_ms"] for a, b in zip(spans, spans[1:])):
        raise ValueError("Distinct encounters cannot overlap")
    return dict(spans=[dict(row, id=f"passage-{i:02}") for i, row in enumerate(spans, 1)])


def detection_job(run: Any, event_map: dict[str, Any]) -> dict[str, Any]:
    events = event_map["events"]
    evidence = [dict(id=r["id"], start_ms=r["start_ms"], end_ms=r["end_ms"],
                     summary_ja=r["summary_ja"]) for r in events]
    reset_leads = [r["id"] for r in evidence if re.search(
        r"死亡|敗北|リトライ|再挑戦|やり直|ゲームオーバー|game over|died|defeat|restart|retry",
        r["summary_ja"], re.IGNORECASE)]
    return dict(operation="source-encounter-detection", model="gpt-6.1-terra",
                reasoning_effort="low", images=[], schema=detection_schema(events),
                prompt=DETECTION_POLICY+"\n"
                +json.dumps(run.planner_payload(dict(source_id=run.SID, events=evidence, reset_leads=reset_leads)),
                            ensure_ascii=False, separators=(",", ":")))


def retry_parents(unit: dict[str, Any]) -> list[dict[str, Any]]:
    if unit.get("kind") == "cutscene":
        return []
    passage = unit.get("fixed_passage") or {}
    return [p for p in [passage, *passage.get("shared_voice_members", [])]
            if p.get("original_kind", p.get("kind", unit.get("kind"))) in RETRY_KINDS]


def project_attempts(row: dict[str, Any], lo: int, hi: int) -> dict[str, Any]:
    """Project parent facts through scene cuts and speech-safe owner edges."""
    parents = [row, *row.get("shared_voice_members", [])]
    if not any("intervals" in parent for parent in parents):
        return row

    def clip(key: str) -> list[dict[str, Any]]:
        return [dict(item, parent_id=parent["id"], start_ms=max(lo, item["start_ms"]),
                     end_ms=min(hi, item["end_ms"]))
                for parent in parents for item in parent.get(key, [])
                if item["start_ms"] < hi and lo < item["end_ms"]]

    intervals = []
    cursor = lo
    for interval in clip("intervals"):
        if cursor < interval["start_ms"]:
            intervals.append(dict(kind="unresolved", start_ms=cursor, end_ms=interval["start_ms"]))
        intervals.append(interval)
        cursor = interval["end_ms"]
    if cursor < hi:
        intervals.append(dict(kind="unresolved", start_ms=cursor, end_ms=hi))
    return dict(row, intervals=intervals, attempts=clip("attempts"), unresolved_coverage=clip("unresolved_coverage"))


def fixed_partition(spans: list[dict[str, Any]], boundaries: list[dict[str, Any]], duration: int
                    ) -> tuple[list[dict[str, Any]], dict[str, list[dict[str, Any]]], list[dict[str, Any]]]:
    points = {r["source_ms"]: r["id"] for r in boundaries}
    fixed = []
    # Existing fixed spans may predate category metadata. Enforce the new gate when present.
    scenes = [r for r in spans if r["kind"] == "cutscene"
              and ("category" not in (confirmation := r.get("visual_confirmation") or {})
                   or is_cinematic_confirmation(confirmation))]
    encounters = [r for r in spans if r["kind"] in ENCOUNTER_KINDS]
    for row in [*scenes, *encounters]:
        a, b = row["start_ms"], row["end_ms"]
        pieces = [(a, b)]
        if row["kind"] != "cutscene":
            for scene in scenes:
                lo, hi = scene["start_ms"], scene["end_ms"]
                pieces = [(x, y) for left, right in pieces for x, y in
                          ([(left, right)] if hi <= left or right <= lo
                           else [(left, lo), (hi, right)]) if x < y]
        for i, (lo, hi) in enumerate(pieces):
            if not 0 <= lo < hi <= duration:
                raise ValueError("Fixed passage lies outside source")
            start = points.setdefault(lo, f"fixed-edge-{lo}")
            end = points.setdefault(hi, f"fixed-edge-{hi}")
            passage = project_attempts(row, lo, hi)
            fixed.append(dict(id=f"{row['id']}:{i}", start_id=start, end_id=end,
                              start_ms=lo, end_ms=hi, kind=row["kind"], purpose_ja=row["purpose_ja"],
                              fixed_passage=passage))
    fixed.sort(key=lambda r: r["start_ms"])
    scopes = []
    cursor = 0
    for owner in fixed:
        edge = owner["start_ms"]
        if cursor > edge:
            raise ValueError("Fixed ownership overlaps")
        if cursor < edge:
            scopes.append((cursor, edge))
        cursor = owner["end_ms"]
    if cursor < duration:
        scopes.append((cursor, duration))
    ordered = [dict(id=identity, source_ms=ms) for ms, identity in sorted(points.items())]
    times = sorted(points)
    gaps = {f"gap_{i}": ordered[bisect_left(times, a):bisect_right(times, b)]
            for i, (a, b) in enumerate(scopes)}
    return fixed, gaps, ordered


def filter_gap_boundaries(
    gaps: dict[str, list[dict[str, Any]]],
    thoughts: list[dict[str, Any]],
) -> dict[str, list[dict[str, Any]]]:
    """Keep fixed gap edges while excluding interior choices that split a complete spoken thought."""
    active = [
        (float(t["start_ms"]), float(t["end_ms"]))
        for t in thoughts
        if t.get("status", "complete") == "complete"
        and t.get("start_ms") is not None
        and t.get("end_ms") is not None
        and float(t["start_ms"]) < float(t["end_ms"])
    ]
    if not active:
        return gaps
    active.sort()
    index = 0
    latest_end = float("-inf")
    filtered = {}
    for name, choices in gaps.items():
        interior = []
        for boundary in choices[1:-1]:
            point = boundary["source_ms"]
            while index < len(active) and active[index][0] < point:
                latest_end = max(latest_end, active[index][1])
                index += 1
            if latest_end <= point:
                interior.append(boundary)
        filtered[name] = [choices[0], *interior, choices[-1]]
    return filtered


def validate_gap(name: str, choices: list[dict[str, Any]], rows: list[dict[str, Any]],
                 minimum: int = MIN_SPLIT_ORDINARY_MS) -> list[dict[str, Any]]:
    points = {r["id"]: r["source_ms"] for r in choices}
    cursor = choices[0]["id"]
    seen = set()
    for row in rows:
        end = row["end_id"]
        if (row["start_id"] != cursor or end not in points or points[end] <= points[cursor]
                or row["kind"] != "ordinary" or row["id"] in seen or not row["purpose_ja"].strip()):
            raise ValueError(f"{name} requires contiguous ordinary units with unique IDs and a purpose")
        span = points[end] - points[cursor]
        if len(rows) > 1 and span < minimum:
            raise ValueError(f"{name} isolated tiny {span}ms fragment; merge fragments under {minimum}ms")
        seen.add(row["id"])
        cursor = end
    if cursor != choices[-1]["id"]:
        raise ValueError(f"{name} must fill its assigned scope")
    return rows


def assemble(value: dict[str, Any], locked: list[dict[str, Any]],
             gaps: dict[str, list[dict[str, Any]]], boundaries: list[dict[str, Any]],
             duration: int, *, min_split_ordinary_ms: int = MIN_SPLIT_ORDINARY_MS) -> dict[str, Any]:
    if set(value) != {"story_ja", *gaps}:
        raise ValueError("Unexpected gap keys")
    points = {r["id"]: r["source_ms"] for r in boundaries}
    units = list(locked)
    for name, choices in gaps.items():
        rows = validate_gap(name, choices, value[name], min_split_ordinary_ms)
        units.extend(dict(row, id=f"{name}:{row['id']}") for row in rows)
    units.sort(key=lambda r: points[r["start_id"]])
    return resolve_source_units(dict(units=units, story_ja=value["story_ja"]), boundaries, duration)


def detect(run: Any, packet: dict[str, Any], event_map: dict[str, Any], folder: Path) -> list[dict[str, Any]]:
    from .editorial_split_structure import checked
    proposed = checked(run, detection_job(run, event_map), folder/"proposals",
                       lambda v: resolve_detections(v, event_map["events"]))["spans"]
    from .editorial_scene_edges import confirm_cutscenes, scene_candidates
    scenes = scene_candidates(run, packet, folder/"scene-scan")
    confirmed_scenes = confirm_cutscenes(run, packet, scenes, folder/"cutscene-edges")
    from .editorial_encounter_timeline import refine_encounters
    encounters = refine_encounters(run, proposed, event_map["events"], packet,
                                   folder/"encounter-timelines", scenes=confirmed_scenes)
    confirmed = sorted([*confirmed_scenes, *encounters], key=lambda r: r["start_ms"])
    return prepare_fixed_spans(confirmed, packet["protected_audio"], run.DURATION,
                               packet.get("protected_visual_transitions", []))


def prepare_fixed_spans(confirmed: list[dict[str, Any]], voices: list[dict[str, Any]],
                        duration: int, visual_guards: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Preserve visual evidence dates while moving ownership outside active voice and fades."""
    guards = [*voices, *visual_guards]

    def safe(edge: float, *, left: bool) -> int:
        point = floor(edge) if left else ceil(edge)
        while crossing := [r for r in guards if r["start_ms"] < point < r["end_ms"]]:
            point = (floor(min(r["start_ms"] for r in crossing)) if left
                     else ceil(max(r["end_ms"] for r in crossing)))
        return max(0, min(point, duration))

    spans = []
    for row in confirmed:
        a, b = row["start_ms"], row["end_ms"]
        spans.append(dict(row, visual_start_ms=a, visual_end_ms=b,
                          start_ms=safe(a, left=True), end_ms=safe(b, left=False)))
    # A shared voice envelope can make two separately detected passages impossible
    # to own independently. Share the continuous span in that case.
    groups: dict[bool, list[dict[str, Any]]] = {True: [], False: []}
    for row in spans:
        group = groups[row["kind"] == "cutscene"]
        if group and group[-1]["end_ms"] > row["start_ms"]:
            prior = group[-1]
            prior["end_ms"] = max(prior["end_ms"], row["end_ms"])
            prior["purpose_ja"] += " / " + row["purpose_ja"]
            prior.setdefault("shared_voice_members", []).append(row)
            if prior["kind"] not in RETRY_KINDS and row["kind"] in RETRY_KINDS:
                prior["original_kind"] = prior["kind"]
                prior["kind"] = row["kind"]
        else:
            group.append(row)
    return sorted([*groups[True], *groups[False]], key=lambda r: r["start_ms"])








