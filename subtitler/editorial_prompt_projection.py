"""Scope editor context without changing authoritative packets or evidence IDs."""

from copy import deepcopy
import json
import re
from typing import Any


def packet_view(packet: dict[str, Any]) -> dict[str, Any]:
    view = deepcopy(packet)
    a, b = view["scope_ms"]
    context = [(max(0, a - 30000), b + 30000)]
    context += [(r["start_ms"], r["end_ms"]) for r in view.get("speech_thoughts", [])]
    context += [(r["start_ms"], r["end_ms"]) for r in view.get("event_context", {}).get("events", [])]
    story = view.get("shared_story", {})
    if isinstance(story.get("units"), list):
        story["units"] = [
            {k: v for k, v in u.items() if k not in ("start_id", "end_id")}
            for u in story["units"]
            if any(u["start_ms"] < hi and u["end_ms"] > lo for lo, hi in context)
        ]
        story["unit_scope"] = "Nearby and thought/event-linked owners; global story synopsis remains complete."

    # One semantic record can be local, neighboring and a thought member at once.
    # Keep those roles explicitly; they never establish exact lexical timing.
    fields = ["semantic_speech", "nearby_semantic_context", "crossing_transcript_context"]
    records: dict[str, dict[str, Any]] = {}
    roles = {}
    consistent = True
    for field in fields:
        if field not in view:
            continue
        roles[field] = [r["id"] for r in view[field]]
        for row in view[field]:
            previous = records.get(row["id"])
            if previous is not None and previous != row:
                consistent = False
            records[row["id"]] = row
    if roles and consistent:
        for field in roles:
            view.pop(field)
        view["speech_context"] = dict(
            records=sorted(records.values(), key=lambda r: (r["start_ms"], r["id"])), roles=roles
        )
    local_voices = {r["id"]: r for r in view.get("protected_audio", [])}
    if "context_voice_owners" in view:
        view["context_voice_owners"] = [r for r in view["context_voice_owners"] if local_voices.get(r["id"]) != r]

    # Definitions apply to observed/referenced concepts, including linked distant
    # context, not to every term learned anywhere in this recording.
    facts = view.pop("reference_facts", None)
    if isinstance(facts, list):
        corpus = json.dumps(
            {k: v for k, v in view.items() if k not in ("_editor_source_facts", "speech_timing_policy")},
            ensure_ascii=False,
        ).casefold()
        identities = {r.get("id") for r in view.get("evidence", [])}

        def relevant(fact: dict[str, Any]) -> bool:
            if fact.get("evidence_frame_id") in identities:
                return True
            term = fact.get("term", "")
            aliases = [term] + re.findall(r"[^\W_]+", term, flags=re.UNICODE)
            return any(
                len(t) >= 2
                and (
                    re.search(r"(?<![a-z0-9_])" + re.escape(t.casefold()) + r"(?![a-z0-9_])", corpus)
                    if t.isascii()
                    else t.casefold() in corpus
                )
                for t in aliases
            )

        view["reference_facts"] = [r for r in facts if relevant(r)]
    return view


def project(value: Any) -> Any:
    """Also project packets embedded in coordinated repairs; leave other records alone."""
    if isinstance(value, list):
        return [project(v) for v in value]
    if not isinstance(value, dict):
        return value
    if all(k in value for k in ("source_id", "scope_ms", "shared_story", "boundaries", "evidence", "treatment_route")):
        return packet_view(value)
    return {k: project(v) for k, v in value.items()}
