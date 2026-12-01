"""Canonical adapter for an evidence-owned bounded editorial conversation."""

from pathlib import Path
import json
import time

from subtitler.editorial_context_format import FORMAT_POLICY, compact_prompt_json
from subtitler.editorial_conversation import VERIFICATION_POLICY, conversation_schema, run_editorial_conversation
from subtitler.editorial_review_gate import needs_editorial_review
from subtitler.editorial_outgoing_context import incoming_quiet_context, outgoing_quiet_context
from subtitler.editorial_cut_benefit import JOIN_JUDGMENT_POLICY


def prepare_reviewed_seed(run, packet, reviewed_seed, folder, *, viewer_feedback=None):
    """Prebind adaptive endpoint evidence for a fresh reviewed-seed conversation.

    Call before creating job prompt/schema and the check closure. Dense images stay
    with the analyzer; the copied packet carries its bounded supported choices.
    """
    from copy import deepcopy
    from .boundary_refinement import refine_motion

    refined = refine_motion(run, packet, reviewed_seed["candidate"], folder, viewer_feedback=viewer_feedback)
    seed = deepcopy(reviewed_seed)
    seed["motion_boundary_refinement"] = refined["motion_boundary_refinement"]
    return refined, seed


def localized_review_profile(packet):
    """Keep corrective motion review on the bounded stronger perception profile."""
    if "motion_boundary_refinement" in packet:
        return dict(
            model="gpt-6.1-terra",
            reasoning_effort="medium",
            motion_step_ms=125,
            search_radius_ms=1500,
            candidates_per_side=2,
            allow_widen=False,
        )
    return {}


def plan_owner(
    run,
    packet,
    job,
    folder,
    check,
    *,
    effort="medium",
    continued=True,
    reviewed_seed=None,
    fact_verification=None,
    fact_evidence=None,
    viewer_feedback=None,
    omission_review=False,
    initial_candidate=None,
    max_turns=4,
    initial_findings=None,
    initial_context_report=None,
    initial_arrival_black_placement=None,
    finish_pending_review=False,
    content_repair=False,
    verified_menu=False,
):
    folder = Path(folder)
    enabled = (
        getattr(run, "CONFIG", {}).get("editor_fact_verification", False)
        if fact_verification is None
        else fact_verification
    )
    if getattr(run, "CONFIG", {}).get("planner_evidence_handoff") == "preanalysis":
        enabled = False
    delivery = fact_evidence or getattr(run, "CONFIG", {}).get("fact_verification_evidence", "frames")
    if delivery not in ("frames", "on_uncertain"):
        raise ValueError("Unknown factual verification evidence delivery")
    review_schema = dict(
        type="object",
        properties=dict(
            issues=dict(
                type="array",
                items=dict(
                    type="object",
                    properties=dict(
                        category=dict(
                            type="string",
                            enum=["dangling_meaning", "unfinished_event", "idle_time", "treatment", "transition"],
                        ),
                        description_ja=dict(type="string"),
                    ),
                    required=["category", "description_ja"],
                    additionalProperties=False,
                ),
            )
        ),
        required=["issues"],
        additionalProperties=False,
    )
    schema = conversation_schema(job["schema"], review_schema, verification=enabled, join_review=True)
    base = compact_prompt_json(job["prompt"])
    if not base.startswith(FORMAT_POLICY):
        base = FORMAT_POLICY + "\n" + base
    base += "\n" + JOIN_JUDGMENT_POLICY
    if enabled:
        base += "\n" + VERIFICATION_POLICY
        if delivery == "on_uncertain":
            base += (
                "\nConfident checks return compact source-timed verdicts without extra images. "
                "Unresolved checks also return original frames. Source IDs in check results locate "
                "verification evidence; final plans still use the supplied bound citation IDs."
            )
    if reviewed_seed is not None:
        base += (
            "\nA preceding bounded conversation produced this candidate and these unresolved review issues. "
            "Replan from this evidence, correcting the specific unresolved issues without restoring unrelated omissions. "
            "This candidate is provisional, not an authoritative selection.\n"
            + json.dumps(reviewed_seed, ensure_ascii=False, separators=(",", ":"))
        )
    # Long encounters remain one owned activity, with their complete evidence.
    # Give their larger structured responses time without slowing small-task failures.
    scope = packet.get("scope_ms", (0, 0))
    timeout = 600 if scope[1] - scope[0] >= 600000 else 180
    provider = run.inspection_provider(
        folder / "requests",
        request_budget=run.BUDGET,
        conversation=continued,
        max_conversation_turns=6 if enabled else max(4, max_turns),
        timeout_sec=timeout,
    )
    turns = []
    sent_images = set()
    visual_findings = []
    reviewed_plan = None
    prior_findings = {}
    for f in initial_findings or []:
        prior_findings.setdefault((f["out_ms"], f["in_ms"]), []).append(f)
    verification_results = []
    phase_prompts = {}

    def fact_context(result):
        # Keep hashes/paths in the audit artifact, not in the editor's token budget.
        return dict(result, frames=[dict(id=f["id"], source_ms=f["source_ms"]) for f in result["frames"]])

    def verify_facts(requests):
        from subtitler.editorial_fact_verification import sample_times, verify

        if packet["source_id"] != run.SID:
            raise ValueError("Factual verification packet belongs to another source")
        results, paths = [], []
        # Validate every range before extracting frames or spending on a partial batch.
        times = [sample_times(request, packet["scope_ms"]) for request in requests]
        for request, stamps in zip(requests, times):
            frames = [run.frame(t, prefix="requested-fact-frames") for t in stamps]
            target = folder / "factual-verification" / f"{len(verification_results) + 1:02}"
            result = verify(
                request,
                frames,
                source_id=packet["source_id"],
                folder=target,
                repo=None,
                budget=run.BUDGET,
                classifier=run.classify,
                model=run.DECISION_MODEL,
            )
            run.save(target / "evidence.json", result)
            verification_results.append(result)
            results.append(fact_context(result))
            if delivery == "frames" or result["status"] == "unresolved":
                paths.extend(f["path"] for f in frames)
        return results, paths

    def send(phase, prompt, contract, images):
        reasoning = effort if continued else ("medium" if phase == "review" else "low")
        # Independent calls receive the same source evidence as the continued history.
        if not continued and turns:
            if prompt.startswith("Continue the same "):
                prompt = phase_prompts[phase] + "\n" + prompt
            prompt = base + "\n" + prompt
            if enabled and VERIFICATION_POLICY not in prompt:
                prompt += "\n" + VERIFICATION_POLICY
            if verification_results:
                prompt += "\nVerified factual evidence:\n" + json.dumps(
                    [fact_context(result) for result in verification_results], ensure_ascii=False
                )
                images = [
                    f["path"]
                    for result in verification_results
                    if delivery == "frames" or result["status"] == "unresolved"
                    for f in result["frames"]
                ] + images
            images = list(dict.fromkeys(job["images"] + images))
        if not prompt.startswith("Continue the same "):
            phase_prompts[phase] = prompt
        if continued:
            images = [p for p in dict.fromkeys(images) if str(Path(p).resolve()) not in sent_images]
        target = folder / f"{len(turns) + 1:02}-{phase}"
        request = dict(
            operation=f"{job['operation']}-{phase}-{len(turns) + 1}",
            model=job["model"],
            reasoning_effort=reasoning,
            prompt=prompt,
            schema=contract,
            images=images,
        )
        if job.get("compact_image_labels"):
            request["compact_image_labels"] = True
        run.save(target / "job.json", request)
        saved = sorted(
            (
                p
                for p in (folder / "requests").glob("*")
                if (p / "request.json").exists()
                and json.loads((p / "request.json").read_text(encoding="utf-8")).get("operation")
                == request["operation"]
                and (p / "events.jsonl").exists()
                and any(
                    json.loads(line).get("type") == "turn.completed"
                    for line in (p / "events.jsonl").read_text(encoding="utf-8").splitlines()
                    if line.strip()
                )
            ),
            key=lambda p: p.stat().st_mtime,
        )
        if saved:
            value = provider.restore_completed(saved[-1], **dict(request, images=[Path(p) for p in images]))
            run.save(target / "recovered.json", dict(request_directory=str(saved[-1]), verified_complete=True))
        else:
            value = provider.inspect(**dict(request, images=[Path(p) for p in images]))
        run.save(target / "model-result.json", value)
        sent_images.update(str(Path(p).resolve()) for p in images)
        turns.append(phase)
        if phase == "review" and not value.get("verification_requests"):
            from subtitler.editorial_cut_benefit import adjudicate_join_findings

            issues = adjudicate_join_findings(visual_findings, value.get("join_judgments", []), plan=reviewed_plan)
            value = dict(value, issues=value["issues"] + issues)
        run.save(target / "result.json", value)
        return value

    def review_context(plan):
        nonlocal visual_findings, reviewed_plan
        reviewed_plan = plan
        a, b = packet["scope_ms"]
        points = sorted(
            set(s["start_ms"] for s in plan["sections"][1:] if s["treatment"] != "remove")
            | set(s["end_ms"] for s in plan["sections"][:-1] if s["treatment"] != "remove")
        )
        stamps = sorted(
            {
                t
                for point in points
                for t in range(max(round(a), round(point) - 6000), min(round(b), round(point) + 6000), 1000)
            }
        )
        from concurrent.futures import ThreadPoolExecutor

        existing = {f["source_ms"]: f for f in packet["frames"]}
        with ThreadPoolExecutor(max_workers=2) as pool:
            edges = list(
                pool.map(lambda t: existing[t] if t in existing else run.frame(t, prefix="edge-frames"), stamps)
            )
        findings = []
        if packet.get("boundary_refinement") is not None:
            from .join_assessment import assess
            from subtitler.editorial_boundary_compile import joins

            keys = {(left["end_ms"], right["start_ms"]) for left, right in joins(plan)}
            if (
                not turns
                and initial_findings is not None
                and keys == {(f["out_ms"], f["in_ms"]) for f in initial_findings}
            ):
                findings = initial_findings
            else:
                findings = assess(
                    run,
                    plan,
                    packet,
                    folder / "join-assessment",
                    viewer_feedback=viewer_feedback,
                    **localized_review_profile(packet),
                )
            try:
                from . import black_boundary_refinement as black_mod
            except ModuleNotFoundError:
                black_mod = None
            overlay = getattr(black_mod, "overlay_arrival_black", None)
            if overlay is not None:
                findings, _ = overlay(run, packet, plan, findings)
            from subtitler.editorial_cut_benefit import compile_join_transitions

            plan.update(check(compile_join_transitions(plan, findings)))
            run.save(folder / f"compiled-join-plan-{len(turns)}.json", plan)
        # Attach dense analyzer evidence frames (last retained outgoing frame + cited frames)
        # for flagged joins so review sees the same boundary evidence as the analyzer.
        from subtitler.editorial_boundary_compile import clear_join
        from subtitler.exo import time_to_frame

        rate = packet.get("export_rate", 60)
        extra_stamps = []
        for f in findings:
            if clear_join(f) and not f.get("arrival_black_lead"):
                continue
            last_retained_frame = max(0, time_to_frame(f["out_ms"] / 1000, rate) - 2)
            last_retained_ms = int(last_retained_frame * 1000 / rate)
            cited = [max(round(a), min(round(b) - 1, last_retained_ms))]
            for fid in f.get("evidence_frame_ids", []):
                if fid.startswith("game-frame-"):
                    try:
                        cited.append(int(round(float(fid.removeprefix("game-frame-")))))
                    except ValueError:
                        pass
            for opt in f.get("boundary_options", []):
                for fid in opt.get("evidence_frame_ids", []):
                    if fid.startswith("game-frame-"):
                        try:
                            cited.append(int(round(float(fid.removeprefix("game-frame-")))))
                        except ValueError:
                            pass
            for t in list(dict.fromkeys(cited))[:6]:
                if round(a) <= t < round(b) and t not in existing and t not in stamps:
                    extra_stamps.append(t)
        if extra_stamps:
            with ThreadPoolExecutor(max_workers=2) as pool:
                edges.extend(pool.map(lambda t: run.frame(t, prefix="join-motion-frames"), sorted(set(extra_stamps))))
        # Retain all distinct earlier source warnings at unchanged joins so an
        # intermediate stronger warning is never lost to a later clear pass.
        previous = []
        visual_findings = []
        for f in findings:
            key = (f["out_ms"], f["in_ms"])
            history = prior_findings.setdefault(key, [])
            old_list = [old for old in history if old != f]
            previous.extend(old_list)
            newly_flagged = (not clear_join(f)) and any(clear_join(old) for old in old_list)
            entry = dict(f, prior_same_join_findings=old_list)
            if newly_flagged:
                entry["newly_flagged"] = True
            visual_findings.append(entry)
            if f not in history:
                history.append(f)
        context = dict(
            candidate=plan,
            edge_frames=edges,
            outgoing_mic_quiet=outgoing_quiet_context(plan, packet),
            incoming_mic_quiet=incoming_quiet_context(plan, packet),
            localized_join_findings=visual_findings,
            prior_same_join_findings=previous,
        )
        if initial_arrival_black_placement:
            context["arrival_black_placement"] = initial_arrival_black_placement
        if omission_review:
            from .omission_review import check as check_omissions

            context["omission_context_review"] = (
                initial_context_report
                if not turns and initial_context_report is not None
                else check_omissions(run, plan, packet, context, folder / "omission-review")
            )
        if viewer_feedback:
            context["viewer_feedback"] = dict(
                provenance="Human evaluation of the referenced candidate, not machine source observations or prescribed replacement timings.",
                instruction="Assess whether the current candidate resolves these viewer concerns. Preserve unrelated accepted omissions.",
                notes=viewer_feedback,
            )
            run.save(folder / "viewer-feedback.json", context["viewer_feedback"])
        run.save(folder / f"review-context-{len(turns)}.json", context)
        return json.dumps(run.planner_payload(context), ensure_ascii=False, separators=(",", ":")), [
            f["path"] for f in edges
        ]

    def visual_repair(candidate, reply):
        from .verified_recovery import target_findings

        return bool(target_findings(candidate, visual_findings, reply))

    started = time.monotonic()
    try:
        result = run_editorial_conversation(
            send=send,
            check=check,
            review_context=review_context,
            prompt=base,
            images=job["images"],
            schema=schema,
            review_required=needs_editorial_review,
            verify=verify_facts if enabled else None,
            initial_candidate=initial_candidate,
            max_turns=max_turns,
            finish_pending_review=finish_pending_review,
            content_repair=content_repair,
            visual_repair=visual_repair if verified_menu else None,
        )
    except Exception as error:
        run.save(
            folder / "blocked.json",
            dict(
                error=str(error),
                category=getattr(error, "category", "planning_contract"),
                turns=turns,
                elapsed_sec=time.monotonic() - started,
            ),
        )
        raise
    result.update(elapsed_sec=time.monotonic() - started, effort=effort, continued=continued, fact_evidence=delivery)
    (folder / "blocked.json").unlink(missing_ok=True)
    run.save(folder / "outcome.json", result)
    run.save(folder / "validated.json", result["plan"])
    return result
