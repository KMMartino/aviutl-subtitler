"""Inspect delivery of classified expressions inside proposed omissions."""

import json
import hashlib
from concurrent.futures import ThreadPoolExecutor
from . import resolve_context as context
from . import inspect_requested_audio
from subtitler.editorial_outgoing_context import outgoing_quiet_context

run = context.run
iteration = context.iteration


def prepare(index, *, publish=True):
    """Collect shared boundary features before independent reviews are scheduled."""
    folder = run.ROOT / "local" / f"{index:03}"
    packet = run.load(folder / "packet.json")
    candidate = run.load(folder / "validated.json")
    from .boundary_vocals import enrich

    packet = enrich(run, packet, candidate, index, publish=publish)
    return packet, candidate


def verify_selection(packet, candidate, target, job=None, *, owner_index=None, publish=True):
    """Recheck performance-changed joins before publishing or reusing a selection."""
    from subtitler.editorial_boundary_compile import assert_current_joins

    try:
        assert_current_joins(packet, candidate, required=True, discard_removed=True)
        return packet, candidate
    except ValueError:
        pass
    from .automatic_planning import plan as review_plan

    route = packet["treatment_route"]

    def make_job(material):
        base = job or dict(
            operation="performance-boundary-recovery", model="gpt-6.1-sol", reasoning_effort="medium", images=[]
        )
        existing_images = list(base.get("images", []))
        seen = set(existing_images)
        for frame in material.get("frames", []):
            if frame["path"] not in seen:
                existing_images.append(frame["path"])
                seen.add(frame["path"])
        policy_text = iteration.planner_policy(material) if hasattr(iteration, "planner_policy") else iteration.POLICY
        return dict(
            base,
            images=existing_images,
            schema=iteration.schema_for(material),
            prompt=run.planning_prompt()
            + "\n"
            + policy_text
            + "\n"
            + iteration.route_policy(route)
            + "\nVerify this saved performance-aware selection using authoritative source evidence:\n"
            + json.dumps(run.planner_payload(dict(packet=material, candidate=candidate)), ensure_ascii=False),
        )

    packet, outcome = review_plan(
        run,
        packet,
        target / "boundary-controller",
        make_job,
        lambda value, material: iteration.checked(value, material, route, require_ready=False),
        initial_candidate=candidate,
    )
    candidate = outcome["plan"]
    if candidate.get("missing_context") or candidate.get("continuation_status") == "needs_more_context":
        if owner_index is None:
            raise ValueError("Performance context request requires its owning unit")
        packet, candidate = resolve_requested_plan(owner_index, packet, candidate, publish=publish)
    iteration.checked(candidate, packet, route, require_ready=True)
    assert_current_joins(packet, candidate, required=True)
    return packet, candidate


def resolve_requested_plan(index, packet, plan, *, publish=True):
    """Persist a real evidence request before routing it through normal recovery."""
    if plan.get("missing_context") or plan["continuation_status"] != "sufficient_context":
        folder = run.ROOT / "local" / f"{index:03}"
        if publish:
            run.save(folder / "packet.json", packet)
            run.save(folder / "validated.json", plan)
            context.resolve(index)
            packet, plan = run.load(folder / "packet.json"), run.load(folder / "validated.json")
        else:
            _, packet, plan = context.resolve(index, prepared=(packet, plan))
    iteration.checked(plan, packet, packet["treatment_route"], require_ready=True)
    return packet, plan


def main(index=6, *, delivery_detail=False, prepared=None, return_selection=False):
    folder = run.ROOT / "local" / f"{index:03}"
    packet, candidate = prepare(index, publish=not return_selection) if prepared is None else prepared

    def finish(packet, plan, result):
        if return_selection:
            return packet, plan
        run.save(folder / "packet.json", packet)
        run.save(folder / "validated.json", plan)
        return result

    import json
    from subtitler.editorial_prefetch import selection_signature, vocal_scopes
    from subtitler.editorial_planner_guidance import BRIEF_MARKER

    signature = selection_signature(candidate, packet["vocal_observations"])
    from subtitler.editorial_delivery_handoff import covers

    if delivery_detail and covers(packet, candidate):
        packet, candidate = verify_selection(
            packet,
            candidate,
            folder / "continuity-delivery-verification",
            owner_index=index,
            publish=not return_selection,
        )
        return finish(
            packet,
            candidate,
            dict(owner=index, status="complete", role="delivery considered in continuity repair", editor_calls=0),
        )
    key = "performance_expression_native_evidence" if delivery_detail else "omitted_expression_native_evidence"
    recovered_evidence = packet.get(key, [])
    unresolved_evidence = any(e.get("status") == "unresolved" for e in recovered_evidence)
    prefetched = packet.get("editorial_prefetch", {})
    if prefetched and not unresolved_evidence:
        covered = prefetched["vocal_scopes"]
        needed_scopes = vocal_scopes(packet)
        missing = [s for s in needed_scopes if not any(a <= s[0] and b >= s[1] for a, b in covered)]
        if not missing and (not needed_scopes or recovered_evidence):
            packet, candidate = verify_selection(
                packet,
                candidate,
                folder / "prefetched-delivery-verification",
                owner_index=index,
                publish=not return_selection,
            )
            return finish(
                packet,
                candidate,
                dict(owner=index, status="complete", role="delivery facts supplied before selection", editor_calls=0),
            )
    target = (
        folder / ("performance-aware-selection" if delivery_detail else "delivery-aware-selection") / signature[:16]
    )
    check_key = key + "_checked_candidate"
    failed_inspection = any(e.get("status") == "unresolved" and e.get("attempts", 1) < 2 for e in recovered_evidence)
    evidence_digest = hashlib.sha256(
        json.dumps(dict(evidence=recovered_evidence, brief=BRIEF_MARKER), sort_keys=True, ensure_ascii=False).encode()
    ).hexdigest()[:16]
    checked_marker = f"{signature}:{evidence_digest}"
    if (
        packet.get(check_key) == checked_marker
        and not failed_inspection
        and not packet.get("continuity_delivery_review")
    ):
        iteration.checked(candidate, packet, packet["treatment_route"], require_ready=True)
        packet, candidate = verify_selection(packet, candidate, target, owner_index=index, publish=not return_selection)
        return finish(packet, candidate, dict(owner=index, status="complete", resumed=True))
    ranges = []
    for e in packet["vocal_observations"]:
        lo, hi = e["source_interval_ms"]
        if e["kind"] in {"breath", "sniff"}:
            continue
        if any(s["treatment"] != "keep" and s["start_ms"] < hi and s["end_ms"] > lo for s in candidate["sections"]):
            ranges.append((max(lo, packet["scope_ms"][0]), min(hi, packet["scope_ms"][1])))
    merged = []
    for lo, hi in sorted(set(ranges)):
        if merged and lo <= merged[-1][1]:
            merged[-1] = (merged[-1][0], max(hi, merged[-1][1]))
        else:
            merged.append((lo, hi))
    if not merged:
        packet, candidate = verify_selection(packet, candidate, target, owner_index=index, publish=not return_selection)
        return finish(
            packet,
            candidate,
            dict(
                owner=index,
                status="not_applicable",
                reason="no classified expressive observations in proposed omissions",
            ),
        )
    points = packet["boundaries"]
    requests = []
    for lo, hi in merged:
        left = max((b for b in points if b["source_ms"] <= lo), key=lambda b: b["source_ms"])
        right = min((b for b in points if b["source_ms"] >= hi), key=lambda b: b["source_ms"])
        requests.append(dict(start_id=left["id"], end_id=right["id"], kind="speech_meaning"))
    native = inspect_requested_audio.inspect(
        run, packet, requests, target / "native-audio", delivery_detail=delivery_detail
    )
    packet[key] = native
    stamps = sorted(
        {t for lo, hi in merged for t in range(max(0, round(lo) - 6000), min(run.DURATION, round(hi) + 6000), 1000)}
    )
    with ThreadPoolExecutor(max_workers=2) as pool:
        frames = list(pool.map(lambda t: run.frame(t, prefix="expression-context-frames"), stamps))
    policy = (
        "Review the complete candidate using newly inspected delivery of expressions inside proposed omissions. "
        "When continuity_delivery_review is present, its decision and findings explain the coordinated "
        "repair that already weighed the recorded delivery; identify genuinely new evidence before "
        "reconsidering that decision, and ensure any revision addresses those findings across the "
        "selected neighboring sequence. Expression class presence does not mandate keeping: weigh actual "
        "delivery, setup, and whether a short distinctive reaction earns runtime even if a repeated attempt "
        "is omitted. Native descriptions and uncertain times do not certify interior word cuts; retain "
        "complete native voice owners. Assess long outgoing quiet tails for specific visual payoff. "
        "Return an evidence-based revised plan, or keep the justified selection with its reasons."
    )
    if delivery_detail:
        policy += (
            " Original personality, banter, and performed reactions can earn runtime without adding a new "
            "game fact or explanatory outcome; do not require proof of humorous intent. Ordinary breathing, "
            "incidental sniffing, or routine waiting do not earn runtime unless they carry observable "
            "anticipation or reaction rhythm."
        )
    policy_text = iteration.planner_policy(packet) if hasattr(iteration, "planner_policy") else iteration.POLICY
    job = dict(
        operation=f"delivery-aware-selection-{index:03}",
        model="gpt-6.1-terra",
        reasoning_effort="medium",
        images=[f["path"] for f in frames],
        schema=iteration.schema_for(packet),
        prompt=run.planning_prompt()
        + "\n"
        + policy_text
        + "\n"
        + iteration.route_policy(packet["treatment_route"])
        + "\n"
        + policy
        + "\n"
        + json.dumps(
            run.planner_payload(
                dict(
                    packet=packet,
                    candidate=candidate,
                    outgoing_mic_quiet=outgoing_quiet_context(candidate, packet),
                    expression_context_frames=frames,
                )
            ),
            ensure_ascii=False,
        ),
    )
    # Same selection with recovered audio is a different model input. Old decisions
    # must not suppress the new evidence merely because their section hash matches.
    evidence_signature = hashlib.sha256(json.dumps(native, sort_keys=True, ensure_ascii=False).encode()).hexdigest()[
        :16
    ]
    from subtitler.editorial_context_recovery import request_identity

    decision_target = target / ("evidence-" + evidence_signature) / ("request-" + request_identity(job))
    value = (
        run.load(decision_target / "result.json")
        if (decision_target / "result.json").exists()
        else run.inspect(job, decision_target)
    )
    plan = iteration.checked_or_repair(value, packet, packet["treatment_route"], job, decision_target)
    packet, plan = resolve_requested_plan(index, packet, plan, publish=not return_selection)
    packet, plan = verify_selection(packet, plan, decision_target, job, owner_index=index, publish=not return_selection)
    final_digest = hashlib.sha256(
        json.dumps(dict(evidence=packet.get(key, []), brief=BRIEF_MARKER), sort_keys=True, ensure_ascii=False).encode()
    ).hexdigest()[:16]
    packet[check_key] = f"{selection_signature(plan, packet['vocal_observations'])}:{final_digest}"
    result = finish(packet, plan, dict(status="complete", sections=len(plan["sections"]), inspected_scopes=len(merged)))
    if return_selection:
        return result
    print(json.dumps(result))
    return result


if __name__ == "__main__":
    import sys

    main(int(sys.argv[1]) if len(sys.argv) > 1 else 6, delivery_detail="--delivery-detail" in sys.argv)
