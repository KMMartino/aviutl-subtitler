"""Bind all reference fields to the current immutable evidence packet."""
from copy import deepcopy
from typing import Any

from .editorial_entry_pacing import ENTRY_MODES, ENTRY_PACING_CONTRACT


def bind_local_schema(template: dict[str, Any], packet: dict[str, Any]) -> dict[str, Any]:
    schema = deepcopy(template)
    properties = schema["properties"]
    boundaries = [r["id"] for r in packet["boundaries"]]
    evidence = [r["id"] for r in packet["evidence"]]
    frames = [r["id"] for r in packet["frames"]]
    properties["source_id"]["enum"] = [packet["source_id"]]
    section = properties["sections"]["items"]["properties"]
    section['duration_frames']['description'] = (
        'Added crossfade duration only: hard requires 0; crossfade requires 1–120 frames. '
        'This is not a pause, quiet tail, or retained footage duration.')
    section['end_placement'] = dict(type='string', enum=['exact', 'native_black'],
        description='native_black only when this retained departure intentionally leaves on the native fade-to-black; '
                    'software locates the darkest neighboring source frame. Otherwise exact. Not an added crossfade.')
    required = properties['sections']['items']['required']
    if 'end_placement' not in required:
        required.append('end_placement')
    for key in ["start_id", "end_id"]:
        section[key]["enum"] = boundaries
    section["evidence_ids"]["items"]["enum"] = evidence
    fact = section["facts"]["items"]["properties"]
    fact["evidence_ids"]["items"]["enum"] = evidence
    fact["anchor_frame_id"]["enum"] = frames
    ledger = properties["unit_ledger"]["items"]["properties"]
    for key in ["setup_ids", "outcome_ids"]:
        ledger[key]["items"]["enum"] = evidence
    properties["entry_context_audits"]["description"] = ENTRY_PACING_CONTRACT
    audit_item = properties["entry_context_audits"]["items"]
    audit_item["required"] = [key for key in audit_item["required"] if key != "incoming_speech_id"]
    audit = audit_item["properties"]
    audit["start_id"]["enum"] = boundaries
    audit.pop("incoming_speech_id", None)
    audit["antecedent_frame_ids"]["items"]["enum"] = frames
    entry_value = audit["entry_value"]["properties"]
    entry_value["event_frame_id"]["enum"] = frames
    entry_value["mode"]["enum"] = list(ENTRY_MODES)
    properties["missing_context"] = dict(
        type="array", items=dict(type="object", additionalProperties=False,
        required=["start_id", "end_id", "kind", "reason"], properties=dict(
            start_id=dict(type="string", enum=boundaries),
            end_id=dict(type="string", enum=boundaries),
            kind=dict(type="string", enum=["preceding_context", "following_context", "speech_meaning", "visual_detail"]),
            reason=dict(type="string", minLength=1))))
    if "missing_context" not in schema["required"]:
        schema["required"].append("missing_context")
    return schema


def derive_native_entry_ids(plan: dict[str, Any], packet: dict[str, Any]) -> dict[str, Any]:
    """Attach deterministic sound metadata after validating editorial decisions.

    Historical model speech IDs are discarded, never interpreted as words or
    used to change the model's context status, rationale, or editorial choices.
    """
    result = deepcopy(plan)
    sections = {row["start_id"]: row for row in result["sections"]}
    for audit in result["entry_context_audits"]:
        section = sections[audit["start_id"]]
        start, end = section["start_ms"], section["end_ms"]
        incoming = sorted((row for row in packet["protected_audio"]
                           if start <= row["start_ms"] < min(end, start + 4000)),
                          key=lambda row: (row["start_ms"], row["id"]))
        audit.pop("incoming_speech_id", None)
        audit["incoming_sound_id"] = incoming[0]["id"] if incoming else "none"
    return result


def validate_native_entry_ids(plan: dict[str, Any], packet: dict[str, Any]) -> None:
    """Compatibility check: model-generated sound IDs have no authority."""
    derive_native_entry_ids(plan, packet)


def validate_native_readiness(plan: dict[str, Any], packet: dict[str, Any]) -> None:
    """A deferred decision must identify bounded evidence needed to resolve it."""
    missing = plan.get("missing_context")
    status = plan["continuation_status"]
    # Old ready candidates remain usable; old deferred candidates need a new
    # explicit request. Never infer readiness from the absence of a request.
    if missing is None and status == "sufficient_context":
        return
    if not isinstance(missing, list) or status not in {"sufficient_context", "needs_more_context"}:
        raise ValueError("Readiness requires explicit missing context")
    if bool(missing) != (status == "needs_more_context"):
        raise ValueError("Readiness contradicts missing context")
    boundaries = {row["id"]: row["source_ms"] for row in packet["boundaries"]}
    for request in missing:
        start, end = boundaries.get(request["start_id"]), boundaries.get(request["end_id"])
        if start is None or end is None or start >= end:
            raise ValueError("Missing context needs an ordered native boundary scope")
        if request["kind"] not in {"preceding_context", "following_context", "speech_meaning", "visual_detail"} or not request["reason"].strip():
            raise ValueError("Missing context needs an evidence kind and reason")
