"""Ordinary-story selection contract with separately grounded narration facts."""

from __future__ import annotations

from typing import Any
from copy import deepcopy
from .game_dialogue_evidence import assert_game_dialogue_boundary, cut_safe_dialogue_guards
from .transition_evidence import assert_transition_boundary
from .editorial_review_context import predecessor_end
from .editorial_voice_cut_margin import permits_incidental_tail_cut


def evidence_owned(evidence: dict[str, Any], a: float, b: float, rate: int = 60) -> bool:
    """Native-frame ownership is half-open, with exported-frame rounding tolerance."""
    if evidence['kind'] == 'native_frame':
        t = evidence['start_ms']
        return a <= t < b or (t < a and round(a*rate/1000) == round(t*rate/1000))
    return evidence['start_ms'] < b and evidence['end_ms'] > a


def continuous_keep_sections(sections: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Continuous original media is one passage, including its full quote owners."""
    merged: list[dict[str, Any]] = []
    for original in sections:
        row = deepcopy(original)
        if (
            merged
            and row["treatment"] == merged[-1]["treatment"] == "keep"
            and merged[-1]["end_ms"] == row["start_ms"]
            and row["transition"] == "hard"
        ):
            prior = merged[-1]
            prior["end_ms"], prior["end_id"] = row["end_ms"], row["end_id"]
            prior["evidence_ids"] = list(dict.fromkeys(prior["evidence_ids"] + row["evidence_ids"]))
        else:
            merged.append(row)
    return merged



def local_reference_diagnostics(value: dict[str, Any], packet: dict[str, Any]) -> list[dict[str, Any]]:
    """Report every out-of-section reference together, not one expensive retry each."""
    boundaries = {r["id"]: r["source_ms"] for r in packet["boundaries"]}
    refs = {r["id"]: r for r in packet["evidence"]}
    rate = packet.get("export_rate", 60)
    problems = []
    for section in value["sections"]:
        a, b = boundaries.get(section["start_id"]), boundaries.get(section["end_id"])
        if a is None or b is None:
            continue
        identities = list(section["evidence_ids"])
        for fact in section["facts"]:
            identities.extend(fact["evidence_ids"])
            identities.append(fact["anchor_frame_id"])
        bad = []
        for identity in dict.fromkeys(identities):
            if identity not in refs:
                continue
            ref = refs[identity]
            valid = evidence_owned(ref,a,b,rate)
            if not valid:
                bad.append(identity)
        if bad:
            problems.append(dict(start_id=section["start_id"], end_id=section["end_id"],
                                 scope_ms=[a, b], unrelated_ids=bad))
    return problems


def validate_local_plan(value: dict[str, Any], packet: dict[str, Any]) -> dict[str, Any]:
    if value["source_id"] != packet["source_id"]:
        raise ValueError("Local plan belongs to a different source")
    boundaries = {row["id"]: row["source_ms"] for row in packet["boundaries"]}
    refs = {row["id"]: row for row in packet["evidence"]}
    rate = packet.get("export_rate", 60)
    if type(rate) is not int or rate <= 0:
        raise ValueError("Invalid export frame rate")

    def owned(evidence: dict[str, Any], a: float, b: float) -> bool:
        return evidence_owned(evidence,a,b,rate)

    cursor, scope_end = packet["scope_ms"]
    output = []
    for section in value["sections"]:
        a, b = boundaries[section["start_id"]], boundaries[section["end_id"]]
        if a != cursor or b <= a or b > scope_end:
            raise ValueError("Local sections must partition the complete scope in order")
        kind = section["treatment"]
        if kind != 'remove' and any(s['start_ms'] < b and a < s['end_ms']
                                    for s in packet.get('retry_omissions', [])):
            raise ValueError('Cannot restore a fixed retry omission')
        if section.get('end_placement', 'exact') not in {'exact', 'native_black'}:
            raise ValueError('Unknown departure placement intent')
        if kind not in {"keep", "remove", "narrate"}:
            raise ValueError("Unknown local treatment")
        if packet.get("require_narration_purpose"):
            purpose = section.get("narration_purpose", "")
            if not isinstance(purpose, str) or ((kind == "narrate") != bool(purpose.strip())):
                raise ValueError("Narration needs one explicit purpose; other treatments leave it empty")
        ids = section["evidence_ids"]
        if not ids or len(ids) != len(set(ids)) or set(ids) - refs.keys():
            raise ValueError("Local treatment needs distinct known evidence")
        unrelated = [identity for identity in ids if not owned(refs[identity], a, b)]
        if unrelated:
            raise ValueError(f"Treatment cites unrelated source context: section {section['start_id']}..{section['end_id']} ({a}..{b}ms), references {unrelated}. All reference ownership defects: {local_reference_diagnostics(value, packet)}. Frame intervals are half-open: a frame at end_ms belongs to the following section.")
        for fact in section["facts"]:
            if not fact["statement"].strip() or not fact["evidence_ids"]:
                raise ValueError("Narration fact must be affirmative and grounded")
            if set(fact["evidence_ids"]) - refs.keys():
                raise ValueError("Narration fact cites unknown evidence")
            anchor = refs.get(fact["anchor_frame_id"])
            if anchor is None or anchor["kind"] != "native_frame" or not owned(anchor, a, b):
                raise ValueError("Narration fact needs a local native frame")
            if any(not owned(refs[identity], a, b) for identity in fact["evidence_ids"]):
                raise ValueError(f"Narration fact borrows unrelated context. All reference ownership defects: {local_reference_diagnostics(value, packet)}")
            if all(refs[identity]["kind"] == "exact_words" for identity in fact["evidence_ids"]):
                raise ValueError("Spoken words belong in the separate quotation row")
        if (kind == "narrate") != bool(section["facts"]):
            raise ValueError("Only narration receives its factual reference list")
        output.append(dict(section, start_ms=a, end_ms=b))
        cursor = b
    if cursor != scope_end:
        raise ValueError("Local plan omits the end of its scope")
    # The final presentation changes may move speech under narration or delete it;
    # a surviving original passage must never resume inside supplied words/reactions.
    for index, section in enumerate(output):
        if section["treatment"] != "keep":
            continue
        previous_continuous = index > 0 and output[index - 1]["treatment"] == "keep"
        next_continuous = index + 1 < len(output) and output[index + 1]["treatment"] == "keep"
        departure_to_omission = index + 1 < len(output) and output[index + 1]["treatment"] == "remove"
        for point, uninterrupted, eligible_tail_cut in [
            (section["start_ms"], previous_continuous, False),
            (section["end_ms"], next_continuous, departure_to_omission),
        ]:
            if uninterrupted:
                continue
            if point in packet["scope_ms"]:
                continue
            if any(
                row["start_ms"] < point < row["end_ms"]
                and not (eligible_tail_cut and permits_incidental_tail_cut(row, point, packet))
                for row in packet["protected_audio"]
            ):
                raise ValueError("Original audio boundary splits protected speech or reaction")
    retained = [section for section in output if section["treatment"] != "remove"]
    game_guards = cut_safe_dialogue_guards(packet)
    continuous_exterior = packet.get("exterior_game_audio_retained") or packet.get("natural_source_extent")
    for index, section in enumerate(retained):
        unchanged_exterior_start = continuous_exterior and section["start_ms"] == packet["scope_ms"][0]
        unchanged_exterior_end = continuous_exterior and section["end_ms"] == packet["scope_ms"][1]
        if (not index or retained[index - 1]["end_ms"] != section["start_ms"]) and not unchanged_exterior_start:
            assert_game_dialogue_boundary(section["start_ms"], game_guards)
        if (
            index + 1 == len(retained) or retained[index + 1]["start_ms"] != section["end_ms"]
        ) and not unchanged_exterior_end:
            assert_game_dialogue_boundary(section["end_ms"], game_guards)
    if packet.get("exterior_game_audio_retained"):
        if output[0]["treatment"] == "remove":
            assert_game_dialogue_boundary(packet["scope_ms"][0], game_guards)
        if output[-1]["treatment"] == "remove":
            assert_game_dialogue_boundary(packet["scope_ms"][1], game_guards)
    visual_guards = packet.get("protected_visual_transitions", [])
    for index, section in enumerate(retained):
        if section["start_ms"] != packet["scope_ms"][0] and (
            index == 0 or retained[index - 1]["end_ms"] != section["start_ms"]
        ):
            assert_transition_boundary(section["start_ms"], visual_guards)
        if section["end_ms"] != packet["scope_ms"][1] and (
            index + 1 == len(retained) or retained[index + 1]["start_ms"] != section["end_ms"]
        ):
            assert_transition_boundary(section["end_ms"], visual_guards)
    # Only shared ownership edges are fixed upstream. A standalone excerpt's
    # exterior cut must still pass the normal transition check.
    units = packet.get("shared_story", {}).get("units", [])
    fixed_edges = {u["end_ms"] for u in units} & {u["start_ms"] for u in units}
    if output[0]["treatment"] == "remove" and packet["scope_ms"][0] not in fixed_edges:
        assert_transition_boundary(packet["scope_ms"][0], visual_guards)
    if output[-1]["treatment"] == "remove" and packet["scope_ms"][1] not in fixed_edges:
        assert_transition_boundary(packet["scope_ms"][1], visual_guards)
    transition_errors = []
    for index, section in enumerate(retained):
        previous_end = retained[index - 1]['end_ms'] if index else predecessor_end(packet)
        if previous_end is None or previous_end == section["start_ms"]:
            if section["transition"] != "hard" or section["duration_frames"] != 0:
                transition_errors.append(f"{section['start_id']}: No added transition without a real presentation discontinuity; use hard and duration_frames=0")
        elif section["transition"] in ("crossfade", "dip_to_black"):
            if not 1 <= section["duration_frames"] <= 120:
                transition_errors.append(f"{section['start_id']}: Transition duration outside native contract")
        elif section["transition"] != "hard" or section["duration_frames"] != 0:
            transition_errors.append(f"{section['start_id']}: Hard cut cannot carry crossfade duration; duration_frames must be 0")
        if section["relation"] == "motion_match" and section["transition"] != "hard":
            transition_errors.append(f"{section['start_id']}: Motion matching needs one instantaneous hard cut")
    if transition_errors:
        raise ValueError('Transition contract failures: '+'; '.join(transition_errors))
    return dict(value, sections=output)


def linked_thoughts(packet: dict[str, Any], source: dict[str, Any] | None = None
                    ) -> list[dict[str, Any]]:
    """Resolve acoustic ownership through explicit source-owned links only."""
    def index(field: str) -> dict[str, Any]:
        return {row['id']: row for data in (source or {}, packet) for row in data.get(field, [])
                if row.get('source_id') == packet['source_id']}

    members, voices = index('semantic_speech'), index('protected_audio')
    envelopes = index('voice_cut_envelopes')
    result = []
    for thought in packet.get('speech_thoughts', []):
        ids = thought.get('member_ids', [])
        links = [members.get(member, {}).get('voice_ids', []) for member in ids]
        resolved = bool(ids) and all(links) and all(v in voices for group in links for v in group)
        rows = [envelopes.get(v, voices[v]) for v in dict.fromkeys(v for group in links for v in group)
                if v in voices]
        result.append(dict(thought, voices=rows, resolved=resolved and thought['status'] == 'complete'))
    return result


def thought_split_at(packet: dict[str, Any], point: float, source: dict[str, Any] | None = None
                     ) -> str | None:
    if point in packet['scope_ms']:
        return None
    for thought in linked_thoughts(packet, source):
        rows = thought['voices']
        if thought['resolved'] and any(a['id'] != b['id'] and a['start_ms'] < point
                                       and point <= b['start_ms'] for a in rows for b in rows):
            return str(thought['id'])
    return None


def assert_changed_audio_edges(base: dict[str, Any], plan: dict[str, Any], packet: dict[str, Any],
                               source: dict[str, Any] | None = None) -> None:
    def edges(value: dict[str, Any]) -> set[tuple[float, bool]]:
        rows = value['sections']
        return {(a['end_ms'], a['treatment'] == 'keep') for a, b in zip(rows, rows[1:])
                if (a['treatment'] == 'keep') != (b['treatment'] == 'keep')}

    for point, _ in edges(plan) - edges(base):
        thought = thought_split_at(packet, point, source)
        if thought:
            raise ValueError(f'Recovery boundary {point} splits complete voiced thought {thought}')
