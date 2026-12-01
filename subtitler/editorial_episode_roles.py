"""Bound special configuration treatment to preparation between runs, not menus."""
from typing import Any

ROLES = ("pre_run_configuration", "between_run_configuration", "active_run",
         "administrative_recovery", "encounter_attempt", "introduction_or_ending", "cutscene")

EPISODE_ROLE_POLICY = """Identify what the recording is doing before choosing its editorial treatment.
Pre-run configuration is substantial construction/configuration before a run begins, such as
character creation. Between-run configuration is substantial rebuilding/reselection between attempts.
An equipment screen, purchase, skill inspection, rest or small adjustment inside an ongoing run
is active_run, not a configuration episode merely because its UI resembles a setup screen.
Administrative recovery is off-task restoring/rebooting/loading, not character/run preparation.
Encounter attempts contain the meaningful gameplay challenge and its causal lead-in/outcome.
Use cutscene only for a confirmed, fixed source span of game-directed presentation.
Classify coarse coherent episodes, not a new episode for every screen or minor operation.
Use recorded state and surrounding progress; menu presence or silence alone cannot determine a role.
Supply source-owned evidence and a complete non-overlapping partition using native boundary IDs:
each cited native_frame must satisfy episode_start <= source_ms < episode_end (a frame at end_id
belongs to the next episode), and interval evidence must overlap the episode.
These are task roles, not blanket keep/remove/narrate instructions.
"""


def episode_role_schema(packet: dict[str, Any]) -> dict[str, Any]:
    boundary_ids = [b["id"] for b in packet["boundaries"]]
    evidence_ids = [e["id"] for e in packet["evidence"]]
    fields = {
        "start_id": {"type": "string", "enum": boundary_ids},
        "end_id": {"type": "string", "enum": boundary_ids},
        "role": {"type": "string", "enum": list(ROLES)},
        "reason_ja": {"type": "string", "minLength": 1},
        "evidence_ids": {"type": "array", "minItems": 1,
                         "items": {"type": "string", "enum": evidence_ids}},
    }
    return {"type": "object", "properties": {"episodes": {"type": "array", "minItems": 1,
            "items": {"type": "object", "properties": fields, "required": list(fields),
                      "additionalProperties": False}}}, "required": ["episodes"], "additionalProperties": False}


def validate_episode_roles(value: dict[str, Any], packet: dict[str, Any]) -> list[dict[str, Any]]:
    boundaries = {b["id"]: b["source_ms"] for b in packet["boundaries"]}
    refs = {e["id"]: e for e in packet["evidence"]}
    cursor, finish = packet["scope_ms"]
    result = []
    unrelated = []
    for episode in value["episodes"]:
        a, b = boundaries[episode["start_id"]], boundaries[episode["end_id"]]
        if a != cursor or not a < b <= finish:
            raise ValueError("Episode roles need ordered complete non-overlapping source coverage")
        if episode["role"] not in ROLES or not episode["reason_ja"].strip() or not episode["evidence_ids"]:
            raise ValueError("Episode role needs its classification and evidence")
        for identity in episode["evidence_ids"]:
            ref = refs.get(identity)
            if ref is None or not (a <= ref["start_ms"] < b if ref["kind"] == "native_frame"
                                   else ref["start_ms"] < b and ref["end_ms"] > a):
                unrelated.append(dict(scope_ms=[a, b], evidence_id=identity))
        result.append(dict(episode, start_ms=a, end_ms=b))
        cursor = b
    if cursor != finish:
        raise ValueError("Episode classification leaves source coverage missing")
    if unrelated:
        raise ValueError(f"Episode classification cites unrelated source evidence: {unrelated}")
    return result


EPISODE_EDITING_POLICY = """Use the supplied episode roles to scope specialized editing context.
Only pre_run_configuration and between_run_configuration use the long-setup condensation approach.
An active_run uses normal gameplay editing, including its small menus: select meaningful events,
trim dispensable process, and use occasional narration only for a genuine essential knowledge gap.
Never relabel those small adjustments as run preparation just to justify narrating each one.
Administrative recovery generally skips routine restoring work after establishing what went wrong,
then returns at meaningful completion; it does not automatically need a narration job.
Encounter attempts retain challenge, progression, distinct reactions and outcomes rather than
loading/reset work. Quiet demanding gameplay has independent value.
Role boundaries describe context and are not mandatory edit points. Narration may span multiple
references when they support one coherent idea; do not create a narration per role or menu.
"""

