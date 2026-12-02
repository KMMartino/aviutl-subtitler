"""Compose collected optional evidence into every source-owned planner packet."""
from copy import deepcopy
from typing import Any

from .game_dialogue_evidence import assert_game_dialogue_boundary, cut_safe_dialogue_guards
from .transition_evidence import assert_transition_boundary


FEATURES = ("terminology", "vocalizations", "visual_transitions", "game_dialogue")


def prepass_record(source_id: str, source_digest: str, terms: list[dict[str, Any]]) -> dict[str, Any]:
    """Terminology is the first component of an extensible pre-pass, not a glossary singleton."""
    if not source_id or len(source_digest) != 64:
        raise ValueError("Pre-pass requires source ownership")
    if any(t.get("source_id") != source_id or t.get("provenance") != "machine_collected"
           or t.get("status") != "confirmed" for t in terms):
        raise ValueError("Pre-pass cannot introduce unconfirmed or human test spellings")
    return {"source_id": source_id, "source_digest": source_digest, "version": 1,
            "components": {"terminology": {"status": "complete", "entries": deepcopy(terms)}},
            "future_components": [], "editorial_decisions": False}


def compose_feature_packet(packet: dict[str, Any], features: dict[str, Any]) -> dict[str, Any]:
    """Presence observations stay fallible; independently measured guards constrain cuts."""
    if packet["source_id"] != features["source_id"]:
        raise ValueError("Feature handoff belongs to another source")
    if any(features.get("status", {}).get(k) not in (
            {"complete", "complete_with_unknowns"} if k == "vocalizations" else {"complete"}) for k in FEATURES):
        raise ValueError("A combined run cannot silently omit an unfinished enabled feature")
    result = deepcopy(packet)
    a, b = result["scope_ms"]
    for key in ("protected_visual_transitions", "protected_game_dialogue", "optional_game_dialogue"):
        rows = features.get(key, []) if key == "optional_game_dialogue" else features[key]
        if any(r["source_id"] != result["source_id"]
               or r["source_digest"] != features["game_digest"] for r in rows):
            raise ValueError("Visual protection borrows foreign evidence")
        existing_refined = {
            r["id"]: r
            for r in result.get(key, [])
            if isinstance(r, dict)
            and r.get("timing_basis") == "native_subtitle_display_step"
            and r.get("source_id") == result["source_id"]
            and r.get("source_digest") == features["game_digest"]
        } if key in ("protected_game_dialogue", "optional_game_dialogue") else {}
        updated = []
        for r in rows:
            if not (r["start_ms"] <= b and r["end_ms"] >= a):
                continue
            prev = existing_refined.get(r.get("id"))
            if prev is not None and prev.get("coarse_display_ms") == [r["start_ms"], r["end_ms"]]:
                updated.append(deepcopy(prev))
            else:
                updated.append(deepcopy(r))
        result[key] = updated
    vocal = features["vocal_observations"]
    if any(r["source_id"] != result["source_id"] or r["source_digest"] != features["mic_digest"]
           or r["exact_cut_authority"] or r["lexical_replacement_allowed"]
           or r["event_extent_ms"] is not None for r in vocal):
        raise ValueError("Vocal observations cannot grant exact timing or replace words")
    result["vocal_observations"] = [deepcopy(r) for r in vocal
        if r["source_interval_ms"][0] < b and r["source_interval_ms"][1] > a]
    unknowns = features.get("vocal_inspection_unknowns", [])
    if any(r["binding"]["source_id"] != result["source_id"]
           or r["binding"]["source_digest"] != features["mic_digest"] for r in unknowns):
        raise ValueError("Unclassified vocal scope belongs to another source")
    result["vocal_inspection_unknowns"] = [deepcopy(r) for r in unknowns
        if r["binding"]["scope_ms"][0] < b and r["binding"]["scope_ms"][1] > a]
    from .terminology_products import editorial_references
    result["reference_facts"] = editorial_references(
        features['prepass'].get('components', {}).get('terminology', {}).get('entries', []),
        source_id=result['source_id'], scope_ms=(a,b))
    result["feature_integration"] = {"enabled": list(FEATURES), "selective_facecam": "deferred",
        "vocal_timing": "inspection_scope_only", "transition_coverage": "collected_candidates_only"}
    points = features.get("visual_cut_choices", [])
    known = {r["source_ms"] for r in result["boundaries"]}
    for point in points:
        if (point["source_id"] != result["source_id"] or point["source_digest"] != features["game_digest"]
                or point["timing_basis"] != "native_black_plateau_in_confirmed_fade"):
            raise ValueError("Black cut choice lacks native source-owned confirmation")
        t = point["candidate_ms"]
        if a < t < b and t not in known:
            result["boundaries"].append({"id": f"black-handoff-{t}", "source_ms": t})
            known.add(t)
    # Cut choices are filtered before the model selects them, rather than repaired afterward.
    choices = []
    dialogue = cut_safe_dialogue_guards(result)
    for row in result["boundaries"]:
        if row["source_ms"] in (a, b):
            choices.append(row)
            continue
        try:
            assert_transition_boundary(row["source_ms"], result["protected_visual_transitions"])
            assert_game_dialogue_boundary(row["source_ms"], dialogue)
        except ValueError:
            continue
        choices.append(row)
    result["boundaries"] = sorted(choices, key=lambda r: r["source_ms"])
    return result


FEATURE_POLICY = """Vocal observations identify sound classes somewhere inside inspection scopes;
they are not exact event timings or literal words. Evaluate expressive delivery, laughter, screams
and throat clearing independently of transcript length. Do not substitute narration over a distinctive
original reaction merely because the surrounding episode is configuration. Preserve its original
sound when selected; ask for bounded audio evidence if its extent matters. Do not assume all such
sounds are comedic or valuable. A class observation does not make the entire inspection clip valuable.
Unclassified inspection scopes are unknown, never negative evidence that no vocalization occurred.
Overlapping inspection scopes may describe the same sound; their count is not a count of reactions.
Reference facts contain source-supported meanings or identities, not editorial priorities. Story dialogue and uncertain
dialogue remain protected; generic combat barks may be omitted whole. Transition guards preserve
unfinished handoffs, while independently measured black plateaus can supply legal cut choices.
"""
