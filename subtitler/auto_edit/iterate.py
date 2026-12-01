"""Routed full-source comparison using preserved collection and independent outputs."""

import json
from pathlib import Path

from . import run_full as run
from subtitler.editorial_segment_router import validate_treatment_handoff, route_policy  # noqa: E402

from subtitler.editorial_project import EDITORIAL_STAGE_VERSIONS  # noqa: E402
from subtitler.editorial_planner_guidance import EDITORIAL_POLICY  # noqa: E402

POLICY = EDITORIAL_POLICY


def planner_policy(view):
    from subtitler.editorial_instruction_selection import selected_policy

    return selected_policy(view)


def checked(value, packet, route, *, require_ready=True):
    from subtitler.editorial_retry_omissions import assemble

    plan = run.validate_local_plan(assemble(value, packet), packet)
    run.validate_unit_ledger(plan["unit_ledger"], plan["sections"], packet["evidence"])
    run.validate_entry_pacing(plan["entry_context_audits"], plan, packet)
    from subtitler.editorial_voice_cut_margin import assert_voice_cut_margin

    assert_voice_cut_margin(plan, packet)
    run.validate_native_readiness(plan, packet)
    validate_treatment_handoff(plan, route)
    if require_ready and plan["continuation_status"] != "sufficient_context":
        raise ValueError("Planner still requires evidence before export")
    return run.derive_native_entry_ids(plan, packet)


def checked_or_repair(value, packet, route, job, folder):
    for attempt in range(3):
        try:
            return checked(value, packet, route, require_ready=False)
        except ValueError as error:
            if attempt == 2:
                raise
            target = folder / f"contract-{attempt}"
            if (target / "result.json").exists():
                value = run.load(target / "result.json")
            else:
                value = run.inspect(
                    dict(
                        job,
                        operation=job["operation"] + f"-contract-{attempt}",
                        prompt=job["prompt"]
                        + "\nCorrect this specific contract failure in the candidate. Preserve the evidenced story/treatment; never assert source words survive under narration.\n"
                        + json.dumps(dict(candidate=value, failure=str(error)), ensure_ascii=False),
                    ),
                    target,
                )


def schema_for(packet):
    schema = run.bind_local_schema(run.PLAN_SCHEMA, packet)
    schema["properties"]["unit_ledger"]["items"]["properties"]["selection"]["enum"].append("narrated_meaning")
    schema["properties"]["routing_deviation_ja"] = dict(type="string")
    schema["required"].append("routing_deviation_ja")
    return schema


def process(index, unit, shared, combined, speech, *, retry=None):
    folder = run.ROOT / "local" / f"{index:03}"
    if (
        (folder / "validated.json").exists()
        and (folder / "packet.json").exists()
        and (folder / "outcome.json").exists()
    ):
        stored = run.load(folder / "packet.json")
        plan = run.load(folder / "validated.json")
        outcome = run.load(folder / "outcome.json")
        sections = plan.get("sections", [])
        if (
            outcome.get("retry_input") == retry
            and sections
            and sections[0].get("start_ms") == unit["start_ms"]
            and sections[-1].get("end_ms") == unit["end_ms"]
            and outcome.get("planning_contract_version") == EDITORIAL_STAGE_VERSIONS["action_planning"]
            and outcome.get("plan") == plan
            and stored.get("scope_ms") == [unit["start_ms"], unit["end_ms"]]
        ):
            return checked(plan, stored, stored["treatment_route"], require_ready=False)
    packet, view = prepare_owner(index, unit, shared, combined, speech, retry=retry)
    if packet.get("retry_whole"):
        item = omitted_snapshot(index, packet, dict(forgone_ja=packet["retry_omissions"][0]["reason"]))
        plan = finish_omitted(index, packet, item["draft"], folder)
    else:
        plan = plan_prepared(index, packet, view, folder)
    if retry:
        outcome = run.load(folder / "outcome.json")
        run.save(folder / "outcome.json", dict(outcome, retry_input=retry))
    return plan


def base_owner_packet(index, unit, shared, combined, speech):
    return run.make_packet(
        unit["start_ms"], unit["end_ms"], combined["frames"], combined["observations"], speech, shared
    )


def omitted_snapshot(index, packet, decision):
    from copy import deepcopy

    a, b = packet["scope_ms"]
    refs = [r["id"] for r in packet["evidence"] if a <= r["start_ms"] < r["end_ms"] <= b]
    if not refs:
        raise ValueError("No owned evidence for whole-owner omission")
    ends = {r["source_ms"]: r["id"] for r in packet["boundaries"]}
    reason = decision["forgone_ja"]
    if not packet.get("retry_whole"):
        packet["macro_culling"] = decision
        packet["macro_thin"] = True
    packet["episode_roles"] = []
    route = dict(
        route="ordinary",
        treatment="omit",
        reason_ja=reason,
        knowledge_to_carry_ja="引き継ぐ情報なし。",
        original_moments_ja="原音を残さない。",
        entry_exit_contract_ja="区間全体を省略。",
        evidence_ids=refs[:1],
        archetypes=[],
        subepisodes=[],
    )
    packet["treatment_route"] = route
    section = dict(
        start_id=ends[a],
        end_id=ends[b],
        treatment="remove",
        reason=reason,
        evidence_ids=refs[:1],
        facts=[],
        relation="continuous",
        transition="hard",
        duration_frames=0,
        narration_purpose="",
    )
    draft = dict(
        source_id=packet["source_id"],
        storyline=reason,
        continuation_status="sufficient_context",
        missing_context=[],
        entry_context_audits=[],
        routing_deviation_ja="",
        sections=[section],
        unit_ledger=[
            dict(
                id="retry-omission" if packet.get("retry_whole") else "macro-omission",
                meaning_ja=reason,
                setup_ids=refs[:1],
                outcome_ids=refs[-1:],
                selection="omit_setup_and_outcome",
            )
        ],
    )
    return dict(packet=packet, view=deepcopy(packet), draft=checked(draft, packet, route), initial_turns=[])


def finish_omitted(index, packet, draft, folder):
    from subtitler.editorial_boundary_compile import stamp_joins

    plan = checked(draft, packet, packet["treatment_route"])
    if any(s["treatment"] != "remove" for s in plan["sections"]):
        raise ValueError("Whole-owner omission contains retained footage")
    stamp_joins(packet, plan, ready=True)
    run.save(folder / "packet.json", packet)
    run.save(folder / "validated.json", plan)
    run.save(
        folder / "outcome.json",
        dict(
            planning_contract_version=EDITORIAL_STAGE_VERSIONS["action_planning"],
            plan=plan,
            route=packet["treatment_route"],
            turns=[],
            conversations=0,
            review_gate="validated_retry_omission" if packet.get("retry_whole") else "validated_macro_omission",
            model_review_required=False,
            treatments=["remove"],
        ),
    )
    return plan


def hydrate_omitted_owner(index, snapshot, *, folder):
    from copy import deepcopy

    shared = run.load(run.ROOT / "structure/validated.json")
    from subtitler.editorial_workspace import planning_units

    shared = dict(shared, units=planning_units(run.ROOT))
    macro = snapshot["packet"]["macro_culling"]
    packet, view = prepare_owner(
        index,
        shared["units"][index],
        shared,
        run.load(run.ROOT / "visual/combined.json"),
        run.load(run.ROOT / "audio/planner-evidence.json"),
        macro=macro,
        folder=folder,
        publish=False,
        neighbor_omissions=snapshot["packet"].get("neighbor_omissions"),
    )
    item = omitted_snapshot(index, deepcopy(packet), macro)
    draft = item["draft"]
    draft["routing_deviation_ja"] = macro["forgone_ja"]
    return dict(packet=packet, view=view, draft=checked(draft, packet, packet["treatment_route"]), initial_turns=[])


def prepare_owner_evidence(adapter, index, unit, shared, combined, speech, folder, retry):
    """Bind retry omissions on the same legal boundaries that planning will use."""
    packet = base_owner_packet(index, unit, shared, combined, speech)
    from .boundary_refinement import enrich as refine_boundaries

    packet = refine_boundaries(adapter, packet)
    from .citation_coverage import enrich

    packet = enrich(adapter, packet)
    # Crossing text remains context at true source times, never a fake local quote.
    packet["nearby_semantic_context"] = [
        r
        for r in speech["semantic_speech"]
        if r["start_ms"] < unit["end_ms"] + 30000 and r["end_ms"] > unit["start_ms"] - 30000
    ]
    from subtitler.editorial_thought_context import validate_thoughts

    source_thoughts = validate_thoughts(run.load(run.ROOT / "meaning/validated.json"), speech["semantic_speech"])
    packet["speech_thoughts"] = [
        g for g in source_thoughts if g["start_ms"] < unit["end_ms"] and g["end_ms"] > unit["start_ms"]
    ]
    from subtitler.planner_speech_evidence import speech_timing_context

    member_ids = {mid for g in packet["speech_thoughts"] for mid in g["member_ids"]}
    context_rows = {
        r["id"]: r
        for r in packet["nearby_semantic_context"] + packet["crossing_transcript_context"] + packet["semantic_speech"]
    }
    context_rows.update({r["id"]: r for r in speech["semantic_speech"] if r["id"] in member_ids})
    packet["context_voice_owners"] = speech_timing_context(speech, list(context_rows.values()))["protected_audio"]
    run.save(folder / "thought-context/source-groups.json", packet["speech_thoughts"])
    if "fixed_passage" in unit:
        fixed = unit["fixed_passage"]
        packet["fixed_passage"] = {k: v for k, v in fixed.items() if k != "retry_sequence_ids"}
        packet["fixed_passage"]["kind"] = unit["kind"]
    if retry:
        from subtitler.editorial_retry_omissions import bind_omissions, filter_packet

        packet = bind_omissions(packet, retry)
        run.save(folder / "retry-decisions.json", packet["retry_decisions"])
        packet = filter_packet(packet)
    return packet


def prepare_retry_packet(index, unit, shared, combined, speech, folder, retry):
    return prepare_owner_evidence(run, index, unit, shared, combined, speech, folder, retry)


def prepare_owner(
    index,
    unit,
    shared,
    combined,
    speech,
    *,
    macro=None,
    retry=None,
    folder=None,
    publish=True,
    neighbor_omissions=None,
    retry_packet=None,
):
    """Prepare evidence and routing independently of editorial selection."""
    local = run.ROOT / "local" / f"{index:03}"
    if not publish and (folder is None or Path(folder).resolve().is_relative_to((run.ROOT / "local").resolve())):
        raise ValueError("Private preparation requires an isolated folder")
    folder = folder or local
    adapter = run
    if not publish:
        from functools import partial
        from types import SimpleNamespace

        budget = SimpleNamespace(slot=partial(run.BUDGET.slot, event_journal=folder / "request-timings.jsonl"))
        adapter = SimpleNamespace(
            **{
                k: getattr(run, k)
                for k in (
                    "load",
                    "save",
                    "SID",
                    "STATE",
                    "GAME",
                    "IO",
                    "MIC",
                    "DURATION",
                    "CONFIG",
                    "model_values",
                    "editorial_payload",
                )
            },
            ROOT=folder,
            BUDGET=budget,
            frame=partial(run.frame, output_root=folder),
            inspect=partial(run.inspect, output_root=folder, budget=budget),
        )

    def _omitted_pair(flags):
        return (bool((flags or {}).get("left_neighbor_omitted")), bool((flags or {}).get("right_neighbor_omitted")))

    saved = folder / "prepared-selection.json"
    if saved.exists():
        value = run.load(saved)
        if (
            value.get("planning_contract_version") == EDITORIAL_STAGE_VERSIONS["action_planning"]
            and value["packet"].get("scope_ms") == [unit["start_ms"], unit["end_ms"]]
            and value["packet"].get("macro_culling") == macro
            and value.get("retry_input") == retry
            and _omitted_pair(value["packet"].get("neighbor_omissions")) == _omitted_pair(neighbor_omissions)
        ):
            return value["packet"], value["view"]
    packet = (
        retry_packet
        if retry_packet is not None
        else prepare_owner_evidence(adapter, index, unit, shared, combined, speech, folder, retry)
    )
    if macro is not None:
        packet["macro_culling"] = macro
    if neighbor_omissions is not None:
        packet["neighbor_omissions"] = neighbor_omissions
    if packet.get("retry_whole"):
        return packet, packet
    from subtitler.editorial_planning_roster import keep_whole

    if not packet.get("retry_decisions") and keep_whole(unit, macro):
        packet["keep_whole"] = macro.get("retention_basis_ja") or unit["purpose_ja"]
    from .routing_bundle import classify_owner

    packet["episode_roles"], route = classify_owner(adapter, packet, folder, index)
    packet["treatment_route"] = route
    run.save(folder / "packet.json", packet)
    if route["route"] == "cutscene" or keeps_whole_beat(packet):
        view = dict(packet, frames=list(packet["frames"]))
    else:
        from .evidence_handoff import planning_view

        view = planning_view(adapter, packet, folder / "planner-evidence-handoff")
    if macro is not None:
        view["macro_culling"] = macro
    if neighbor_omissions is not None:
        view["neighbor_omissions"] = neighbor_omissions
    if retry:
        view["retry_decisions"] = packet["retry_decisions"]
    run.save(
        saved,
        dict(
            planning_contract_version=EDITORIAL_STAGE_VERSIONS["action_planning"],
            packet=packet,
            view=view,
            retry_input=retry,
        ),
    )
    return packet, view


def selection_context(index, packet, view, folder):
    """One prompt/evidence construction for independent and coordinated planning."""
    from .editorial_prefetch import VERSION, prepare as prefetch, planning_view as prefetched_view

    if packet.get("editorial_prefetch", {}).get("version") != VERSION:
        packet = prefetch(run, packet, folder / "editor-prefetch")
        run.save(folder / "packet.json", packet)
    view = prefetched_view(packet, view)
    if "neighbor_omissions" in packet:
        view["neighbor_omissions"] = packet["neighbor_omissions"]
    route = packet["treatment_route"]
    job = dict(
        operation=f"routed-plan-{index:03}",
        model="gpt-6.1-sol",
        reasoning_effort="medium",
        images=[r["path"] for r in view["frames"]],
        schema=schema_for(packet),
        compact_image_labels=True,
        prompt=run.planning_prompt()
        + "\n"
        + planner_policy(view)
        + "\n"
        + route_policy(route)
        + "\nUse this selected treatment within the owning passage; subepisodes retain their own stated purpose.\n"
        + json.dumps(run.planner_payload(view), ensure_ascii=False),
    )
    from .canonical_planning import rebound_view

    def make_job(material):
        from subtitler.editorial_retry_omissions import filter_packet

        current = filter_packet(rebound_view(view, packet, material))
        fixed_policy = (
            "Fixed retry_omissions are already removed. Return sections for the remaining ranges "
            "only; the assembler inserts fixed remove sections. Supply entry audits for every keep "
            "after a fixed omission. "
            if material.get("retry_omissions")
            else ""
        )
        return dict(
            job,
            schema=schema_for(material),
            images=[f["path"] for f in current["frames"]],
            prompt=fixed_policy
            + run.planning_prompt()
            + "\n"
            + planner_policy(current)
            + "\n"
            + route_policy(route)
            + "\nUse this selected treatment within the owning passage; subepisodes retain their own stated purpose.\n"
            + json.dumps(run.planner_payload(current), ensure_ascii=False),
        )

    return packet, view, make_job


def keeps_whole_beat(packet):
    return bool(packet.get("keep_whole") and not packet.get("retry_decisions"))


def continuous_plan(packet):
    from subtitler.editorial_cutscene_policy import continuous_keep_plan, preserved_scene_plan

    if keeps_whole_beat(packet):
        return continuous_keep_plan(packet, packet["keep_whole"], "keep_whole")
    return preserved_scene_plan(packet)


def draft_prepared(index, packet, view, folder):
    if packet["treatment_route"]["route"] == "cutscene" or keeps_whole_beat(packet):
        draft = checked(continuous_plan(packet), packet, packet["treatment_route"])
        turns = []
    else:
        packet, view, make_job = selection_context(index, packet, view, folder)
        from .automatic_planning import propose

        draft, turns = propose(
            run,
            packet,
            folder / "conversation",
            make_job,
            lambda value, material: checked(value, material, material["treatment_route"], require_ready=False),
        )
    item = dict(
        planning_contract_version=EDITORIAL_STAGE_VERSIONS["action_planning"],
        packet=packet,
        view=view,
        draft=draft,
        initial_turns=turns,
    )
    run.save(folder / "initial-draft.json", item)
    return item


def plan_prepared(index, packet, view, folder, *, initial_candidate=None, controller_folder=None):
    """Canonical planning stage on a complete, source-bound prepared packet."""
    sections = initial_candidate["sections"] if initial_candidate else []
    keep_only = initial_candidate is None or (
        initial_candidate["continuation_status"] == "sufficient_context"
        and len(sections) == 1
        and sections[0]["treatment"] == "keep"
        and sections[0]["transition"] == "hard"
        and sections[0]["duration_frames"] == 0
    )
    if packet["treatment_route"]["route"] == "cutscene" or (keeps_whole_beat(packet) and keep_only):
        from subtitler.editorial_boundary_compile import stamp_joins

        route = packet["treatment_route"]
        plan = checked(initial_candidate or continuous_plan(packet), packet, route)
        stamp_joins(packet, plan, ready=True)
        run.save(folder / "packet.json", packet)
        run.save(folder / "validated.json", plan)
        run.save(
            folder / "outcome.json",
            dict(
                planning_contract_version=EDITORIAL_STAGE_VERSIONS["action_planning"],
                plan=plan,
                route=route,
                turns=[],
                conversations=0,
                review_gate="validated_keep_only",
                model_review_required=False,
                treatments=["keep"],
            ),
        )
        return plan
    packet, view, make_job = selection_context(index, packet, view, folder)
    route = packet["treatment_route"]
    from .automatic_planning import plan as canonical_plan

    accepted, outcome = canonical_plan(
        run,
        packet,
        controller_folder or folder / "conversation",
        make_job,
        lambda candidate, material: checked(candidate, material, route, require_ready=False),
        initial_candidate=initial_candidate,
    )
    run.save(folder / "packet.json", accepted)
    run.save(folder / "validated.json", outcome["plan"])
    run.save(
        folder / "outcome.json",
        dict(
            outcome,
            planning_contract_version=EDITORIAL_STAGE_VERSIONS["action_planning"],
            route=route,
            model_review_required=outcome["review_gate"] != "validated_keep_only",
            treatments=[s["treatment"] for s in outcome["plan"]["sections"]],
        ),
    )
    run.record(
        f"routed-{index:03}",
        "complete",
        conversation_effort="medium",
        conversations=outcome["conversations"],
        turns=outcome["turns"],
        sections=len(outcome["plan"]["sections"]),
    )
    return outcome["plan"]
