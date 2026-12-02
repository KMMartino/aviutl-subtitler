"""Resolve explicit deferred context from preserved source data, never flip flags."""

from concurrent.futures import ThreadPoolExecutor, as_completed
import json
from . import iterate as iteration
from . import run_full as run
from subtitler.artifact_io import write_json_artifact
from subtitler.planner_sound_meaning import aligned_sound_context
from subtitler.editorial_frame_schedule import frame_sample_range


# Shared-context recovery temporarily redirects local owner reads to staged files.
ROOT = None


def finish_resolution(folder, state, *, publish=True):
    """Review changed boundaries before committing the recovered selection."""
    from subtitler.editorial_boundary_compile import assert_current_joins
    from subtitler.editorial_context_recovery import changed_joins

    packet, plan = state["packet"], state["candidate"]
    route = packet["treatment_route"]
    target = folder / state["target"]
    joins_current = True
    try:
        assert_current_joins(packet, plan, required=True, discard_removed=True)
    except ValueError:
        joins_current = False
    if (
        not joins_current
        or state.get("requires_motion_review")
        or changed_joins(state["previous_candidate"], plan)
        or packet.get("automatic_boundary_verification", {}).get("status") == "pending"
    ):
        from .automatic_planning import plan as review_plan

        def make_job(material):
            if material == state["packet"]:
                return state["job"]
            old_frames = {f["id"] for f in state["packet"]["frames"]}
            old_evidence = {e["id"] for e in state["packet"]["evidence"]}
            added_frames = [f for f in material["frames"] if f["id"] not in old_frames]
            refinement = dict(
                boundaries=material["boundaries"],
                added_frames=added_frames,
                added_evidence=[e for e in material["evidence"] if e["id"] not in old_evidence],
            )
            if "motion_boundary_refinement" in material:
                refinement["motion_boundary_refinement"] = material["motion_boundary_refinement"]
            images = list(state["job"].get("images", []))
            seen = set(images)
            for f in added_frames:
                if f["path"] not in seen:
                    images.append(f["path"])
                    seen.add(f["path"])
            return dict(
                state["job"],
                images=images,
                schema=iteration.schema_for(material),
                prompt=state["job"]["prompt"]
                + "\nUpdated authoritative boundary choices and new evidence:\n"
                + json.dumps(run.planner_payload(refinement), ensure_ascii=False),
            )

        packet, outcome = review_plan(
            run,
            packet,
            target / "motion-controller",
            make_job,
            lambda value, material: iteration.checked(value, material, route, require_ready=False),
            initial_candidate=plan,
        )
        plan = outcome["plan"]
    state.update(
        packet=packet,
        candidate=plan,
        status=(
            "needs_context"
            if plan.get("missing_context") or plan["continuation_status"] != "sufficient_context"
            else "reviewed"
        ),
    )
    state_path = folder / "context-recovery.json"
    write_json_artifact(state_path, state)
    iteration.checked(plan, packet, route, require_ready=True)
    assert_current_joins(packet, plan, required=True)
    result = dict(unit=int(folder.name), status="complete", sections=len(plan["sections"]))
    if publish:
        write_json_artifact(folder / "packet.json", packet)
        write_json_artifact(folder / "validated.json", plan)
    state["status"] = "complete"
    write_json_artifact(state_path, state)
    return result if publish else (result, packet, plan)


def resolve(index, *, prepared=None, timing_scope=None):
    folder = (ROOT or run.ROOT) / "local" / f"{index:03}"
    if prepared is None:
        packet, value = run.load(folder / "packet.json"), run.load(folder / "validated.json")
    else:
        packet, value = prepared
    route = packet["treatment_route"]
    from subtitler.editorial_context_recovery import current_recovery, next_attempt, recovery_input, request_identity

    state_path = folder / "context-recovery.json"
    pending = run.load(state_path) if state_path.exists() else None
    attempt = next_attempt(pending)
    input_binding = request_identity(dict(packet=packet, candidate=value))
    from subtitler.editorial_review_context import assert_timing_repair_scope

    scope_prompt = (
        (
            "\nThis is a scoped timing repair. The owner and neighboring source evidence do not expand "
            "your edit authority. Preserve all presentation outside these editable ranges, including "
            "advisory splices there. Use the supplied evidence to resolve the in-scope question.\n"
            + json.dumps(timing_scope, ensure_ascii=False)
        )
        if timing_scope is not None
        else ""
    )
    if (
        prepared is not None
        and pending
        and pending["status"] == "complete"
        and pending.get("input_binding") == input_binding
    ):
        packet, plan = pending["packet"], pending["candidate"]
        if timing_scope is not None:
            try:
                assert_timing_repair_scope(timing_scope["original"], plan, timing_scope["ranges"])
            except ValueError as error:
                # Reuse the collected source evidence from a historical unscoped
                # response. Bind the correction and motion review to the new job.
                job = dict(
                    pending["job"],
                    prompt=pending["job"]["prompt"]
                    + scope_prompt
                    + "\nCorrect the scope violation in this prior answer: "
                    + json.dumps(dict(candidate=plan, failure=str(error)), ensure_ascii=False),
                )
                target = folder / "context-recovery" / ("scoped-" + request_identity(job))
                result = (
                    run.load(target / "result.json") if (target / "result.json").exists() else run.inspect(job, target)
                )
                plan = iteration.checked_or_repair(result, packet, route, job, target)
                assert_timing_repair_scope(timing_scope["original"], plan, timing_scope["ranges"])
                state = dict(
                    pending, job=job, candidate=plan, target=str(target.relative_to(folder)), status="needs_review"
                )
                return finish_resolution(folder, state, publish=False)
        iteration.checked(plan, packet, route, require_ready=True)
        return dict(unit=index, status="complete", sections=len(plan["sections"])), packet, plan
    pending = current_recovery(packet, value, pending)
    packet, value = recovery_input(packet, value, pending)
    if pending and pending["status"] in ("needs_review", "reviewed"):
        return finish_resolution(folder, pending, publish=prepared is None)
    a, b = packet["scope_ms"]
    requested = value.get("missing_context", [])
    from . import requested_refinement

    packet = requested_refinement.refine(run, packet, requested, folder / "requested-refinement")
    quality_reviews = [run.load(path) for path in sorted(folder.glob("pair-review-*/result.json"))]
    packet["prior_quality_findings"] = quality_reviews
    from subtitler.editorial_outgoing_context import outgoing_quiet_context

    packet["candidate_outgoing_quiet_windows"] = outgoing_quiet_context(value, packet)
    boundaries = {r["id"]: r["source_ms"] for r in packet["boundaries"]}
    raw = run.load(run.ROOT / "audio/result.json")
    tokens = [token for segment in raw["segments"] for token in segment["tokens"]]
    packet["sound_meaning_candidates"] = aligned_sound_context(packet["protected_audio"], tokens)
    from . import requested_speech

    packet["requested_hosted_speech"] = requested_speech.collect(run, packet, requested, folder / "requested-speech")
    from . import inspect_requested_audio

    packet["requested_native_vocal_evidence"] = inspect_requested_audio.inspect(
        run, packet, requested, folder / "requested-native-audio"
    )
    # Complete neighboring context was previously only present as text.
    stamps = set(frame_sample_range(max(0, a - 30000), a, 1000)) | set(
        frame_sample_range(b, min(run.DURATION, b + 30000), 1000)
    )
    for request in requested:
        lo, hi = boundaries[request["start_id"]], boundaries[request["end_id"]]
        if request["kind"] == "visual_detail":
            stamps.update(frame_sample_range(lo, min(hi, lo + 30000), 500))
    with ThreadPoolExecutor(max_workers=2) as pool:
        context_frames = list(pool.map(lambda t: run.frame(t, prefix="context-frames"), sorted(stamps)))
    packet["adjacent_selected_sections"] = []
    from subtitler.editorial_review_context import external_predecessor, scope_contract

    selected_owners = []
    for peer in (ROOT or run.ROOT).glob("local/*/validated.json"):
        peer_index = int(peer.parent.name)
        draft = globals().get("NEIGHBOR_SNAPSHOT", {}).get(peer_index)
        if peer_index == index:
            peer_plan, peer_packet = value, packet
        elif draft is not None:
            peer_plan, peer_packet = draft["plan"], draft["packet"]
        else:
            peer_plan, peer_packet = run.load(peer), run.load(peer.with_name("packet.json"))
        selected_owners.append((peer_index, peer_plan, peer_packet))
        if peer.parent != folder:
            other = peer_plan
            packet["adjacent_selected_sections"].extend(
                dict(
                    start_ms=r["start_ms"],
                    end_ms=r["end_ms"],
                    treatment=r["treatment"],
                    provisional=other["continuation_status"] != "sufficient_context",
                )
                for r in other["sections"]
                if r["start_ms"] < b + 30000 and r["end_ms"] > a - 30000
            )
    packet["review_scope"] = scope_contract(selected_owners, run.DURATION)
    packet["external_selected_predecessor"] = external_predecessor(selected_owners, index)
    packet["resolved_neighbor_frames"] = context_frames
    combined = run.load(run.ROOT / "visual/combined.json")
    neighbor_ids = {
        f["id"] for f in combined["frames"] if a - 30000 <= f["source_ms"] < a or b <= f["source_ms"] <= b + 30000
    }
    packet["resolved_neighbor_observations"] = [o for o in combined["observations"] if o["frame_id"] in neighbor_ids]
    run.save(folder / "context-resolution/packet.json", packet)
    # A bounded context request needs images at the requested moment, not a
    # retransmission of every image in a potentially half-hour owning passage.
    # The full source-owned text records and validated candidate remain present.
    requested_scopes = [(lo, hi) for lo, hi, kind in packet["requested_context_ranges"]]
    inspection_frames = packet["frames"] + context_frames
    if requested_scopes:
        inspection_frames = [
            f for f in inspection_frames if any(lo - 6000 <= f["source_ms"] <= hi + 6000 for lo, hi in requested_scopes)
        ]
    attached_frames = sorted({f["id"]: f for f in inspection_frames}.values(), key=lambda f: f["source_ms"])
    attached_legend = [dict(frame_id=f["id"], source_ms=f["source_ms"]) for f in attached_frames]
    coarse_completion = bool(pending and pending.get("status") == "needs_context")
    completion_policy = ""
    if coarse_completion:
        completion_policy = (
            "Additional requested source evidence has now been supplied. Distinguish missing evidence needed "
            "for any acceptable selection from unavailable precision needed only for your preferred micro-edit. "
            "If a word-level interior cut is uncertified, choose complete native voice owners instead of that cut. "
            "If the exact end of a non-word reaction is unknown, retain its containing inspection scope and use "
            "available legal boundaries outside it, rather than demanding an exact event timestamp. Classifier "
            "scopes are not occurrence timestamps. You may omit the whole dependent idea or narrate its "
            "consequential meaning when that is justified; do not replace a distinctive original reaction merely "
            "to remove uncertainty. Choose an acceptable coarser edit if supplied evidence supports one. "
            "Do not call a known rejected long uncut draft final simply to pass readiness. If no acceptable "
            "coarser treatment is supported, preserve the explicit blocker. All normal integrity constraints remain.\n"
        )
        if attempt >= 2:
            completion_policy += (
                "This is the final bounded context-resolution round. Do not request further missing_context; "
                "finalize continuation_status as 'sufficient_context' with missing_context=[] using the best "
                "acceptable edit supported by the supplied evidence.\n"
            )
    policy_text = iteration.planner_policy(packet) if hasattr(iteration, "planner_policy") else iteration.POLICY
    job = dict(
        operation=f"context-resolution-{index:03}",
        model="gpt-6.1-terra",
        reasoning_effort="low",
        images=[f["path"] for f in attached_frames],
        schema=iteration.schema_for(packet),
        prompt=run.planning_prompt()
        + "\n"
        + policy_text
        + "\n"
        + iteration.route_policy(route)
        + "\nYour explicit context requests, candidate, and added native evidence follow. attached_image_legend maps each attached image (in order) to its frame_id and source_ms. Sound-meaning candidates are CTC token overlap, not verified lexical ownership. Neighbor images have true source times and are context, not local citations or permission to edit a neighbor. Only adjacent_selected_sections establishes their selection; beyond review_scope selection is unknown, not omitted or retained. An excerpt edge is not an editorial cut. Supplementary incomplete recognition preserves positive words but leaves unknown audio, never proof of silence. Choose a completed acceptable treatment from supplied evidence: retain a complete dependent thought or narrate its essential meaning instead of requiring an unverifiable cut inside it. Do not claim exact word timing. Address the prior quality findings, including incomplete spoken referents and setup/payoff; do not return to a known rejected cut simply because its earlier draft was mechanically valid. Keep uncertainty explicit; if necessary information remains missing, return its specific bounded request. Preserve the parent treatment unless evidence warrants a reasoned deviation.\n"
        + completion_policy
        + json.dumps(
            run.planner_payload(
                dict(packet=packet, previous_candidate=value, requests=requested, attached_image_legend=attached_legend)
            ),
            ensure_ascii=False,
        ),
    )
    if scope_prompt:
        job["prompt"] += scope_prompt
    resolution_folder = folder / "context-recovery" / f"round-{attempt:03}" / ("request-" + request_identity(job))
    run.save(resolution_folder / "job.json", job)
    path = resolution_folder / "result.json"
    result = run.load(path) if path.exists() else run.inspect(job, resolution_folder)
    plan = iteration.checked_or_repair(result, packet, route, job, resolution_folder)
    # Save the latest structurally valid candidate even if readiness fails. Its
    # outstanding request must drive the next pass, not the old validated plan.
    state = dict(
        status="needs_context"
        if plan.get("missing_context") or plan["continuation_status"] != "sufficient_context"
        else "needs_review",
        attempt=attempt,
        packet=packet,
        candidate=plan,
        input_binding=input_binding,
        previous_candidate=pending["previous_candidate"] if pending and pending["status"] != "complete" else value,
        requires_motion_review=any(r["kind"] == "visual_detail" for r in requested)
        or bool(pending and pending.get("requires_motion_review")),
        target=str(resolution_folder.relative_to(folder)),
        job=job,
    )
    write_json_artifact(state_path, state)
    if state["status"] == "needs_context":
        if attempt < 2 and prepared is None:
            return resolve(index, prepared=prepared)
        iteration.checked(plan, packet, route, require_ready=True)
    return finish_resolution(folder, state, publish=prepared is None)


if __name__ == "__main__":
    import sys

    targets = []
    for p in (ROOT or run.ROOT).glob("local/*/validated.json"):
        if run.load(p)["continuation_status"] != "sufficient_context":
            targets.append(int(p.parent.name))
    if len(sys.argv) > 1:
        targets = [i for i in targets if i in {int(x) for x in sys.argv[1:]}]
    results = []
    with ThreadPoolExecutor(max_workers=2) as pool:
        futures = {pool.submit(resolve, i): i for i in targets}
        for future in as_completed(futures):
            try:
                results.append(future.result())
            except Exception as error:
                results.append(dict(unit=futures[future], status="blocked", reason=str(error)))
    run.save(run.ROOT / "context-resolution-state.json", dict(results=results))
    print(json.dumps(results))
