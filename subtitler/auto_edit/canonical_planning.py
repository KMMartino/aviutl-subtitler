"""Accepted planner orchestration with one evidence-bound motion recovery."""

from copy import deepcopy
from pathlib import Path
import time

from subtitler.editorial_conversation import EditorialConversationBlocked
from .conversation_local import plan_owner
from subtitler.editorial_project import EDITORIAL_STAGE_VERSIONS


def rebound_view(view, original, packet):
    """Keep the accepted compact projection while exposing newly inspected choices."""
    result = deepcopy(view)
    old_ids = {f["id"] for f in original["frames"]}
    result["frames"] += [f for f in packet["frames"] if f["id"] not in old_ids]
    for key in ("boundaries", "evidence", "motion_boundary_refinement", "voice_tail_trims"):
        if key in packet:
            result[key] = deepcopy(packet[key])
    return result


def plan(
    run,
    packet,
    folder,
    make_job,
    validate,
    *,
    initial_candidate=None,
    initial_target=None,
    omission_review=True,
    blocked_initial=False,
):
    """A normal four-turn conversation, then at most one targeted fresh binding.

    make_job and validate both receive the same authoritative packet. A transport,
    contract-only or non-motion failure never opens another editorial conversation.
    """
    folder = Path(folder)
    if (folder / "outcome.json").exists():
        outcome = run.load(folder / "outcome.json")
        if outcome.get("planning_contract_version") == EDITORIAL_STAGE_VERSIONS["action_planning"]:
            accepted = run.load(folder / "accepted-packet.json")
            validate(outcome["plan"], accepted)
            return accepted, outcome
    started = time.monotonic()
    attempts = []

    def attempt(material, target, seed=None, candidate=None, **options):
        job = make_job(material)
        run.save(target / "current-job.json", job)
        return plan_owner(
            run,
            material,
            job,
            target,
            lambda value: validate(value, material),
            effort="medium",
            continued=True,
            fact_verification=False,
            omission_review=omission_review,
            reviewed_seed=seed,
            initial_candidate=candidate,
            **options,
        )

    initial = Path(initial_target) if initial_target is not None else folder / "initial"
    try:
        if blocked_initial:
            if not (initial / "blocked.json").exists():
                raise ValueError("Motion recovery requires a preserved blocked conversation")
            raise EditorialConversationBlocked("Recover preserved motion review")
        result = attempt(packet, initial, candidate=initial_candidate)
        attempts.append(dict(folder=str(initial), status="accepted", turns=result["turns"]))
    except EditorialConversationBlocked:
        contexts = sorted(initial.glob("review-context-*.json"))
        reviews = sorted(initial.glob("*-review/result.json"))
        if not contexts or not reviews:
            raise
        context, review = run.load(contexts[-1]), run.load(reviews[-1])
        if not any(i["category"] in ("unfinished_event", "transition", "idle_time") for i in review["issues"]):
            raise
        findings = context["localized_join_findings"]
        departure_targets = {
            (r["out_ms"], r["in_ms"])
            for r in findings
            if r.get("departure_phase") == "interrupted_action"
            or (r.get("departure_phase") == "uncertain" and r.get("suggestion") == "reconsider_endpoints")
        }
        arrival_targets = [
            r
            for r in findings
            if r.get("arrival_black_lead")
            or (r.get("arrival_status") == "absent" and r.get("suggestion") == "reconsider_endpoints")
        ]
        if departure_targets:
            if len(departure_targets) > 4:
                raise
            candidate = validate(context["candidate"], packet)
            from .boundary_refinement import refine_motion

            refined = refine_motion(
                run,
                packet,
                candidate,
                folder / "motion-discovery",
                model="gpt-6.1-terra",
                reasoning_effort="medium",
                departures=departure_targets,
            )
            blocked = run.load(initial / "blocked.json")
            discovery = refined["motion_boundary_refinement"]
            if discovery["status"] == "supported_options":
                target = folder / "motion-repair"
                options = {}
            elif (
                discovery["status"] == "unresolved"
                and blocked_initial
                and blocked["turns"] == ["review", "repair", "review"]
                and any(issue["category"] == "unfinished_event" for issue in review["issues"])
            ):
                target = folder / "content-repair"
                options = dict(content_repair=True, max_turns=2)
            else:
                raise
            attempts.append(dict(folder=str(initial), status="blocked", turns=blocked["turns"]))
            seed = dict(
                candidate=candidate,
                issues=review["issues"],
                review_evidence=dict(localized_join_findings=refined["motion_boundary_refinement"]["findings"]),
            )
            if options:
                # A fresh conversation loses prior turns. Preserve the earlier
                # rejections too, so fixing the latest exit does not restore one.
                prior_reviews = [run.load(path) for path in reviews[:-1]]
                seed["earlier_reviews"] = [
                    dict(
                        issues=r["issues"],
                        rejected_joins=[j for j in r.get("join_judgments", []) if j["decision"] == "repair"],
                    )
                    for r in prior_reviews
                ]
                seed["review_evidence"].update(
                    latest_join_findings=findings,
                    rejected_joins=[j for j in review.get("join_judgments", []) if j["decision"] == "repair"],
                    instruction="The narrow ±6s motion-only search did not resolve the departure. Reconsider the "
                    "selected span: omit the newly introduced approach earlier or retain its legible outcome. "
                    "Avoid every previously rejected departure while its unresolved setup is still retained. "
                    "If preserving an acknowledgement reintroduces an unfinished approach, compare omitting "
                    "the complete spoken beat or keeping the episode continuous through its outcome. "
                    "Preserve useful speech and accepted arrivals where compatible with all review evidence.",
                )
                from subtitler.editorial_context_recovery import request_identity

                target = target / ("seed-" + request_identity(seed))
            run.save(folder / ("content-seed.json" if options else "motion-seed.json"), seed)
            # New IDs are bound before both the new request schema and validator.
            packet = refined
            result = attempt(packet, target, seed, **options)
            attempts.append(dict(folder=str(target), status="accepted", turns=result["turns"]))
        elif arrival_targets and len(arrival_targets) <= 4:
            candidate = validate(context["candidate"], packet)
            blocked = run.load(initial / "blocked.json")
            attempts.append(dict(folder=str(initial), status="blocked", turns=blocked["turns"]))
            seed = dict(
                candidate=candidate, issues=review["issues"], review_evidence=dict(localized_join_findings=findings)
            )
            if context.get("arrival_black_placement"):
                seed["arrival_black_placement"] = context["arrival_black_placement"]
            run.save(folder / "motion-seed.json", seed)
            result = attempt(packet, folder / "motion-repair", seed)
            attempts.append(dict(folder=str(folder / "motion-repair"), status="accepted", turns=result["turns"]))
        else:
            raise
    result = dict(
        result,
        planning_contract_version=EDITORIAL_STAGE_VERSIONS["action_planning"],
        attempts=attempts,
        conversations=len(attempts),
        turns=[turn for attempt in attempts for turn in attempt["turns"]],
        elapsed_sec=time.monotonic() - started,
    )
    run.save(folder / "accepted-packet.json", packet)
    run.save(folder / "outcome.json", result)
    return packet, result


def saved_visual_review(run, initial, packet, candidate, validate, *, expected_review=None):
    """Only restore review material from the current controller and reviewed geometry."""
    from .verified_recovery import target_findings

    contexts = sorted(initial.glob("review-context-*.json"), key=lambda p: int(p.stem.split("-")[-1]))
    initial_bound = False
    for path in contexts:
        turn = int(path.stem.split("-")[-1])
        reply_path = initial / f"{turn + 1:02}-review" / "result.json"
        if not reply_path.exists():
            continue
        context, reply = run.load(path), run.load(reply_path)
        if expected_review is not None and reply != expected_review:
            continue
        from subtitler.editorial_cut_benefit import compile_join_transitions
        from subtitler.editorial_boundary_compile import joins

        findings = context["localized_join_findings"]
        base = validate(context["candidate"], packet)
        reviewed_input = candidate
        if expected_review is None and turn:
            repair_path = initial / f"{turn:02}-repair" / "result.json"
            if not initial_bound or not repair_path.exists():
                continue
            reviewed_input = run.load(repair_path).get("plan")
            if not reviewed_input:
                continue
            reviewed_input = validate(reviewed_input, packet)
        if base != validate(compile_join_transitions(reviewed_input, findings), packet):
            continue
        if turn == 0:
            initial_bound = True
        if not target_findings(base, findings, reply):
            continue
        rejected = []
        # Past decisions supply negative evidence only; never read a historical plan as a selection.
        history = list(initial.glob("*-review/result.json"))
        history.extend((initial.parent / "motion-recovery" / "content-repair").rglob("*-review/result.json"))
        for other in sorted(history):
            for j in run.load(other).get("join_judgments", []):
                if j["decision"] == "repair" and any(
                    left["start_ms"] < j["out_ms"] < j["in_ms"] < right["end_ms"] for left, right in joins(base)
                ):
                    rejected.append((j["out_ms"], j["in_ms"]))
        phases = [
            p.name.split("-", 1)[1]
            for p in sorted(initial.glob("[0-9][0-9]-*"))
            if int(p.name[:2]) <= turn + 1 and (p / "result.json").exists()
        ]
        return base, reply, findings, sorted(set(rejected)), phases
    return None
