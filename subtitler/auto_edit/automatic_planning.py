"""One editorial proposal, automatic boundary pass, exceptional editorial review."""

from pathlib import Path
import json

from subtitler.artifact_io import write_json_artifact
import time

PLACEMENT_POLICY = (
    "Choose retained content before exact cut placement. The automatic boundary pass checks proposed "
    "joins against local source motion and may make a small speech-safe timing adjustment. Propose "
    "the intended omission with supplied legal boundary IDs even when its precise action phase needs "
    "that check; retaining a dispensable passage solely for uncertain placement defeats this separation. "
    "sufficient_context means enough evidence for the content selection; it does not certify motion. "
    "Use missing_context for evidence that could change what content to select, including factual or "
    "speech uncertainty. Consequential or unresolved boundary changes return for editorial judgment."
)


def _downstream_contract_versions():
    from subtitler.editorial_planner_guidance import BRIEF_MARKER

    try:
        from .join_assessment import ASSESSMENT_VERSION
    except Exception:
        ASSESSMENT_VERSION = 23
    from subtitler.editorial_project import EDITORIAL_STAGE_VERSIONS

    return dict(
        assessment_version=ASSESSMENT_VERSION,
        brief_marker=BRIEF_MARKER,
        planning_contract_version=EDITORIAL_STAGE_VERSIONS["action_planning"],
    )


def propose(run, packet, folder, make_job, validate):
    """Create the same initial draft without prematurely certifying its joins."""
    from subtitler.editorial_context_recovery import request_identity

    folder = Path(folder)
    job = make_job(packet)
    from subtitler.editorial_conversation import EPISODE_CHOICE_POLICY
    from subtitler.editorial_planner_guidance import BRIEF_MARKER

    if BRIEF_MARKER not in job["prompt"]:
        job = dict(job, prompt=job["prompt"] + "\n" + EPISODE_CHOICE_POLICY + "\n" + PLACEMENT_POLICY)
    target = folder / "proposal"
    req_id = request_identity(job)
    id_path = target / "request-id.json"
    if (target / "result.json").exists() and id_path.exists() and run.load(id_path).get("request_id") == req_id:
        value = run.load(target / "result.json")
    else:
        value = run.inspect(job, target)
        if hasattr(run, "save"):
            run.save(id_path, dict(request_id=req_id))
    turns = ["plan"]
    candidate = None
    for repair_attempt in range(3):
        try:
            candidate = validate(value, packet)
            break
        except ValueError as error:
            if repair_attempt == 2:
                raise
            target = folder / ("contract-repair" if repair_attempt == 0 else f"contract-repair-{repair_attempt}")
            repair = dict(
                job,
                operation=job["operation"]
                + ("-contract-repair" if repair_attempt == 0 else f"-contract-repair-{repair_attempt}"),
                prompt=job["prompt"]
                + "\nCorrect only this contract failure:\n"
                + json.dumps(dict(candidate=value, failure=str(error)), ensure_ascii=False),
            )
            repair_id = request_identity(repair)
            repair_id_path = target / "request-id.json"
            if (
                (target / "result.json").exists()
                and repair_id_path.exists()
                and run.load(repair_id_path).get("request_id") == repair_id
            ):
                value = run.load(target / "result.json")
            else:
                value = run.inspect(repair, target)
                if hasattr(run, "save"):
                    run.save(repair_id_path, dict(request_id=repair_id))
            turns.append("contract-repair")
    return candidate, turns


def plan(run, packet, folder, make_job, validate, *, initial_candidate=None, context_check=True):
    from .automatic_boundary_pass import apply
    from .conversation_local import plan_owner
    from subtitler.editorial_context_recovery import request_identity

    folder = Path(folder)
    job = make_job(packet)
    versions = _downstream_contract_versions()
    if initial_candidate is not None:
        # A seeded controller belongs to this decision and its evidence, not to
        # the owner's reusable caller directory. In particular, an old pending
        # outcome must not replace a later coordinated repair and its packet.
        binding = dict(
            packet=packet, candidate=initial_candidate, job=job, context_check=context_check, versions=versions
        )
        folder = folder / ("input-" + request_identity(binding))
        run.save(folder / "input.json", binding)
    outcome_key = request_identity(dict(packet=packet, job=job, context_check=context_check, versions=versions))
    binding_path = folder / "outcome-binding.json"
    try:
        binding = run.load(binding_path)
        if isinstance(binding, dict) and binding.get("key") == outcome_key:
            material = run.load(folder / "accepted-packet.json")
            outcome = run.load(folder / "outcome.json")
            if binding.get("material") == request_identity(material) and binding.get("outcome") == request_identity(
                outcome
            ):
                validate(outcome["plan"], material)
                return material, outcome
    except (FileNotFoundError, UnicodeDecodeError, json.JSONDecodeError):
        pass
    started = time.monotonic()
    turns = []
    if initial_candidate is None:
        initial_candidate, turns = propose(run, packet, folder, make_job, validate)
    material, candidate, report = apply(
        run, packet, validate(initial_candidate, packet), folder / "automatic", validate, context_check=context_check
    )
    if report["status"] != "escalate":
        outcome = dict(
            plan=candidate,
            turns=turns,
            conversations=int(bool(turns)),
            review_gate="automatic_boundary_checks" if report["status"] == "accepted" else "pending_source_context",
            review_issues=[],
            contract_failures=[],
            episode_choices=[],
            automatic_report=report,
        )
    else:
        # Ambiguous or consequential changes are editorial decisions. Reuse the
        # existing review/repair machinery, with one bounded corrective cycle.
        job = make_job(material)
        from subtitler.editorial_boundary_compile import clear_join

        findings = report.get("findings", [])
        non_clear = [f for f in findings if not clear_join(f)]
        semantic_only = (
            report.get("reason") == "semantic_context_uncertain"
            and not non_clear
            and not report.get("arrival_black_check")
        )
        arrival_black_only = (
            report.get("reason") in ("meaning_change_or_unknown", "adjustment_not_confirmed")
            and bool(non_clear)
            and all(
                f.get("arrival_black_lead")
                and f.get("departure_phase") in ("resolved_beat", "before_action", "routine_transit")
                for f in non_clear
            )
        )
        if (semantic_only or arrival_black_only) and job.get("model") in (None, "gpt-6.1-sol"):
            job = dict(job, model="gpt-6.1-terra")
        from subtitler.editorial_conversation import VerifiedMenuRequired

        initial = folder / "editorial-escalation"
        motion = report.get("reason") in ("meaning_change_or_unknown", "adjustment_not_confirmed") and bool(non_clear)
        saved = None
        if motion and initial.exists():
            from .canonical_planning import saved_visual_review

            saved = saved_visual_review(run, initial, material, candidate, validate)
        try:
            if saved:
                raise VerifiedMenuRequired("Resume matching source-observed rejection")
            outcome = plan_owner(
                run,
                material,
                job,
                folder / "editorial-escalation",
                lambda value: validate(value, material),
                effort="medium",
                fact_verification=False,
                initial_candidate=candidate,
                omission_review=True,
                max_turns=3,
                initial_findings=report.get("findings"),
                initial_context_report=report.get("context"),
                initial_arrival_black_placement=report.get("arrival_black_placement"),
                finish_pending_review=True,
                verified_menu=motion,
            )
        except VerifiedMenuRequired as rejection:
            from .canonical_planning import saved_visual_review
            from .verified_recovery import recover

            if saved is None:
                saved = saved_visual_review(
                    run, initial, material, rejection.candidate or candidate, validate, expected_review=rejection.review
                )
            if saved is None:
                raise
            base, review, visual, prior, phases = saved
            outcome = recover(
                run, material, base, folder / "motion-recovery", review, visual, validate, make_job, prior
            )
            outcome.update(turns=phases + outcome["turns"], conversations=1 + outcome["conversations"])
        outcome.update(
            turns=turns + outcome["turns"],
            conversations=int(bool(turns)) + outcome.get("conversations", 1),
            automatic_report=report,
        )
    outcome["elapsed_sec"] = time.monotonic() - started
    from subtitler.editorial_boundary_compile import stamp_joins

    material = dict(material)
    stamp_joins(
        material,
        outcome["plan"],
        ready=outcome["plan"]["continuation_status"] == "sufficient_context"
        and not outcome["plan"].get("missing_context"),
    )
    write_json_artifact(folder / "accepted-packet.json", material)
    write_json_artifact(folder / "outcome.json", outcome)
    write_json_artifact(
        binding_path,
        dict(
            key=outcome_key, versions=versions, material=request_identity(material), outcome=request_identity(outcome)
        ),
    )
    return material, outcome
