"""Reuse local motion inspection for actual splices between separate owners."""

from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
import hashlib
import json

from .editorial_concurrency import SOL_WORKERS
from .editorial_boundary_compile import CROSS_OWNER_FADE_FRAMES
from .game_dialogue_evidence import assert_game_dialogue_boundary, cut_safe_dialogue_guards


def selected_presentation(section):
    if 'facts' not in section:
        return section
    # Narration anchor selection changes reference media only. The fact and
    # the actual retained window are the inputs to semantic join judgment.
    facts = [{k: v for k, v in row.items() if k not in ('anchor_frame_id', 'evidence_ids')}
             for row in section['facts']]
    return dict(section, facts=facts)


def selection_binding(owners):
    """Bind verification to the actual source, retained windows and treatments."""
    rows = [
        dict(owner=i, source_id=packet["source_id"], scope_ms=packet["scope_ms"], sections=[selected_presentation(row) for row in plan["sections"]])
        for i, plan, packet in owners
    ]
    return hashlib.sha256(json.dumps(rows, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


def assert_review_current(run):
    from .editorial_review_context import REVIEW_VERSION
    owners = [
        (int(p.parent.name), run.load(p), run.load(p.with_name("packet.json")))
        for p in sorted(run.ROOT.glob("local/*/validated.json"))
    ]
    report = run.load(run.ROOT / "semantic-handoffs/complete.json")
    if report.get('review_contract_version') != REVIEW_VERSION or report.get("selection_binding") != selection_binding(owners):
        raise ValueError("Assembled join review does not match the final selected sequence")


def cross_owner_packet(owners, join, *, export_join=None):
    """Merge source evidence, never local IDs or edit authority, for one real join."""
    packets = {str(i): packet for i, _, packet in owners}
    left, right = deepcopy(join["left"]), deepcopy(join["right"])
    if export_join is not None:
        left["start_ms"] = export_join.left.section["start_ms"]
        right["end_ms"] = export_join.right.section["end_ms"]
    else:
        # Adjacent kept owner edges are continuous footage, not a new scene's end.
        selected = [s for _, plan, _ in owners for s in plan["sections"] if s["treatment"] != "remove"]
        for row in reversed(selected):
            if row["end_ms"] == left["start_ms"] and row["treatment"] == left["treatment"]:
                left["start_ms"] = row["start_ms"]
        for row in selected:
            if row["start_ms"] == right["end_ms"] and row["treatment"] == right["treatment"]:
                right["end_ms"] = row["end_ms"]
    source_ids = {p["source_id"] for p in packets.values()}
    if len(source_ids) != 1:
        raise ValueError("Assembled join evidence mixes sources")
    needed = [p for p in packets.values() if p["scope_ms"][0] < right["end_ms"] and p["scope_ms"][1] > left["start_ms"]]
    packet = dict(source_id=next(iter(source_ids)), scope_ms=[left["start_ms"], right["end_ms"]])
    for field in [
        "frames",
        "semantic_speech",
        "protected_audio",
        "voice_cut_envelopes",
        "voice_tail_trims",
        "protected_game_dialogue",
        "optional_game_dialogue",
        "protected_visual_transitions",
    ]:
        records = [r for p in needed for r in p.get(field, [])]
        if field in ("protected_game_dialogue", "optional_game_dialogue"):
            by_id: dict[str, dict] = {}
            for r in records:
                gid = r.get("id")
                if not gid:
                    by_id[json.dumps(r, sort_keys=True)] = r
                    continue
                prev = by_id.get(gid)
                if prev is None or (
                    r.get("timing_basis") == "native_subtitle_display_step"
                    and prev.get("timing_basis") != "native_subtitle_display_step"
                ):
                    by_id[gid] = r
            packet[field] = list(by_id.values())
        else:
            packet[field] = list({json.dumps(r, sort_keys=True): r for r in records}.values())
    times = {b["source_ms"] for p in needed for b in p["boundaries"]}
    times.update([left["end_ms"], right["start_ms"]])
    packet["boundaries"] = [dict(id=f"assembled-{t}", source_ms=t) for t in sorted(times)]
    packet["gameplay_audio_cues"] = dict(
        candidates=[c for p in needed for c in p.get("gameplay_audio_cues", {}).get("candidates", [])]
    )
    # Preserve the incoming owner's entry_context_audits (and ensure its cited frame
    # is present in packet['frames']) so cross-owner review gets arrival-to-event frames.
    right_owner_row = next((row for row in owners if str(row[0]) == str(right.get("owner"))), None)
    entry_audits = []
    if right_owner_row is not None and right.get("start_id"):
        _, right_plan, right_packet = right_owner_row
        entry_audits = [
            deepcopy(a)
            for a in right_plan.get("entry_context_audits", [])
            if a.get("start_id") == right["start_id"]
        ]
        cited_ids = {a.get("entry_value", {}).get("event_frame_id") for a in entry_audits} - {None}
        if cited_ids:
            existing_ids = {f.get("id") for f in packet["frames"]}
            for f in right_packet.get("frames", []):
                if f.get("id") in cited_ids and f.get("id") not in existing_ids:
                    packet["frames"].append(deepcopy(f))
                    existing_ids.add(f.get("id"))
    plan_out = dict(sections=[left, right])
    if entry_audits:
        plan_out["entry_context_audits"] = entry_audits
    return packet, plan_out


def _motion_cache_key(packet, plan, assessment_version):
    from .editorial_context_recovery import request_identity

    # Strip incoming transition styling so applying a mechanical crossfade does
    # not invalidate the underlying cross-owner motion assessment.
    normalized_sections = [
        {k: v for k, v in row.items() if k not in ("transition", "duration_frames")}
        for row in plan["sections"]
    ]
    return request_identity(
        dict(
            assessment_version=assessment_version,
            packet=packet,
            sections=normalized_sections,
            entry_context_audits=plan.get("entry_context_audits", []),
        )
    )


def apply_cross_owner_transitions(owners, joins, *, fade_frames=CROSS_OWNER_FADE_FRAMES):
    """Apply motion-suggested crossfades across owner boundaries like local joins."""
    from .editorial_boundary_compile import project_export
    _, projected = project_export(owners)
    export_joins = {(j.owners, j.edges): j for j in projected}
    owner_plans = {int(i): deepcopy(plan) for i, plan, _ in owners}
    def fixed_scene(packet):
        route = packet.get('treatment_route')
        return (route.get('route') if isinstance(route, dict) else route) == 'cutscene'

    fixed = {int(i) for i,_,packet in owners if fixed_scene(packet)}
    updated = {}
    applied = []
    for join in joins:
        if join.get("source_edge_omission"):
            continue
        left, right = join["left"], join["right"]
        if left.get("owner") == right.get("owner") or left["end_ms"] == right["start_ms"]:
            continue
        finding = join.get("assembled_motion_finding")
        suggestion = finding.get("suggestion") if finding else None
        if not finding or suggestion not in ("crossfade", "dip_to_black") or finding.get("arrival_status") != "present":
            continue
        owner_index = int(right["owner"])
        plan = owner_plans.get(owner_index)
        if plan is None or owner_index in fixed:
            continue
        section = next(
            (
                row
                for row in plan.get("sections", [])
                if row.get("treatment") != "remove"
                and row["start_ms"] == right["start_ms"]
                and row["end_ms"] == right["end_ms"]
            ),
            None,
        )
        if section is None:
            continue
        if section.get("transition") != "hard":
            continue
        if section.get("relation") == "motion_match":
            if suggestion != "crossfade" or finding.get("visual_relation") != "same_scene_mismatch":
                continue
            section["relation"] = "after_cut"
        exact = export_joins.get(((int(left["owner"]), owner_index), (left["end_ms"], right["start_ms"])))
        if exact is None or not 1 <= fade_frames <= exact.usable_fade_frames:
            continue
        section["transition"] = suggestion
        section["duration_frames"] = fade_frames
        updated[owner_index] = plan
        applied.append(
            dict(
                join_id=join["id"],
                join_key=join.get("join_key"),
                owner=owner_index,
                out_ms=left["end_ms"],
                in_ms=right["start_ms"],
                transition=suggestion,
                duration_frames=fade_frames,
            )
        )
    return updated, applied


def inspect(run, owners, joins, folder, *, assess=None, assessment_version=None, cache_root=None, review_bindings=None,
            model="gpt-6-luna", reasoning_effort="high"):
    """Review cross-owner gaps using the caller's source motion assessor."""
    if assess is None:
        from .auto_edit import join_assessment as _join_assessment

        assess = _join_assessment.assess
        if assessment_version is None:
            assessment_version = _join_assessment.ASSESSMENT_VERSION
    pending = [
        j for j in joins if not j.get("source_edge_omission") and j["left"]["owner"] != j["right"]["owner"] and j["left"]["end_ms"] != j["right"]["start_ms"]
    ]
    use_cache = cache_root is not None and review_bindings is None
    if pending and use_cache and assessment_version is None:
        raise ValueError("Assembled motion caching requires the assessor's version")
    from .editorial_boundary_compile import project_export
    _, projected = project_export(owners)
    export_joins = {(join.owners, join.edges): join for join in projected}
    owner_packets = {i: packet for i, _, packet in owners}

    def locked(packet):
        route = packet.get("treatment_route")
        name = route.get("route") if isinstance(route, dict) else route
        return name == "cutscene" or bool(packet.get("keep_whole") and not packet.get("retry_decisions"))

    def one(join):
        expected = (join["left"]["end_ms"], join["right"]["start_ms"])
        owner_pair = (int(join["left"]["owner"]), int(join["right"]["owner"]))
        export_join = export_joins.get((owner_pair, expected))
        packet, plan = cross_owner_packet(owners, join, export_join=export_join)
        left, right = join["left"], join["right"]
        if (model, reasoning_effort) == ("gpt-6-luna", "high") and left["treatment"] == right["treatment"] == "keep":
            outgoing, incoming = (owner_packets[i] for i in owner_pair)
            packet["motion_endpoint_ownership"] = dict(
                out_floor=max(left["start_ms"], outgoing["scope_ms"][0]),
                in_ceiling=min(right["end_ms"], incoming["scope_ms"][1]),
                lock_out=locked(outgoing),
                lock_in=locked(incoming),
            )
        dialogue = cut_safe_dialogue_guards(packet)
        for point in expected:
            assert_game_dialogue_boundary(point, dialogue)
        binding = export_join.review_binding() if export_join is not None else None

        def stamp(finding):
            stamped = dict(finding, join_id=join["id"], export_review=binding)
            if (
                binding is not None
                and finding.get("suggestion") in ("crossfade", "dip_to_black")
                and finding.get("arrival_status") == "present"
            ):
                stamped["approved_fade_frames"] = CROSS_OWNER_FADE_FRAMES
            if "join_key" in join:
                stamped["join_key"] = join["join_key"]
            return stamped

        cache_path = None
        if use_cache:
            from .editorial_context_recovery import request_identity
            cache_key = [_motion_cache_key(packet, plan, assessment_version), binding]
            if (model, reasoning_effort) != ("gpt-6-luna", "high"):
                cache_key.append(dict(model=model, reasoning_effort=reasoning_effort))
            cache_path = cache_root / (request_identity(cache_key) + ".json")
            if cache_path.exists():
                cached = run.load(cache_path)
                if (cached.get("out_ms"), cached.get("in_ms")) == expected:
                    return join["id"], stamp(cached), None
        requests = []
        exact = dict(review_requests=requests) if review_bindings is not None else {}
        if (model, reasoning_effort) != ("gpt-6-luna", "high"):
            exact["model"] = model
            exact["reasoning_effort"] = reasoning_effort
        findings = assess(
            run,
            plan,
            packet,
            folder / join["id"],
            motion_step_ms=125,
            search_radius_ms=3000,
            candidates_per_side=0,
            allow_widen=False,
            **exact,
        )
        if len(findings) != 1 or (findings[0]["out_ms"], findings[0]["in_ms"]) != expected:
            raise ValueError("Assembled motion review missed the actual cross-owner join")
        if cache_path is not None:
            from .artifact_io import write_json_artifact

            write_json_artifact(cache_path, {k: v for k, v in findings[0].items() if k not in ("join_id", "join_key")})
        evidence = dict(export_review=binding, packet=packet, plan=plan, requests=requests) if requests else None
        return join["id"], stamp(findings[0]), evidence

    with ThreadPoolExecutor(max_workers=SOL_WORKERS) as pool:
        reviewed = list(pool.map(one, pending))
    findings = {join_id: finding for join_id, finding, _ in reviewed}
    if review_bindings is not None:
        review_bindings.update({join_id: evidence for join_id, _, evidence in reviewed if evidence is not None})
    for join in pending:
        join["assembled_motion_finding"] = findings[join["id"]]
    run.save(folder / "coverage.json", dict(selection_binding=selection_binding(owners), findings=findings))
