"""Source checks and small endpoint adjustments after editorial selection."""

from copy import deepcopy
from pathlib import Path

from subtitler.editorial_boundary_compile import (
    compile_departures,
    clear_join,
    departure_failed,
    joins,
    context_clear,
    with_discovered_options,
    certified_findings,
)


def _overlay_arrival_black(run, packet, plan, findings):
    try:
        from . import black_boundary_refinement as black_mod
    except ModuleNotFoundError:
        return findings, []
    overlay = getattr(black_mod, "overlay_arrival_black", None)
    if overlay is None:
        return findings, []
    return overlay(run, packet, plan, findings)


def _apply_arrival_black_placement(run, packet, plan, folder, validate):
    try:
        from . import black_boundary_refinement as black_mod
    except ModuleNotFoundError:
        return packet, plan, []
    trim = getattr(black_mod, "apply_arrival_black", None)
    if trim is None:
        return packet, plan, []
    return trim(run, packet, plan, folder, validate)


def apply(run, packet, candidate, folder, validate, *, context_check=True):
    from .join_assessment import assess
    from .boundary_refinement import refine_motion
    from subtitler.editorial_cut_benefit import compile_join_transitions, worthwhile

    folder = Path(folder)
    material, plan = deepcopy(packet), deepcopy(candidate)
    if plan["continuation_status"] != "sufficient_context" or plan.get("missing_context"):
        return material, plan, dict(status="needs_context", changes=[], findings=[])
    if any(s["treatment"] == "narrate" for s in plan["sections"]):
        return material, plan, dict(status="escalate", reason="narration_tradeoff", changes=[], findings=[])
    black_placement = []
    if any(s.get("end_placement") == "native_black" for s in plan["sections"]):
        from .black_boundary_refinement import apply as place_black

        material, plan, black_placement = place_black(run, material, plan, folder, validate)
    voice_tail_changes = []
    if material.get("voice_cut_envelopes"):
        from .voice_tail_placement import apply as place_voice_tail

        material, plan, voice_tail_changes = place_voice_tail(run, material, plan, folder, validate)
    material, plan, arrival_black_placement = _apply_arrival_black_placement(run, material, plan, folder, validate)
    selected_at_review = deepcopy(plan)
    material_at_review = material
    # Judge the actual proposed departures first, without asking for alternative
    # selections or attaching a catalog of attractive joins to the initial editor.
    profile = dict(motion_step_ms=125, search_radius_ms=3000, candidates_per_side=0, allow_widen=False)
    findings = assess(run, plan, material, folder / "initial-motion", **profile)
    if {(f["out_ms"], f["in_ms"]) for f in findings} != {(left["end_ms"], r["start_ms"]) for left, r in joins(plan)}:
        raise ValueError("Automatic motion check did not cover the actual joins")
    findings, arrival_black = _overlay_arrival_black(run, material, plan, findings)
    bad = {(f["out_ms"], f["in_ms"]) for f in findings if not clear_join(f)}
    discoverable = {(f["out_ms"], f["in_ms"]) for f in findings if not clear_join(f) and departure_failed(f)}
    changes, unresolved = [], []
    if discoverable:
        material = refine_motion(
            run,
            material,
            plan,
            folder / "discovery",
            radius_ms=3000,
            model="gpt-6.1-terra",
            reasoning_effort="medium",
            departures=discoverable,
            fallback=True,
            certify_options=True,
        )
        findings = with_discovered_options(findings, material["motion_boundary_refinement"]["findings"])
    if bad:
        plan, changes, unresolved = compile_departures(plan, material, findings)
    if unresolved:
        report = dict(
            status="escalate",
            reason="meaning_change_or_unknown",
            changes=[],
            findings=findings,
            unresolved=unresolved,
            arrival_black_placement=arrival_black_placement,
            arrival_black_check=arrival_black,
        )
        run.save(folder / "audit.json", report)
        return material, selected_at_review, report
    confirmation_mode = "not_needed"
    if changes:
        try:
            plan = validate(plan, material)
        except ValueError:
            report = dict(
                status="escalate",
                reason="adjustment_not_confirmed",
                changes=[],
                findings=findings,
                arrival_black_placement=arrival_black_placement,
                arrival_black_check=arrival_black,
            )
            run.save(folder / "audit.json", report)
            return material_at_review, selected_at_review, report
        certified = certified_findings(plan, material, findings, changes)
        if certified is not None:
            findings = certified
            confirmation_mode = "discovery_certification"
        else:
            strong = any(
                a["model"] in ("gpt-6.1-sol", "gpt-6.1-terra")
                for f in material["motion_boundary_refinement"]["findings"]
                for a in f.get("assessment_attempts", [])
            )
            confirmation = dict(profile, model="gpt-6.1-terra", reasoning_effort="medium") if strong else profile
            changed_pairs = {(c["new_out_ms"], c["in_ms"]) for c in changes}
            old_by_pair = {(f["out_ms"], f["in_ms"]): f for f in findings}
            old_windows = {
                (left["end_ms"], r["start_ms"]): (left["start_ms"], left["end_ms"], r["start_ms"], r["end_ms"])
                for left, r in joins(selected_at_review)
            }
            new_pairs = joins(plan)
            to_recheck = [
                (left, r)
                for left, r in new_pairs
                if (left["end_ms"], r["start_ms"]) in changed_pairs
                or old_windows.get((left["end_ms"], r["start_ms"]))
                != (left["start_ms"], left["end_ms"], r["start_ms"], r["end_ms"])
                or not clear_join(old_by_pair.get((left["end_ms"], r["start_ms"]), {}))
            ]
            if len(to_recheck) == len(new_pairs):
                findings = assess(run, plan, material, folder / "confirmed-motion", **confirmation)
            else:
                rechecked_by_pair = {}
                for idx, (left, r) in enumerate(to_recheck):
                    res = assess(
                        run,
                        dict(plan, sections=[left, r]),
                        material,
                        folder / "confirmed-motion" / f"join-{idx:02}",
                        **confirmation,
                    )[0]
                    rechecked_by_pair[(left["end_ms"], r["start_ms"])] = res
                old_by_pair.update(rechecked_by_pair)
                findings = [
                    dict(old_by_pair[(left["end_ms"], r["start_ms"])], join_id=f"join-{idx}")
                    for idx, (left, r) in enumerate(new_pairs)
                ]
            confirmation_mode = "separate_source_check"
        if {(f["out_ms"], f["in_ms"]) for f in findings} != {
            (left["end_ms"], r["start_ms"]) for left, r in joins(plan)
        }:
            raise ValueError("Adjusted motion check did not cover the actual joins")
        findings, post_arrival_black = _overlay_arrival_black(run, material, plan, findings)
        if post_arrival_black:
            arrival_black = post_arrival_black
        if not all(clear_join(f) for f in findings):
            report = dict(
                status="escalate",
                reason="adjustment_not_confirmed",
                changes=[],
                findings=findings,
                arrival_black_placement=arrival_black_placement,
                arrival_black_check=arrival_black,
            )
            run.save(folder / "audit.json", report)
            return material_at_review, selected_at_review, report
        for change in changes:
            section = next(
                s for s in plan["sections"] if s["end_ms"] == change["new_out_ms"] and s["treatment"] == "keep"
            )
            section["reason"] += " 局所動作確認による退出位置の調整：" + change["evidence"]["reason_ja"]
    plan = validate(compile_join_transitions(plan, findings), material)
    context = dict(findings=[])
    if context_check and joins(plan):
        from . import omission_review

        times = sorted(
            {
                max(packet["scope_ms"][0], min(packet["scope_ms"][1] - 1, t + offset))
                for left, right in joins(plan)
                for t in (left["end_ms"], right["start_ms"])
                for offset in (-1500, -500, 0, 500, 1500)
            }
        )
        frames = [run.frame(t, prefix="automatic-context-frames") for t in times]
        context = omission_review.check(run, plan, material, dict(edge_frames=frames), folder / "context")
    original_gaps = [r["start_ms"] - left["end_ms"] for left, r in joins(candidate)]
    final_pairs = [(left["end_ms"], r["start_ms"]) for left, r in joins(plan)]
    by_pair = {(f["out_ms"], f["in_ms"]): f for f in findings}
    shortened = {(c["new_out_ms"], c["in_ms"]) for c in changes if c["new_out_ms"] > c["out_ms"]}
    shortened.update(
        pair for pair, saving in zip(final_pairs, original_gaps, strict=True) if pair[1] - pair[0] < saving
    )
    benefit_review = [
        pair
        for pair in final_pairs
        if (pair in shortened and not worthwhile(by_pair[pair]))
        or by_pair[pair].get("cut_benefit", {}).get("decision") == "prefer_continuous"
    ]
    accepted = (
        not benefit_review
        and all(clear_join(f) for f in findings)
        and context_clear(context)
        and (not context_check or len(context["findings"]) == len(joins(plan)))
    )
    report = dict(
        status="accepted" if accepted else "escalate",
        reason="source_checks_clear"
        if accepted
        else ("final_cut_benefit" if benefit_review else "semantic_context_uncertain"),
        benefit_review=benefit_review,
        changes=changes,
        findings=findings,
        context=context,
        confirmation_mode=confirmation_mode,
        authority="Endpoint placement only; arrival, episode selection, speech and source ownership preserved.",
    )
    report["native_black_placement"] = black_placement
    report["voice_tail_placement"] = voice_tail_changes
    report["arrival_black_placement"] = arrival_black_placement
    report["arrival_black_check"] = arrival_black
    run.save(folder / "audit.json", report)
    return material, plan, report
