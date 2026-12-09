"""Audit actual selected joins across owner boundaries and narration treatment."""

import json
import hashlib
import re
from subtitler.editorial_assembled_join_review import (
    apply_cross_owner_transitions,
    selected_presentation,
    selection_binding,
)
from concurrent.futures import ThreadPoolExecutor
from subtitler.planner_speech_evidence import speech_timing_context
from subtitler.editorial_concurrency import SOL_WORKERS
from subtitler.editorial_review_context import (
    MAX_REPAIR_OWNERS,
    REVIEW_VERSION,
    assert_timing_repair_scope,
    core_repair_owners,
    external_predecessor,
    repair_owners,
    scope_contract,
    timing_repair_ranges,
)
from subtitler.editorial_completion import VIEWER_COMPLETION_POLICY
from subtitler.editorial_entry_pacing import (
    needs_opening_audit,
    neighbor_omissions,
    selection_edges,
    validate_entry_pacing,
)
from subtitler.editorial_retry_omissions import assemble


def repair_components(issues, lookup, owners=None):
    """Repair connected neighboring owners together without merging distant passages."""
    clusters = []
    for issue in issues:
        join = lookup[issue["join_id"]]
        core = (
            core_repair_owners(join, owners)
            if owners is not None
            else {int(join[side]["owner"]) for side in ["left", "right"]}
        )
        expanded = repair_owners(join, owners) if owners is not None else set(core)
        touching = [old for old in clusters if old["core"] & core]
        merged_core = set(core)
        merged_expanded = set(expanded)
        for old in touching:
            merged_core.update(old["core"])
            merged_expanded.update(old["expanded"])
            clusters.remove(old)
        clusters.append(dict(core=merged_core, expanded=merged_expanded))
    # Only merge clusters whose expanded edges touch if the combined group stays
    # within MAX_REPAIR_OWNERS; otherwise keep them separate and assign any
    # shared non-core neighbor to the cluster whose core is closer.
    merged = True
    while merged:
        merged = False
        for i in range(len(clusters)):
            for j in range(i + 1, len(clusters)):
                if clusters[i]["expanded"] & clusters[j]["expanded"]:
                    combined = clusters[i]["expanded"] | clusters[j]["expanded"]
                    if len(combined) <= MAX_REPAIR_OWNERS:
                        clusters[i]["core"] |= clusters[j]["core"]
                        clusters[i]["expanded"] = combined
                        clusters.pop(j)
                        merged = True
                        break
            if merged:
                break
    # Enforce pairwise disjointness across separate groups for RepairRound.
    for i in range(len(clusters)):
        for j in range(i + 1, len(clusters)):
            overlap = clusters[i]["expanded"] & clusters[j]["expanded"]
            for owner in sorted(overlap):
                in_i = owner in clusters[i]["core"]
                in_j = owner in clusters[j]["core"]
                if in_i and not in_j:
                    clusters[j]["expanded"].discard(owner)
                elif in_j and not in_i:
                    clusters[i]["expanded"].discard(owner)
                elif not in_i and not in_j:
                    dist_i = min(abs(owner - c) for c in clusters[i]["core"])
                    dist_j = min(abs(owner - c) for c in clusters[j]["core"])
                    if dist_i <= dist_j:
                        clusters[j]["expanded"].discard(owner)
                    else:
                        clusters[i]["expanded"].discard(owner)
    return sorted((sorted(cluster["expanded"]) for cluster in clusters), key=lambda group: group[0])


def repair_visual_frames(snapshots, group, edge_frames):
    """Editable restored units need their actual images, not only old cut edges."""
    frames = {f["path"]: f for f in edge_frames}
    for index in group:
        frames.update({f["path"]: f for f in snapshots[index]["packet"]["frames"]})
    return sorted(frames.values(), key=lambda f: (f["source_ms"], f["path"]))


REPAIR_IMAGE_LIMIT = 210


def fit_repair_images(job, frames, findings, scopes):
    """Keep dense evidence at the flagged joins and cover the intervening passage."""
    if len(frames) <= REPAIR_IMAGE_LIMIT:
        return job
    edges = [row["join"][side][key] for row in findings for side, key in (("left", "end_ms"), ("right", "start_ms"))]
    citations = {
        int(stamp) for row in findings for stamp in re.findall(r"game-frame-(\d+)", row["issue"]["description_ja"])
    }
    times = [frame["source_ms"] for frame in frames]
    chosen = {i for i, time in enumerate(times) if time in citations or any(abs(time - edge) <= 7000 for edge in edges)}
    for start, end in scopes:
        local = [i for i, time in enumerate(times) if start <= time < end]
        if local:
            chosen.update((local[0], local[-1]))
    if len(chosen) > REPAIR_IMAGE_LIMIT:
        raise ValueError("Flagged repair edges exceed the joint image budget")
    distance = [min(abs(time - times[i]) for i in chosen) for time in times]
    while len(chosen) < REPAIR_IMAGE_LIMIT:
        index = max((i for i in range(len(times)) if i not in chosen), key=distance.__getitem__)
        chosen.add(index)
        distance = [min(old, abs(time - times[index])) for old, time in zip(distance, times)]
    retained = [frames[i] for i in sorted(chosen)]
    heading, records = job["prompt"].rsplit("\n", 1)
    image_map = json.dumps([frame["source_ms"] for frame in retained], separators=(",", ":"))
    return dict(
        job,
        images=[frame["path"] for frame in retained],
        prompt=heading + "\nAttached images use dense samples near the flagged joins and broader coverage "
        "elsewhere in the editable passage. Source milliseconds for attachments 1 onward, in order: "
        + image_map
        + ". The full factual records and legal boundaries are below. Request bounded visual "
        "context if an exact decision requires an unpictured detail.\n" + records,
    )


def selected_joins(owners, speech, thoughts, *, duration=None):
    selected = [
        dict(selected_presentation(s), owner=str(i))
        for i, plan, _ in owners
        for s in plan["sections"]
        if s["treatment"] != "remove"
    ]
    joins = []
    scope = scope_contract(owners, duration) if duration is not None else None
    candidates = [
        (f"join-{n}", left, right, selected[max(0, n - 2) : n + 5], None)
        for n, (left, right) in enumerate(zip(selected, selected[1:]))
        if (left["end_ms"] != right["start_ms"] or left["treatment"] != right["treatment"])
        and (
            scope is None or any(a <= left["end_ms"] <= right["start_ms"] <= b for a, b in scope["editable_ranges_ms"])
        )
    ]
    if scope is not None and not scope["is_excerpt"]:
        if not selected:
            return []
        first, last = selected[0], selected[-1]
        if first["start_ms"] > 0:
            edge = dict(start_ms=0, end_ms=0, treatment="source_edge", owner=str(owners[0][0]))
            candidates.insert(0, ("source-start", edge, first, selected[:4], "start"))
        if last["end_ms"] < duration:
            edge = dict(start_ms=duration, end_ms=duration, treatment="source_edge", owner=str(owners[-1][0]))
            candidates.append(("source-end", last, edge, selected[-4:], "end"))
    for identity, left, right, chain, edge in candidates:
        a, b = left["end_ms"], right["start_ms"]
        join_key = f"{left['owner']}:{right['owner']}:{round(a)}:{round(b)}"
        joins.append(
            dict(
                id=identity,
                join_key=join_key,
                left=left,
                right=right,
                connected_thoughts=[g for g in thoughts if g["start_ms"] < b + 15000 and g["end_ms"] > a - 15000],
                source_speech=[
                    r for r in speech["semantic_speech"] if r["start_ms"] < b + 15000 and r["end_ms"] > a - 15000
                ],
                role_changes=[
                    dict(e, owner=str(i))
                    for i, _, p in owners
                    for e in p["episode_roles"]
                    if e["start_ms"] < b + 15000 and e["end_ms"] > a - 15000
                ],
            )
        )
        joins[-1]["vocal_observations"] = [
            e
            for _, _, p in owners
            for e in p["vocal_observations"]
            if e["source_interval_ms"][0] < b + 15000 and e["source_interval_ms"][1] > a - 15000
        ]
        joins[-1]["delivery_evidence"] = [
            e
            for _, _, p in owners
            for e in p.get("performance_expression_native_evidence", [])
            if e["binding"]["scope_ms"][0] < b + 15000 and e["binding"]["scope_ms"][1] > a - 15000
        ]
        joins[-1]["native_voice_owners"] = [
            r for r in speech["protected_audio"] if r["start_ms"] < b + 15000 and r["end_ms"] > a - 15000
        ]
        joins[-1]["voice_tail_trims"] = [
            t for _, _, p in owners for t in p.get("voice_tail_trims", []) if t["cut_ms"] == a
        ]
        joins[-1]["requested_hosted_speech"] = [
            r
            for _, _, p in owners
            for r in p.get("requested_hosted_speech", [])
            if r["scope_ms"][0] < b + 15000 and r["scope_ms"][1] > a - 15000
        ]
        if edge:
            joins[-1]["source_edge_omission"] = dict(edge=edge, omitted_range_ms=[a, b])
        joins[-1]["selected_sequence"] = chain
        relevant_packets = [p for i, _, p in owners if str(i) in {s["owner"] for s in chain}]
        references = {r["id"]: r for packet in relevant_packets for r in packet.get("gameplay_references", [])}
        if references:
            joins[-1]["gameplay_references"] = list(references.values())
        joins[-1]["source_episode_observations"] = [
            dict(scope_ms=p["scope_ms"], facts=p["prefetched_episode_context"]["facts"])
            for p in relevant_packets
            if p.get("prefetched_episode_context")
        ]
        contexts = [p["event_context"] for p in relevant_packets if p.get("event_context")]
        if contexts:
            joins[-1]["event_context"] = dict(
                events=list({e["id"]: e for c in contexts for e in c["events"]}.values()),
                links=list({(e["from_id"], e["to_id"], e["kind"]): e for c in contexts for e in c["links"]}.values()),
            )
        joins[-1]["sequence_speech"] = [
            r
            for r in speech["semantic_speech"]
            if any(
                r["start_ms"] < s["end_ms"] and r["end_ms"] > s["start_ms"] for s in chain if s["treatment"] == "keep"
            )
        ]
    return joins


def audit_timing(speech, batch):
    timing_rows = {r["id"]: r for j in batch for key in ["source_speech", "sequence_speech"] for r in j.get(key, [])}
    return speech_timing_context(speech, list(timing_rows.values()))


def material_motion_dimensions(join):
    motion = join.get("assembled_motion_finding") or {}
    dimensions = onset_repair_dimensions(motion)
    if (motion.get("cut_benefit") or {}).get("decision") != "needs_editor":
        return dimensions
    return dimensions | {
        dimension
        for dimension, defect in (
            ("visual_departure", motion.get("departure_phase") == "interrupted_action"),
            ("visual_arrival", motion.get("arrival_status") == "absent"),
        )
        if defect
    }


def onset_repair_dimensions(motion):
    paired = motion.get("paired_onsets") or {}
    preferred = paired.get("preferred_pair")
    if not preferred:
        return set()
    return {
        dimension
        for dimension, key in (("visual_departure", "out_ms"), ("visual_arrival", "in_ms"))
        if preferred[key] != motion[key]
    }


def seed_motion_repair_boundaries(packet, index, findings):
    """Bind reviewed alternate endpoints to the owner schemas used for repair."""
    if not any(onset_repair_dimensions(row["join"].get("assembled_motion_finding") or {}) for row in findings):
        return
    available = {row["source_ms"] for row in packet["boundaries"]}
    lo, hi = packet["scope_ms"]
    for finding in findings:
        join = finding["join"]
        motion = join.get("assembled_motion_finding") or {}
        paired = motion.get("paired_onsets") or {}
        if not paired.get("preferred_pair"):
            continue
        for side, key in (("left", "out_ms"), ("right", "in_ms")):
            if int(join[side]["owner"]) != index:
                continue
            for candidate in paired["pairs"]:
                stamp = candidate[key]
                if not lo < stamp < hi or stamp in available or stamp == motion[key]:
                    continue
                packet["boundaries"].append(
                    dict(id=f"motion-onset-{stamp}", source_ms=stamp, timing_basis="reviewed_motion_onset")
                )
                available.add(stamp)
    packet["boundaries"].sort(key=lambda row: row["source_ms"])


def motion_edge_stamps(join, dimension):
    """Reuse the retained-side samples on the assembled motion check's native burst."""
    from subtitler.exo import time_to_frame

    if dimension == "visual_departure":
        edge = join["left"]["end_ms"]
        last = int(max(0, time_to_frame(edge / 1000, 60) - 2) * 1000 / 60)
        return {t for t in (last, round(edge) - 125, round(edge) - 500) if join["left"]["start_ms"] <= t < edge}
    edge = join["right"]["start_ms"]
    # The exact boundary can be fractional; the assessment also samples the
    # rounded 125 ms grid inside the retained interval.
    return {t for t in (edge, round(edge) + 125, round(edge) + 500) if edge <= t < join["right"]["end_ms"]}


def audit_frame_stamps(run, batch):
    stamps = sorted(
        {
            t
            for j in batch
            for edge in [j["left"]["end_ms"], j["right"]["start_ms"]]
            for t in range(max(0, round(edge) - 3000), min(run.DURATION, round(edge) + 3000), 1000)
        }
    )
    from subtitler.exo import time_to_frame

    for join in batch:
        out = join["left"]["end_ms"]
        if out > 0:
            stamps.append(int(max(0, time_to_frame(out / 1000, 60) - 2) * 1000 / 60))
    motion_stamps = {
        t
        for join in batch
        for dimension in material_motion_dimensions(join)
        for t in motion_edge_stamps(join, dimension)
        if 0 <= t < run.DURATION
    }
    return sorted(
        set(stamps) | motion_stamps | {f["source_ms"] for j in batch for f in j.get("review_context_frames", [])}
    )


_VOLATILE_CLEAR_KEYS = {
    "id",
    "actual_selected_audio",
    "requested_review_context",
    "review_context_frames",
    "prior_round_findings",
}


def _base_clear_join(join):
    return {key: value for key, value in join.items() if key not in _VOLATILE_CLEAR_KEYS}


def clear_join_path(run, speech, join, review_scope, target):
    # Join ordinals are assigned by the current selection. The selected chain,
    # speech, delivery and motion evidence remain part of the reuse identity.
    from subtitler.editorial_context_recovery import request_identity

    evidence = dict(
        join=_base_clear_join(join), speech=audit_timing(speech, [join]), scope=review_scope, source_id=run.SID
    )
    return target / f"clear-joins-v{REVIEW_VERSION}" / (request_identity(evidence) + ".json")


def save_clear_join(run, speech, join, review_scope, target, frame_by_time, advisories):
    from subtitler.artifact_io import write_json_artifact

    issues = [r for r in advisories if r["join_id"] == join["id"]]
    if any(r.get("disposition") == "deferred_repair" for r in issues):
        return
    stamps = audit_frame_stamps(run, [_base_clear_join(join)])
    if all(t in frame_by_time for t in stamps):
        write_json_artifact(
            clear_join_path(run, speech, join, review_scope, target),
            dict(frames=[[t, frame_by_time[t]["sha256"]] for t in stamps], advisories=issues),
        )


def reuse_clear_join(run, speech, join, review_scope, target, *, advisories=None, evidence=None):
    path = clear_join_path(run, speech, join, review_scope, target)
    if not path.exists():
        return False
    saved = run.load(path)
    if any(r.get("disposition") == "deferred_repair" for r in saved.get("advisories", [])):
        return False
    stamps = audit_frame_stamps(run, [_base_clear_join(join)])
    frames = [run.frame(t, prefix="semantic-join-frames") for t in stamps]
    if saved["frames"] != [[f["source_ms"], f["sha256"]] for f in frames]:
        return False
    if advisories is not None:
        advisories.extend(dict(row, join_id=join["id"]) for row in saved.get("advisories", []))
    if evidence is not None:
        evidence[join["id"]] = dict(receipt=saved, frames=frames)
    return True


def validate_audit_issues(issues, batch):
    """Verify out_ms/in_ms attribution against batch joins; snap or drop mismatches."""
    by_id = {j["id"]: j for j in batch}
    validated = []
    corrections = []
    for raw in issues:
        issue = dict(raw)
        issue.setdefault("severity", "blocking")
        # Historical category-only judgments do not identify a visual interruption.
        issue.setdefault(
            "defect_dimension", "speech" if issue.get("category") == "unfinished_original" else "semantic_context"
        )
        join = by_id.get(issue.get("join_id"))
        if join is None:
            corrections.append(dict(action="dropped", reason="unknown_join_id", issue=issue))
            continue
        expected = (round(join["left"]["end_ms"]), round(join["right"]["start_ms"]))
        out_ms = issue.get("out_ms")
        in_ms = issue.get("in_ms")
        if out_ms is None or in_ms is None:
            issue["out_ms"], issue["in_ms"] = expected
            validated.append(issue)
            continue
        if abs(out_ms - expected[0]) <= 1 and abs(in_ms - expected[1]) <= 1:
            issue["out_ms"], issue["in_ms"] = expected
            validated.append(issue)
            continue
        matches = [
            j
            for j in batch
            if abs(out_ms - round(j["left"]["end_ms"])) <= 1 and abs(in_ms - round(j["right"]["start_ms"])) <= 1
        ]
        if len(matches) == 1:
            target_join = matches[0]
            corrections.append(
                dict(
                    action="snapped",
                    from_join_id=issue["join_id"],
                    to_join_id=target_join["id"],
                    out_ms=out_ms,
                    in_ms=in_ms,
                )
            )
            issue.update(
                join_id=target_join["id"],
                out_ms=round(target_join["left"]["end_ms"]),
                in_ms=round(target_join["right"]["start_ms"]),
            )
            validated.append(issue)
        else:
            corrections.append(
                dict(action="dropped", reason="timestamp_mismatch", expected=list(expected), issue=issue)
            )
    return validated, corrections


def audit_job(run, speech, batch, *, operation, review_scope=None, prior_findings=None):
    timing = audit_timing(speech, batch)
    stamps = audit_frame_stamps(run, batch)
    with ThreadPoolExecutor(max_workers=2) as pool:
        edge_frames = list(pool.map(lambda t: run.frame(t, prefix="semantic-join-frames"), stamps))
    join_ids = [j["id"] for j in batch]
    categories = ["unfinished_original", "missing_antecedent", "uncommunicated_reset", "setup_payoff", "join_quality"]
    severities = ["blocking", "advisory"]
    dimension = dict(type="string", enum=["speech", "visual_departure", "visual_arrival", "semantic_context"])
    fields = dict(
        join_id=dict(type="string", enum=join_ids),
        out_ms=dict(type="integer", minimum=0, maximum=run.DURATION),
        in_ms=dict(type="integer", minimum=0, maximum=run.DURATION),
        category=dict(type="string", enum=categories),
        defect_dimension=dimension,
        severity=dict(type="string", enum=severities),
        description_ja=dict(type="string"),
    )
    request_fields = dict(
        join_id=dict(type="string", enum=join_ids),
        start_ms=dict(type="integer", minimum=0, maximum=run.DURATION),
        end_ms=dict(type="integer", minimum=0, maximum=run.DURATION),
        reason_ja=dict(type="string"),
    )
    schema_props = dict(
        issues=dict(
            type="array",
            items=dict(type="object", properties=fields, required=list(fields), additionalProperties=False),
        ),
        context_requests=dict(
            type="array",
            maxItems=4,
            items=dict(
                type="object", properties=request_fields, required=list(request_fields), additionalProperties=False
            ),
        ),
    )
    required = ["issues", "context_requests"]
    confirmation_instruction = ""
    if prior_findings:
        verdict_fields = dict(
            join_id=dict(type="string", enum=join_ids),
            out_ms=dict(type="integer", minimum=0, maximum=run.DURATION),
            in_ms=dict(type="integer", minimum=0, maximum=run.DURATION),
            defect_dimension=dimension,
            contradictory_visual_frame_ms=dict(type="array", items=dict(type="number")),
            visual_counterevidence_ja=dict(type="string"),
            verdict=dict(type="string", enum=["confirm", "dismiss", "revise", "needs_context"]),
            category=dict(type="string", enum=categories),
            severity=dict(type="string", enum=severities),
            description_ja=dict(type="string"),
        )
        schema_props["verdicts"] = dict(
            type="array",
            items=dict(
                type="object", properties=verdict_fields, required=list(verdict_fields), additionalProperties=False
            ),
        )
        required.append("verdicts")
        confirmation_instruction = (
            "\nCONFIRMATION MODE: initial_findings lists the exact issues raised in the initial pass. "
            "Identify each prior finding by exact pair and defect_dimension. Audio can settle speech only. "
            "To dismiss or downgrade a visual interruption, cite contradictory_visual_frame_ms from the "
            "affected retained side of that splice and describe the contradictory visible action in visual_counterevidence_ja. "
            "For an absent arrival or interrupted action with cut_benefit=needs_editor, address the documented "
            "viewer consequence directly in the disposition and cite a frame in motion_edge_witnesses for that "
            "dimension. A later aftermath frame alone cannot excuse a missing arrival. A spoken setup followed by "
            "a mid-action exit with its payoff missing is a material setup_payoff or unfinished_original defect. "
            "Readable routine transitions may clear when the near-edge evidence explains what the viewer can follow. "
            "If evidence is missing, use needs_context with one bounded same-splice request covering the affected edge. "
            "Leave it empty and preserve the visual concern when audio or inconclusive evidence is all that is available. "
            "Return one verdict per initial finding: confirm (defect verified), dismiss (false positive or acceptable "
            "given actual_selected_audio/context), revise (defect verified with adjusted category/severity/description), "
            "or needs_context (emit matching context_requests). Emit issues ONLY for confirmed or revised defects; "
            "do not silently invent unrelated issues on other joins or upgrade a join_quality finding to a semantic "
            "category unless supported by explicit evidence in the payload.\n"
        )
    batch_schema = dict(type="object", properties=schema_props, required=required, additionalProperties=False)
    payload_body = dict(joins=batch, edge_frames=edge_frames, speech_timing=timing, review_scope=review_scope)
    witnesses = {
        j["id"]: {
            dimension: sorted(motion_edge_stamps(j, dimension)) for dimension in sorted(material_motion_dimensions(j))
        }
        for j in batch
        if material_motion_dimensions(j)
    }
    if witnesses:
        payload_body["motion_edge_witnesses"] = witnesses
    if prior_findings:
        payload_body["initial_findings"] = prior_findings
    job = dict(
        operation=operation,
        model="gpt-6.1-terra",
        reasoning_effort="medium",
        images=[f["path"] for f in edge_frames],
        schema=batch_schema,
        compact_image_labels=True,
        prompt=(
            "Audit the actual selected joins as a viewer, including joins across planning owners.\n"
            "Viewer-defect test for each join: (1) what expectation did the retained edit establish, "
            "(2) what actually survives the splice in footage and words, and (3) what consequential viewer "
            "misunderstanding or broken splice remains? Echo the exact join out_ms and in_ms (integer ms) on every issue.\n"
            "Separate speech, visual_departure, visual_arrival and semantic_context issues. For an airborne "
            "departure check the landing or carry; for a swing arrival check the readable onset or approach. "
            "Severity split: use blocking ONLY for material viewer-facing defects that require repair (broken sentence "
            "or missing antecedent, uncommunicated reset/attempt change, genuinely abandoned payoff, or broken/interrupted "
            "splice). Use advisory for minor polish, optional tighter exits, or cosmetic transition preferences that do "
            "not warrant reopening the edit.\n"
            "Transitions & pacing: cross-owner crossfades recommended by motion analysis are applied mechanically before "
            "audit—do NOT raise a blocking issue merely to suggest a cosmetic crossfade when an immediate cue or clean "
            "handoff works. A section transition/duration_frames applies to its INCOMING start, never its outgoing exit. "
            "Do not re-plan whole passages or raise blocking issues solely for minor avoidable traversal.\n"
            "Scope & edges: review_scope states edit authority. Outside its editable ranges, selection is UNKNOWN, not "
            "omitted. selected_sequence is a neighborhood, not the complete edit—do not flag a missing payoff solely "
            "because continuation lies beyond that neighborhood or an excerpt edge. source_edge_omission marks a real "
            "trim at the start or end of a full-source edit (source_edge has no media; never require a fade or motion "
            "match there). Exempt end-of-source forward hooks or teasers whose resolution does not exist in the source.\n"
            "Evidence: source-bound assembled_motion_finding inspects the actual cross-owner splice. Exact "
            "actual_selected_audio and voice_tail_trims supersede broad approximate transcript timing; filler alone is "
            "not an unfinished claim, omitted continuation is context rather than retained dialogue, and unknown or "
            "incomplete audio is not proof of silence. Original-to-narration must not abandon an original sentence; "
            "narration-to-original must establish the returning referent. A reset/retry that matters to the viewer needs "
            "a clear cue or unmistakable new-attempt handoff. If essential source evidence is missing, return a "
            "context_request (at most 30s) instead of guessing. If acceptable in the actual footage/words, emit no issue. "
            "Use Japanese.\n"
        )
        + confirmation_instruction
        + (
            "\nWhen paired_onsets has a preferred_pair, explicitly adjudicate whether the retained sides repeat "
            "a locomotion start and whether the suggested splice preserves the beat.\n"
            if any(onset_repair_dimensions(j.get("assembled_motion_finding") or {}) for j in batch)
            else ""
        )
        + VIEWER_COMPLETION_POLICY
        + "\n"
        + json.dumps(run.editorial_payload(payload_body), ensure_ascii=False),
    )
    return job, edge_frames


def finding_identity(row):
    return row["out_ms"], row["in_ms"], row["defect_dimension"]


def reconcile_verdicts(prior, issues, verdicts, batch, frames, run):
    expected = {finding_identity(row): row for row in prior}
    if any(not {"out_ms", "in_ms", "defect_dimension"} <= row.keys() for row in verdicts):
        raise ValueError("Semantic audit verdict is missing its splice identity")
    by_key = {finding_identity(row): row for row in verdicts}
    if (
        len(by_key) != len(verdicts)
        or by_key.keys() != expected.keys()
        or any(row.get("join_id") != expected[identity]["join_id"] for identity, row in by_key.items())
    ):
        raise ValueError("Semantic audit requires one exact verdict per prior splice and defect dimension")

    current = {finding_identity(row): row for row in issues}
    by_id = {join["id"]: join for join in batch}
    attached = {f["source_ms"] for f in frames}
    for identity, finding in expected.items():
        verdict = by_key[identity]
        decision = verdict["verdict"]
        if decision in ("confirm", "revise"):
            current.setdefault(
                identity,
                {
                    k: v
                    for k, v in verdict.items()
                    if k not in ("verdict", "contradictory_visual_frame_ms", "visual_counterevidence_ja")
                },
            )
        if decision not in ("dismiss", "confirm", "revise"):
            current.setdefault(identity, finding)
        dimension = finding["defect_dimension"]
        if not dimension.startswith("visual_"):
            continue
        join = by_id[finding["join_id"]]
        material = dimension in material_motion_dimensions(join)
        citations = set(verdict.get("contradictory_visual_frame_ms", []))
        allowed = set(audit_frame_stamps(run, [join])) & attached
        if dimension == "visual_departure":
            start, end = join["left"].get("start_ms", 0), join["left"]["end_ms"]
        else:
            start, end = join["right"]["start_ms"], join["right"].get("end_ms", run.DURATION)
        contradicted = (
            bool(citations)
            and citations <= allowed
            and all(start <= t < end for t in citations)
            and bool(verdict.get("visual_counterevidence_ja", "").strip())
        )
        if material:
            contradicted = contradicted and bool(citations & motion_edge_stamps(join, dimension))
            if not contradicted or decision not in ("dismiss", "revise"):
                sustained = current.get(identity, finding)
                current[identity] = dict(sustained, severity="blocking")
                continue
        revised = current.get(identity)
        if contradicted and decision == "dismiss":
            current.pop(identity, None)
        elif not contradicted and (
            not revised or (finding["severity"] == "blocking" and revised["severity"] == "advisory")
        ):
            current[identity] = finding
    for identity, row in current.items():
        if row["category"] in ("setup_payoff", "unfinished_original") and material_motion_dimensions(
            by_id[row["join_id"]]
        ):
            current[identity] = dict(row, severity="blocking")
    return list(current.values())


def bounded_motion_context(result, prior, batch, duration):
    """Allow one source inspection per material splice while keeping its defect pending."""
    joins = {join["id"]: join for join in batch if material_motion_dimensions(join)}
    requested = {finding_identity(v) for v in result.get("verdicts", []) if v["verdict"] == "needs_context"}
    edges = {}
    for finding in prior or []:
        join_id, dimension = finding["join_id"], finding["defect_dimension"]
        if (
            join_id in joins
            and dimension in material_motion_dimensions(joins[join_id])
            and finding_identity(finding) in requested
        ):
            edge = (
                joins[join_id]["left"]["end_ms"]
                if dimension == "visual_departure"
                else joins[join_id]["right"]["start_ms"]
            )
            edges.setdefault(join_id, set()).add(edge)
    accepted, used = [], set()
    for request in result.get("context_requests", []):
        join_id = request["join_id"]
        if join_id in joins:
            start, end = request["start_ms"], request["end_ms"]
            if (
                join_id in used
                or joins[join_id].get("requested_review_context")
                or not 0 <= start < end <= duration
                or end - start > 30000
                or not request["reason_ja"].strip()
                or not any(start <= edge < end for edge in edges.get(join_id, ()))
            ):
                continue
            used.add(join_id)
        accepted.append(request)
    return accepted


def inspect_batch(
    run, speech, batch, folder, batch_index, review_scope, *, confirmed=False, context_round=None, prior_findings=None
):
    from subtitler.artifact_io import write_json_artifact

    if prior_findings:
        prior_findings = list(
            {
                finding_identity(row): row
                for row in sorted(prior_findings, key=lambda row: row["severity"] == "blocking")
            }.values()
        )
    mode = (
        ("audio-confirmed" if confirmed else "initial")
        if context_round is None
        else f"requested-context-v2-{context_round}"
    )
    job, edge_frames = audit_job(
        run,
        speech,
        batch,
        operation=f"source-semantic-handoffs-v{REVIEW_VERSION}-{mode}",
        review_scope=review_scope,
        prior_findings=prior_findings,
    )
    if prior_findings and not confirmed and context_round is None:
        job["prompt"] += (
            "\nAdjudicate the prior visual observations AND independently audit every current join and dimension."
        )
    if context_round is not None:
        job["prompt"] += (
            "\nrequested_review_context supplies bounded source evidence, not retained footage or additional edit ownership. Audio times are relative to each binding.scope_ms start and remain approximate. Use the distinct microphone and gameplay channels to answer the factual question; unknown audio is not silence."
        )
    target = folder / mode / f"batch-{batch_index:03}"
    result = run.inspect(job, target)
    raw_issues = result.get("issues", [])
    validated_issues, corrections = validate_audit_issues(raw_issues, batch)
    if prior_findings:
        validated_issues = reconcile_verdicts(
            prior_findings, validated_issues, result.get("verdicts", []), batch, edge_frames, run
        )
    result = dict(
        result,
        issues=validated_issues,
        context_requests=bounded_motion_context(result, prior_findings, batch, run.DURATION),
    )
    write_json_artifact(
        target / "batch-evidence.json",
        dict(
            mode=mode,
            join_ids=[j["id"] for j in batch],
            edge_frames=edge_frames,
            attribution_corrections=corrections,
            request=run.load(target / "inspection-reuse.json"),
        ),
    )
    return result, edge_frames


def splice_identity(owners, join):
    """Bind the delivered windows, source evidence and incoming audit independently of planner prose."""
    from subtitler.editorial_assembled_join_review import cross_owner_packet
    from subtitler.editorial_boundary_compile import current_join_certificates
    from subtitler.editorial_context_recovery import request_identity

    packet, plan = cross_owner_packet(owners, join)
    return request_identity(
        dict(
            owners=[join["left"]["owner"], join["right"]["owner"]],
            evidence=packet,
            presentation=current_join_certificates(packet, plan),
        )
    )


def reviewed_splices(run, folder, state, owners):
    from subtitler.artifact_io import write_json_artifact
    from subtitler.editorial_context_recovery import request_identity
    from subtitler.editorial_repair_journal import bind

    coverage_path = folder / "assembled-motion" / "coverage.json"
    result_path = folder / "result.json"
    if not coverage_path.exists() or not result_path.exists():
        return set()
    coverage, result = run.load(coverage_path), run.load(result_path)
    if coverage["selection_binding"] != state["selection_binding"] or "blocking_issues" not in result:
        return set()
    evidence = [run.load(p) for p in sorted((folder / "initial").glob("*/batch-evidence.json"))]
    origin = request_identity(
        dict(
            version=REVIEW_VERSION,
            bindings=state.get("owner_bindings"),
            coverage=coverage,
            verdict=result,
            batches=evidence,
        )
    )
    cache = folder / "adjudicated-splices" / (origin + ".json")
    reviewed = {key for batch in evidence for key in batch["join_ids"]} | set(result.get("reused_join_ids", []))
    unresolved = {row["join_id"] for row in result["issues"] + result.get("context_requests", [])}
    deferred = {row["join_id"] for row in result["issues"] if row.get("disposition") == "deferred_repair"}
    rows = [
        dict(selected_presentation(s), owner=str(i))
        for i, v, _ in owners
        for s in v["sections"]
        if s["treatment"] != "remove"
    ]
    proofs = set()
    if cache.exists() and not deferred:
        proofs.update(run.load(cache)["identities"])
    elif selection_binding(owners) == state["selection_binding"] and state.get("owner_bindings") == {
        str(i): bind(dict(packet=p, plan=v)) for i, v, p in owners
    }:
        for n, (left, right) in enumerate(zip(rows, rows[1:])):
            key = f"join-{n}"
            finding = coverage["findings"].get(key)
            if (
                key in reviewed
                and key not in unresolved
                and finding
                and left["owner"] != right["owner"]
                and (finding["out_ms"], finding["in_ms"]) == (left["end_ms"], right["start_ms"])
            ):
                proofs.add(splice_identity(owners, dict(left=left, right=right)))
        advisory_records = {}
        for issue in result.get("advisory_issues", []):
            finding = coverage["findings"].get(issue["join_id"])
            if finding:
                advisory_records.setdefault(finding["join_key"], []).append(issue)
        write_json_artifact(cache, dict(identities=sorted(proofs), advisories=advisory_records))
    # Advisory findings were adjudicated too. An interrupted round can have a
    # different join numbering after earlier groups committed their repairs.
    from subtitler.editorial_assembled_join_review import cross_owner_packet

    blocked = {r["join_id"] for r in result["blocking_issues"] + result.get("context_requests", [])}
    advisory = {r["join_id"] for r in result.get("advisory_issues", [])} & reviewed - blocked - deferred
    keys = {coverage["findings"][k]["join_key"] for k in advisory if k in coverage["findings"]}
    for left, right in zip(rows, rows[1:]):
        if (
            left["owner"] == right["owner"]
            or f"{left['owner']}:{right['owner']}:{left['end_ms']}:{right['start_ms']}" not in keys
        ):
            continue
        join = dict(left=left, right=right)
        packet, _ = cross_owner_packet(owners, join)
        lo, hi = packet["scope_ms"]
        # Include adjoining owners: a changed continuous neighbor can alter
        # the original review window even when the cut endpoints are identical.
        if all(
            bind(dict(packet=p, plan=v)) == state["owner_bindings"].get(str(i))
            for i, v, p in owners
            if p["scope_ms"][0] <= hi and lo <= p["scope_ms"][1]
        ):
            proofs.add(splice_identity(owners, join))
    return proofs


class CandidateRejected(ValueError):
    """A candidate editorial decision that can be corrected by the planner."""


class OuterFenceRejected(CandidateRejected):
    """The candidate moved one or more pinned outer edges."""

    def __init__(self, violated_pins: dict[str, tuple[int | float, int | float | None]]):
        self.violated_pins = violated_pins
        super().__init__(
            "; ".join(f"Pinned outer {key} must remain {pin}, got {edge}" for key, (pin, edge) in violated_pins.items())
        )


class FencedMotionRejected(CandidateRejected):
    """The failed precommit motion checks all concern pinned outer splices."""

    def __init__(self, message, reviews):
        super().__init__(message)
        self.reviews = reviews


def outer_fence(owners, group, findings):
    targeted = {
        (str(j["left"]["owner"]), str(j["right"]["owner"]), j["left"]["end_ms"], j["right"]["start_ms"])
        for row in findings
        for j in [row["join"]]
    }
    selected = [(i, s) for i, plan, _ in owners for s in plan["sections"] if s["treatment"] != "remove"]
    pins = {}
    for (left, a), (right, b) in zip(selected, selected[1:]):
        if (str(left), str(right), a["end_ms"], b["start_ms"]) in targeted:
            continue
        if left < min(group) and right in group:
            pins["start_ms"] = b["start_ms"]
        if left in group and right > max(group):
            pins["end_ms"] = a["end_ms"]
    return pins


def check_outer_fence(plans, pins):
    selected = [s for i in sorted(plans) for s in plans[i]["sections"] if s["treatment"] != "remove"]
    violated = {}
    for key, value in pins.items():
        edge = selected[0 if key == "start_ms" else -1][key] if selected else None
        if edge != value:
            violated[key] = (value, edge)
    if violated:
        raise OuterFenceRejected(violated)


def _verify_repaired_cross_owner_joins(run, proposed_owners, group, dest, reviewed=(), *, required=None, pins=None):
    """Pre-commit check that repaired cross-owner splices do not introduce broken cuts."""
    if required is None and (not hasattr(run, "frame") or not hasattr(run, "save")):
        return {}
    from subtitler.editorial_assembled_join_review import inspect as inspect_assembled

    selected = [
        dict(selected_presentation(s), owner=str(i))
        for i, plan, _ in proposed_owners
        for s in plan.get("sections", [])
        if s.get("treatment") != "remove"
    ]
    group_str = {str(i) for i in group}
    changed_joins = [
        dict(id=f"verify-{n}", left=left, right=right)
        for n, (left, right) in enumerate(zip(selected, selected[1:]))
        if left["owner"] != right["owner"]
        and left["end_ms"] != right["start_ms"]
        and (required is not None or left["owner"] in group_str or right["owner"] in group_str)
    ]

    def key(join):
        left, right = join["left"], join["right"]
        return (int(left["owner"]), int(right["owner"])), (left["end_ms"], right["start_ms"])

    if required is not None:
        changed_joins = [j for j in changed_joins if key(j) in required]
    elif reviewed:
        changed_joins = [j for j in changed_joins if splice_identity(proposed_owners, j) not in reviewed]
    if not changed_joins:
        return {}
    cache_root = (
        run.ROOT / "semantic-handoffs" / f"assembled-motion-cache-v{REVIEW_VERSION}" if hasattr(run, "ROOT") else None
    )

    def fenced(join):
        (left, right), (out_ms, in_ms) = key(join)
        return (
            left < min(group)
            and right in group
            and pins.get("start_ms") == in_ms
            or left in group
            and right > max(group)
            and pins.get("end_ms") == out_ms
        )

    exact_reviews = {} if pins and any(fenced(join) for join in changed_joins) else None
    options = dict(cache_root=cache_root, model="gpt-6.1-terra", reasoning_effort="medium")
    if exact_reviews is not None:
        options["review_bindings"] = exact_reviews
    inspect_assembled(run, proposed_owners, changed_joins, dest / "precommit-motion", **options)
    defects = []
    failed = []
    for join in changed_joins:
        finding = join.get("assembled_motion_finding") or {}
        if finding.get("suggestion") == "reconsider_endpoints" and (
            finding.get("departure_phase") == "interrupted_action" or finding.get("arrival_status") == "absent"
        ):
            failed.append(join)
            defects.append(
                f"{finding.get('out_ms')}-{finding.get('in_ms')}ms ({finding.get('departure_phase')}/{finding.get('arrival_status')}): {finding.get('reason_ja', '')}"
            )
    if defects:
        message = "Proposed repair introduced broken cross-owner splice(s): " + "; ".join(defects)
        if exact_reviews and all(j["id"] in exact_reviews for j in changed_joins) and all(fenced(j) for j in failed):
            raise FencedMotionRejected(
                message, [(exact_reviews[j["id"]], j["assembled_motion_finding"]) for j in changed_joins]
            )
        raise CandidateRejected(message)
    return {key(join): join["assembled_motion_finding"] for join in changed_joins}


def overlay_owners(owners, replacements):
    return [
        (i, replacements[i]["plan"], replacements[i]["packet"]) if i in replacements else (i, plan, packet)
        for i, plan, packet in owners
    ]


def neighbor_packet(index, packet, edges):
    if index not in edges:
        return packet
    actual = neighbor_omissions(index, edges)
    if "neighbor_omissions" in packet or any(value is not None for value in actual.values()):
        return dict(packet, neighbor_omissions=actual)
    return packet


def revalidate_neighbor_entries(owners, proposed, validate, *, checked_owners=()):
    """Validate read-only neighbors whose previously checked seam is being changed."""
    before, after = selection_edges(owners), selection_edges(proposed)
    for index, plan, packet in proposed:
        if index in checked_owners or index not in before or index not in after:
            continue
        if neighbor_omissions(index, before) != neighbor_omissions(index, after):
            try:
                validate(plan, neighbor_packet(index, packet, after))
            except ValueError as error:
                raise ValueError(
                    f"Owner {index} has an invalid entry after neighbor selection changed: {error}"
                ) from error


def opening_audit_issues(owners, joins):
    """Queue an opening audit missed by an intervening context or delivery edit."""
    incoming = {(join["right"]["owner"], join["right"]["start_ms"]): join for join in joins}
    edges = selection_edges(owners)
    for index, plan, packet in owners:
        if index not in edges or not neighbor_omissions(index, edges)["left_neighbor_omitted"]:
            continue
        if not needs_opening_audit(plan, packet):
            continue
        opening = plan["sections"][0]
        join = incoming.get((str(index), opening["start_ms"]))
        if join is None:
            continue
        audit = [a for a in plan.get("entry_context_audits", []) if a["start_id"] == opening["start_id"]]
        try:
            validate_entry_pacing(audit, dict(sections=[opening]), neighbor_packet(index, packet, edges))
        except ValueError as error:
            yield dict(
                join_id=join["id"],
                out_ms=round(join["left"]["end_ms"]),
                in_ms=round(join["right"]["start_ms"]),
                category="join_quality",
                severity="blocking",
                defect_dimension="visual_arrival",
                opening_audit_contract=True,
                description_ja=f"直前の区間が省略されたため、冒頭の keep に有効な entry_context_audit が必要です。 {error}",
            )


def stage_export_witnesses(owners, replacements, *, reviews=None, review_changed=None):
    """Validate the projected generation and add witnesses to its journal-bound packets."""
    from copy import deepcopy
    from subtitler.editorial_boundary_compile import assert_current_joins, project_export

    _, before = project_export(owners)
    proposed = overlay_owners(owners, replacements)
    _, after = project_export(proposed)
    previous = {(j.owners, j.edges): j for j in before if j.owners[0] != j.owners[1]}
    packets = {i: packet for i, _, packet in proposed}
    plans = {i: plan for i, plan, _ in proposed}
    cross = {(j.owners, j.edges): j for j in after if j.owners[0] != j.owners[1]}
    fades = {key: j for key, j in cross.items() if j.right.section["transition"] == "crossfade"}
    changed = {
        key
        for key, j in cross.items()
        if key not in previous
        or j.review_binding() != previous[key].review_binding()
        or j.right.section["transition"] != previous[key].right.section["transition"]
        or j.right.section["duration_frames"] != previous[key].right.section["duration_frames"]
    }
    needed = {
        key
        for key, j in fades.items()
        if (key in changed or set(j.owners) & replacements.keys())
        and packets[j.owners[1]].get("incoming_export_fade") != j.witness()
    }
    findings = dict(reviews or {})
    hard = {
        key
        for key in changed - fades.keys()
        if key not in previous
        or bool(set(cross[key].owners) & replacements.keys())
        or cross[key].right.section["transition"] != previous[key].right.section["transition"]
        or cross[key].right.section["duration_frames"] != previous[key].right.section["duration_frames"]
    }
    required = (hard | needed) - findings.keys()
    if review_changed is not None and required:
        findings.update(review_changed(proposed, required))
    for key in hard:
        if findings.get(key, {}).get("export_review") != cross[key].review_binding():
            raise ValueError(f"Changed cross-owner export join has no matching source review: {key}")
    for key in needed:
        join = fades[key]
        incoming = join.owners[1]
        if incoming not in replacements:
            replacements[incoming] = dict(packet=deepcopy(packets[incoming]), plan=plans[incoming])
        replacements[incoming]["packet"]["incoming_export_fade"] = join.witness_from_review(findings.get(key, {}))
    recipients = {j.owners[1] for j in fades.values()}
    for join in previous.values():
        incoming = join.owners[1]
        if incoming not in recipients and "incoming_export_fade" in packets[incoming]:
            if incoming not in replacements:
                replacements[incoming] = dict(packet=deepcopy(packets[incoming]), plan=plans[incoming])
            replacements[incoming]["packet"].pop("incoming_export_fade", None)
    for pair in replacements.values():
        assert_current_joins(pair["packet"], pair["plan"], required=True)


def fenced_rejection_binding(group, base, proposed, repair_job, editable, reviewed, pins, error, evidence):
    # Deliberately bind the whole validated candidate. Even an interior cut can
    # change the retained window and arrival evidence at an unchanged outer pin.
    failure = error.violated_pins if isinstance(error, OuterFenceRejected) else error.reviews
    value = dict(
        group=group,
        frozen=base,
        proposed=proposed,
        editable=editable,
        pins=pins,
        reviewed=sorted(reviewed),
        job=repair_job,
        images=image_hashes(repair_job),
        evidence=evidence,
        failure_type=type(error).__name__,
        failure=failure,
    )
    return hashlib.sha256(json.dumps(value, sort_keys=True, ensure_ascii=False).encode("utf8")).hexdigest()


def repeated_fenced_blocker(dest, binding, correction, error):
    from subtitler.artifact_io import write_json_artifact
    from subtitler.editorial_repair_journal import read

    blocker = dest / "fenced-blockers" / (binding + ".json")
    saved = read(blocker) if blocker.exists() else {}
    first = saved.get("correction") if saved.get("binding") == binding else None
    if first is None or correction < first:
        write_json_artifact(blocker, dict(binding=binding, correction=correction, reason=str(error)))
    # A resumed candidate cannot count its own previously recorded attempt.
    return first is not None and first < correction


def propose_repair(
    run,
    iteration,
    snapshots,
    group,
    repair_job,
    dest,
    inspect,
    editable=None,
    reviewed=(),
    pins=None,
    *,
    initial_result=None,
    frozen_binding=None,
    frozen_evidence=None,
):
    result = inspect(repair_job, dest) if initial_result is None else initial_result
    # Validate the whole group before committing any side. A contract failure is
    # evidence for another coordinated repair, never permission for a partial join.
    from subtitler.editorial_repair_journal import RepairExhausted

    owners = [(i, entry["plan"], entry["packet"]) for i, entry in sorted(snapshots.items())]
    for correction in range(3):
        try:
            if editable:
                result = dict(result)
                for index in group:
                    if not editable[str(index)]:
                        result[f"owner_{index:03}"] = snapshots[index]["plan"]
            try:
                proposed = [
                    (i, assemble(result[f"owner_{i:03}"], packet) if i in group else plan, packet)
                    for i, plan, packet in owners
                ]
                edges = selection_edges(proposed)

                def validate(plan, packet):
                    return iteration.checked(plan, packet, packet["treatment_route"], require_ready=False)

                packets = {
                    i: dict(
                        neighbor_packet(i, packet, edges),
                        external_selected_predecessor=external_predecessor(proposed, i),
                    )
                    for i, _, packet in proposed
                    if i in group
                }
                validated = {}
                writable = {i for i in group if not editable or editable[str(i)]}
                for i, plan, _ in proposed:
                    if i in group:
                        validated[i] = validate(plan, packets[i]) if i in writable else plan
                revalidate_neighbor_entries(owners, proposed, validate, checked_owners=writable)
                if editable:
                    for index in group:
                        assert_timing_repair_scope(snapshots[index]["plan"], validated[index], editable[str(index)])
            except ValueError as error:
                raise CandidateRejected(str(error)) from error
            proposed_validated = [
                (i, validated[i], packets[i]) if i in validated else (i, plan, packet) for i, plan, packet in owners
            ]
            check_outer_fence(validated, pins or {})
            options = dict(pins=pins) if pins else {}
            _verify_repaired_cross_owner_joins(
                run, proposed_validated, group, dest / f"verify-{correction}", reviewed, **options
            )
            break
        except CandidateRejected as error:
            binding = None
            if isinstance(error, (OuterFenceRejected, FencedMotionRejected)):
                try:
                    evidence = frozen_evidence() if frozen_evidence is not None else {}
                    if evidence is not None:
                        binding = fenced_rejection_binding(
                            group,
                            frozen_binding,
                            proposed_validated,
                            repair_job,
                            editable,
                            reviewed,
                            pins,
                            error,
                            evidence,
                        )
                except OSError:
                    # Missing historical evidence cannot justify dropping a correction.
                    pass
                if binding and repeated_fenced_blocker(dest, binding, correction, error):
                    raise RepairExhausted(str(error), attempts=correction + 1, fenced_binding=binding) from error
            if correction == 2:
                raise RepairExhausted(str(error), fenced_binding=binding) from error
            correction_folder = dest / f"contract-{correction}"
            correction_job = dict(
                repair_job,
                operation=repair_job["operation"] + f"-contract-{correction}",
                prompt=repair_job["prompt"]
                + "\nCorrect the contract failure in this coordinated candidate; preserve complementary meaning across all owners.\n"
                + json.dumps(dict(candidate=result, failure=str(error)), ensure_ascii=False),
            )
            result = inspect(correction_job, correction_folder)
    from subtitler.editorial_delivery_handoff import record

    for index in group:
        record(packets[index], validated[index], str(dest))
    return {index: dict(packet=packets[index], plan=validated[index]) for index in group}


def inspect_large_repair(inspect, job, dest):
    # Larger assembled requests need time for ingestion as well as generation.
    # The deadline is transport metadata and does not change cached evidence.
    return inspect(dict(job, timeout_sec=360), dest, retry_timeout=False)


def image_hashes(job):
    from pathlib import Path

    return [hashlib.sha256(Path(path).read_bytes()).hexdigest() for path in job.get("images", [])]


def frozen_splice_evidence(run, folder, findings, pins):
    """Bind the audit receipts and actual image bytes that informed this repair."""
    join_ids = {row["issue"]["join_id"] for row in findings}
    coverage = folder / "assembled-motion" / "coverage.json"
    motion = run.load(coverage)["findings"] if coverage.exists() else {}
    join_ids.update(
        key
        for key, row in motion.items()
        if row["out_ms"] == pins.get("end_ms") or row["in_ms"] == pins.get("start_ms")
    )
    batches = []
    for path in sorted(folder.glob("*/*/batch-evidence.json")):
        batch = run.load(path)
        if join_ids.intersection(batch["join_ids"]):
            batches.append(
                dict(batch=batch, images=image_hashes(dict(images=[f["path"] for f in batch["edge_frames"]])))
            )
    report = run.load(folder / "result.json")
    reused = {}
    for key in sorted(join_ids.intersection(report.get("reused_join_ids", []))):
        evidence = report.get("reused_join_evidence", {}).get(key)
        if evidence is None:
            return None
        reused[key] = dict(evidence=evidence, images=image_hashes(dict(images=[f["path"] for f in evidence["frames"]])))
    return dict(motion={key: motion[key] for key in sorted(join_ids) if key in motion}, batches=batches, reused=reused)


def repair_payload(run, iteration, snapshots, group, findings, editable):
    neighbors = {
        (side["owner"], side["start_ms"], side["end_ms"]): side
        for row in findings
        for side in (row["join"]["left"], row["join"]["right"])
    }
    edges = selection_edges((i, pair["plan"], pair["packet"]) for i, pair in snapshots.items())
    return run.planner_payload(
        dict(
            owners={
                f"owner_{index:03}": dict(
                    snapshots[index],
                    packet=neighbor_packet(index, snapshots[index]["packet"], edges),
                    route_policy=iteration.route_policy(snapshots[index]["packet"]["treatment_route"]),
                )
                for index in group
            },
            findings=findings,
            selected_neighbors=list(neighbors.values()),
            editable_ranges_by_owner=editable,
        )
    )


def finish_repair_round(run, iteration, target, state, current):
    from pathlib import Path
    from subtitler.artifact_io import write_json_artifact
    from copy import deepcopy
    from functools import partial
    from subtitler.editorial_context_recovery import request_identity
    from subtitler.editorial_repair_journal import PreparedProposal, RepairRound, bind, owner_pair

    if "repair_journal" not in state:
        raise ValueError(
            "Interrupted semantic repair predates the repair journal; restart the semantic stage from a preserved input"
        )
    path = (target / state["repair_journal"]).resolve(strict=True)
    if not path.is_relative_to(target.resolve()):
        raise ValueError("Semantic repair journal escaped its review workspace")
    journal = RepairRound(run.ROOT, path)
    if journal.state.get("origin") != dict(
        attempt=state["attempt"], selection_binding=state["selection_binding"], review_contract_version=REVIEW_VERSION
    ):
        raise ValueError("Semantic repair journal does not match the recorded round")

    journal.reconcile()
    initial_live = current()
    reviewed = reviewed_splices(run, path.parent, state, initial_live)
    original_bindings = state.get("owner_bindings", journal.state["expected"])
    for step in journal.steps():
        spec = journal.state["groups"][step["group"]]
        if step["kind"] == "selection" and "initial_live" not in spec:
            # Older v2 journals can acquire a baseline for the remaining selections.
            spec["initial_live"] = dict(
                owners={str(i): original_bindings[str(i)] for i in spec["owners"]},
                predecessors={str(i): external_predecessor(initial_live, i) for i in spec["owners"]},
            )

    def prepare(spec):
        group = spec["owners"]
        findings = deepcopy(spec["findings"])
        editable = deepcopy(spec.get("editable_ranges", {}))
        dest = Path(spec["destination"])
        if image_hashes(spec["job"]) != spec["image_hashes"]:
            raise ValueError("Frozen semantic repair images changed")
        live = current()
        neighbors = {index: dict(plan=plan, packet=packet) for index, plan, packet in live}
        bindings = {str(index): bind(neighbors[index]) for index in group}
        predecessors = {str(index): external_predecessor(live, index) for index in group}
        baseline = spec["initial_live"]
        owner_changed = {index for index in group if bindings[str(index)] != baseline["owners"][str(index)]}
        edges = selection_edges(live)
        omissions = {str(index): neighbor_omissions(index, edges) for index in group}
        changed = (
            owner_changed
            or predecessors != baseline["predecessors"]
            or omissions != baseline.get("neighbor_omissions", omissions)
        )
        snapshots = {index: deepcopy(neighbors[index]) for index in group}
        for index in group:
            frozen = spec.get("hydrated", {}).get(str(index))
            if frozen and editable.get(str(index)) != []:
                pair = run.load(dest / f"hydrated-{index:03}.json")
                if bind(pair) != frozen:
                    raise ValueError("Frozen hydrated semantic repair evidence changed")
                if index not in owner_changed:
                    snapshots[index] = pair
            seed_motion_repair_boundaries(snapshots[index]["packet"], index, findings)
            snapshots[index]["packet"].update(cross_owner_semantic_findings=findings, review_scope=spec["review_scope"])
        pins = outer_fence(live, group, findings)
        neighbors.update(snapshots)
        inspect = partial(inspect_large_repair, run.inspect) if spec["large"] else run.inspect
        job = deepcopy(spec["job"])
        if changed:
            for index in group:
                snapshots[index]["packet"]["external_selected_predecessor"] = predecessors[str(index)]
            payload = repair_payload(run, iteration, neighbors, group, findings, editable)
            properties = {f"owner_{index:03}": iteration.schema_for(snapshots[index]["packet"]) for index in group}
            job["schema"] = dict(
                type="object", properties=properties, required=list(properties), additionalProperties=False
            )
            job["prompt"] = job["prompt"].rsplit("\n", 1)[0] + "\n" + json.dumps(payload, ensure_ascii=False)
            dest = dest / ("live-" + request_identity(job))
        if pins:
            job["prompt"] += (
                "\nKeep these exact first and last retained group edges "
                "(source milliseconds) throughout repair: " + json.dumps(pins, sort_keys=True)
            )
            dest = dest / ("fence-" + request_identity(pins)[:16])
        binding = request_identity(
            dict(
                owners=bindings,
                supplied={str(i): bind(p) for i, p in snapshots.items()},
                fence=pins,
                predecessors=predecessors,
                findings=findings,
                review_scope=spec["review_scope"],
                editable=editable,
                job=job,
                image_hashes=spec["image_hashes"],
                large=spec["large"],
            )
        )
        accepted = dest / "accepted-prefetch.json"

        def saved_initial():
            if accepted.exists():
                saved = run.load(accepted)
                if saved["binding"] == binding:
                    return saved["result"]
            return None

        def prefetch():
            saved = saved_initial()
            if saved is not None:
                return saved
            # Partition the inspection cache as well as the request destination.
            # A stale prefetch cannot seed a subsequent serial request with the same prompt.
            return inspect(
                dict(job, operation=job["operation"] + "-prefetch-" + binding), dest / ("prefetch-" + binding)
            )

        def apply(initial):
            spec["outer_fence"] = pins
            if initial is not None:
                write_json_artifact(accepted, dict(binding=binding, result=initial))
            else:
                initial = saved_initial()
            return propose_repair(
                run,
                iteration,
                neighbors,
                group,
                job,
                dest,
                inspect,
                editable,
                reviewed,
                pins,
                initial_result=initial,
                frozen_binding=binding,
                frozen_evidence=lambda: frozen_splice_evidence(run, path.parent, findings, pins),
            )

        return PreparedProposal(binding, prefetch, apply)

    def context(index, pair):
        from . import resolve_context

        group = journal.state["groups"][journal.steps()[0]["group"]]
        options = {}
        if group.get("editable_ranges"):
            options["timing_scope"] = dict(
                original=dict(sections=group["original_sections"][str(index)]),
                ranges=group["editable_ranges"][str(index)],
            )
        with draft_neighbors(resolve_context):
            _, packet, plan = resolve_context.resolve(index, prepared=(pair["packet"], pair["plan"]), **options)
        return dict(packet=packet, plan=plan)

    from contextlib import contextmanager

    @contextmanager
    def draft_neighbors(module):
        previous = getattr(module, "NEIGHBOR_SNAPSHOT", {})
        module.NEIGHBOR_SNAPSHOT = journal.drafts()
        try:
            yield
        finally:
            module.NEIGHBOR_SNAPSHOT = previous

    def delivery(index, pair):
        from . import resolve_context
        from . import review_expressions
        from .boundary_vocals import enrich

        prep_path = path.parent / "delivery-preparation" / f"{index:03}.json"
        binding = bind(pair)
        if prep_path.exists():
            saved = run.load(prep_path)
            if saved["input_binding"] != binding:
                raise ValueError(f"Delivery preparation for owner {index} belongs to another selection")
            prepared = (saved["packet"], pair["plan"])
        else:
            prepared = (enrich(run, pair["packet"], pair["plan"], index, publish=False), pair["plan"])
            write_json_artifact(prep_path, dict(input_binding=binding, packet=prepared[0]))
        # Older journals could already have committed rewritten audits for a
        # read-only neighbor. Only its exact round-input plan can replace them.
        group = journal.state["groups"][journal.steps()[0]["group"]]
        if group.get("editable_ranges", {}).get(str(index)) == []:
            from subtitler.editorial_context_recovery import request_identity

            expected = state["owner_bindings"][str(index)]["plan"]
            if request_identity(prepared[1]) != expected:
                original = run.load(run.ROOT / "local" / f"{index:03}" / "outcome.json")["plan"]
                if request_identity(original) != expected:
                    raise ValueError(f"Original read-only repair plan unavailable for owner {index}")
                prepared = prepared[0], original
        with draft_neighbors(resolve_context):
            packet, plan = review_expressions.main(
                index, delivery_detail=True, prepared=prepared, return_selection=True
            )
        return dict(packet=packet, plan=plan)

    def validate(group, replacements):
        try:
            if group.get("outer_fence"):
                plans = {
                    i: (replacements[i] if i in replacements else owner_pair(run.ROOT, i))["plan"]
                    for i in group["owners"]
                }
                check_outer_fence(plans, group["outer_fence"])
            if group.get("editable_ranges"):
                for index, pair in replacements.items():
                    key = str(index)
                    assert_timing_repair_scope(
                        dict(sections=group["original_sections"][key]), pair["plan"], group["editable_ranges"][key]
                    )
        except ValueError as error:
            from subtitler.editorial_repair_journal import RepairExhausted

            raise RepairExhausted(str(error), attempts=1) from error
        owners = current()
        proposed = overlay_owners(owners, replacements)
        edges = selection_edges(proposed)

        def checked(plan, packet):
            return iteration.checked(plan, packet, packet["treatment_route"], require_ready=True)

        for index, pair in replacements.items():
            pair["packet"] = dict(neighbor_packet(index, pair["packet"], edges))
            pair["packet"]["external_selected_predecessor"] = external_predecessor(proposed, index)
            checked(pair["plan"], pair["packet"])
        revalidate_neighbor_entries(owners, proposed, checked, checked_owners=replacements)

        def review_changed(owners, required):
            dest = Path(group["destination"]) / ("accept-" + selection_binding(owners))
            return _verify_repaired_cross_owner_joins(run, owners, group["owners"], dest, required=required)

        try:
            stage_export_witnesses(owners, replacements, review_changed=review_changed)
        except CandidateRejected as error:
            from subtitler.editorial_repair_journal import RepairExhausted

            raise RepairExhausted(str(error), attempts=1) from error

    journal.execute(None, context, delivery, validate=validate, prepare_proposal=prepare)
    history_path = target / f"contract-{REVIEW_VERSION}" / "round-history.json"
    deferred = {tuple(g["owners"]): g for g in journal.state["groups"] if "deferred_repair" in g}
    if deferred:
        history = run.load(history_path)
        for entry in history:
            group = deferred.get(tuple(entry["owners"]))
            if entry["round"] == state["attempt"] and group:
                entry["deferred_repair"] = group["deferred_repair"]
        write_json_artifact(history_path, history)
    write_json_artifact(
        target / "resume-state.json",
        dict(
            attempt=state["attempt"] + 1,
            phase="auditing",
            selection_binding=selection_binding(current()),
            review_contract_version=REVIEW_VERSION,
            owner_bindings=journal.state["expected"],
        ),
    )


def finish_fades(root, state_path, state):
    from subtitler.artifact_io import write_json_artifact
    from subtitler.editorial_repair_journal import RepairRound, owner_pair

    path = (state_path.parent / state["repair_journal"]).resolve(strict=True)
    if not path.is_relative_to(state_path.parent.resolve()):
        raise ValueError("Semantic fade journal escaped its review workspace")
    journal = RepairRound(root, path)
    if journal.state["cursor"] == 0:
        journal.verify()
        owners = [
            (i, pair["plan"], pair["packet"])
            for key in journal.state["expected"]
            for i in [int(key)]
            for pair in [owner_pair(root, i)]
        ]
        owners.sort(key=lambda row: row[0])
        replacements = journal.drafts()
        reviews = {
            (tuple(f["export_review"]["owners"]), (f["out_ms"], f["in_ms"])): f for f in journal.state["fade_reviews"]
        }
        stage_export_witnesses(owners, replacements, reviews=reviews)
        journal.stage(replacements, next_cursor=1)
    journal.reconcile()
    write_json_artifact(state_path, dict(state["after"], owner_bindings=journal.state["expected"]))


def main(run, iteration):
    from subtitler.editorial_thought_context import validate_thoughts

    speech = run.load(run.ROOT / "audio/planner-evidence.json")
    thoughts = validate_thoughts(run.load(run.ROOT / "meaning/validated.json"), speech["semantic_speech"])
    target = run.ROOT / "semantic-handoffs"

    def current():
        return [
            (int(p.parent.name), run.load(p), run.load(p.with_name("packet.json")))
            for p in sorted(run.ROOT.glob("local/*/validated.json"))
        ]

    from subtitler.artifact_io import write_json_artifact
    from subtitler.editorial_repair_journal import JOURNAL_VERSION, RepairRound, bind

    state_path = target / "resume-state.json"
    if state_path.exists():
        state = run.load(state_path)
        if state.get("phase") == "fading":
            finish_fades(run.ROOT, state_path, state)
        if state.get("phase") == "repairing":
            finish_repair_round(run, iteration, target, state, current)
    # Refine measured departures before binding the assembled audit.
    from .black_boundary_refinement import apply as place_black

    for index, plan, packet in current() if not state_path.exists() else []:
        material, refined, findings = place_black(
            run,
            packet,
            plan,
            target / "black-placement" / f"{index:03}",
            lambda value, evidence: iteration.checked(value, evidence, evidence["treatment_route"], require_ready=True),
        )
        if any(f["status"] == "adjusted" for f in findings):
            from .review_expressions import verify_selection

            material, refined = verify_selection(material, refined, target / "black-placement" / f"{index:03}")
            run.save(run.ROOT / "local" / f"{index:03}" / "packet.json", material)
            run.save(run.ROOT / "local" / f"{index:03}" / "validated.json", refined)
    if (target / "complete.json").exists():
        saved = run.load(target / "complete.json")
        if saved.get("review_contract_version") == REVIEW_VERSION and saved.get(
            "selection_binding"
        ) == selection_binding(current()):
            return saved
    from subtitler.editorial_review_resume import start_round

    first_round = start_round(target, selection_binding(current()))
    for attempt in range(first_round, 3):
        owners = current()
        review_state = dict(
            attempt=attempt,
            selection_binding=selection_binding(owners),
            review_contract_version=REVIEW_VERSION,
            phase="auditing",
            owner_bindings={str(i): bind(dict(packet=p, plan=v)) for i, v, p in owners},
        )
        write_json_artifact(state_path, review_state)
        review_scope = scope_contract(owners, run.DURATION)
        joins = selected_joins(owners, speech, thoughts, duration=run.DURATION)
        if not joins:
            result = dict(
                disposition="not_applicable",
                reason="no discontinuous or treatment-changing joins",
                selection_binding=selection_binding(owners),
                review_contract_version=REVIEW_VERSION,
            )
            run.save(target / "complete.json", result)
            return result
        # Candidate changes get distinct request caches, including after a resumed repair.
        folder = (
            target / f"contract-{REVIEW_VERSION}" / ("selection-" + selection_binding(owners)[:16]) / f"round-{attempt}"
        )
        motion_cache = target / f"assembled-motion-cache-v{REVIEW_VERSION}"
        from subtitler.editorial_assembled_join_review import inspect as inspect_assembled

        inspect_assembled(run, owners, joins, folder / "assembled-motion", cache_root=motion_cache)
        updated_plans, applied_fades = apply_cross_owner_transitions(owners, joins)
        if updated_plans:
            from copy import deepcopy

            replacements = {}
            packets_by_owner = {i: deepcopy(packet) for i, _, packet in owners}
            for owner_index, updated_plan in updated_plans.items():
                packet = packets_by_owner[owner_index]
                packet["external_selected_predecessor"] = external_predecessor(owners, owner_index)
                checked_plan = (
                    run.validate_local_plan(updated_plan, packet)
                    if hasattr(run, "validate_local_plan")
                    else iteration.checked(updated_plan, packet, packet["treatment_route"], require_ready=True)
                )
                replacements[owner_index] = dict(packet=packet, plan=checked_plan)
            after = [
                (i, replacements[i]["plan"], replacements[i]["packet"]) if i in replacements else (i, v, p)
                for i, v, p in owners
            ]
            after_state = dict(
                review_state,
                selection_binding=selection_binding(after),
                owner_bindings={str(i): bind(dict(packet=p, plan=v)) for i, v, p in after},
            )
            journal_path = folder / "fade-journal.json"
            applied_ids = {entry["join_id"] for entry in applied_fades}
            write_json_artifact(
                journal_path,
                dict(
                    version=JOURNAL_VERSION,
                    expected=review_state["owner_bindings"],
                    cursor=0,
                    pending={},
                    draft={str(i): pair for i, pair in replacements.items()},
                    fade_reviews=[j["assembled_motion_finding"] for j in joins if j["id"] in applied_ids],
                ),
            )
            folder = (
                target
                / f"contract-{REVIEW_VERSION}"
                / ("selection-" + selection_binding(after)[:16])
                / f"round-{attempt}"
            )
            write_json_artifact(folder / "cross-owner-transitions.json", dict(applied=applied_fades))
            pending = dict(
                review_state, phase="fading", repair_journal=str(journal_path.relative_to(target)), after=after_state
            )
            write_json_artifact(state_path, pending)
            finish_fades(run.ROOT, state_path, pending)
            review_state = run.load(state_path)
            owners = current()
            joins = selected_joins(owners, speech, thoughts, duration=run.DURATION)
            inspect_assembled(run, owners, joins, folder / "assembled-motion", cache_root=motion_cache)
        history_path = target / f"contract-{REVIEW_VERSION}" / "round-history.json"
        prior_history = run.load(history_path) if history_path.exists() else []
        if prior_history:
            for join in joins:
                join_owners = {int(join["left"]["owner"]), int(join["right"]["owner"])}
                matched = [entry for entry in prior_history if set(entry.get("owners", [])) & join_owners]
                if matched:
                    join["prior_round_findings"] = [
                        {k: v for k, v in entry.items() if k not in ("deferred_repair", "deferred_findings")}
                        for entry in matched[-3:]
                    ]

        def audit_batch(item, *, confirmed=False, context_round=None, prior_findings=None):
            batch_index, batch = item
            batch_prior = None
            if prior_findings:
                ids = {j["id"] for j in batch}
                batch_prior = [e for e in prior_findings if e["join_id"] in ids]
            return inspect_batch(
                run,
                speech,
                batch,
                folder,
                batch_index,
                review_scope,
                confirmed=confirmed,
                context_round=context_round,
                prior_findings=batch_prior,
            )

        cached_advisories = []
        reused_evidence = {}
        pending = [
            j
            for j in joins
            if not reuse_clear_join(
                run, speech, j, review_scope, target, advisories=cached_advisories, evidence=reused_evidence
            )
        ]
        reused_ids = sorted({j["id"] for j in joins} - {j["id"] for j in pending})
        batches = [pending[i : i + 8] for i in range(0, len(pending), 8)]
        last_visual = next(
            (entry["visual_by_splice"] for entry in reversed(prior_history) if "visual_by_splice" in entry), {}
        )
        prior_visual = [dict(issue, join_id=j["id"]) for j in pending for issue in last_visual.get(j["join_key"], [])]
        for join in pending:
            motion = join.get("assembled_motion_finding", {})
            onset_dimensions = onset_repair_dimensions(motion)
            for dimension, interrupted, description in [
                ("visual_departure", motion.get("departure_phase") == "interrupted_action", "departure_ja"),
                ("visual_arrival", motion.get("arrival_status") == "absent", "arrival_ja"),
            ]:
                onset = dimension in onset_dimensions
                if (interrupted or onset) and not any(
                    r["join_id"] == join["id"] and r["defect_dimension"] == dimension for r in prior_visual
                ):
                    prior_visual.append(
                        dict(
                            join_id=join["id"],
                            out_ms=round(join["left"]["end_ms"]),
                            in_ms=round(join["right"]["start_ms"]),
                            category="join_quality",
                            severity="advisory",
                            defect_dimension=dimension,
                            description_ja=(
                                motion["paired_onsets"]["comparison_ja"]
                                if onset else motion.get(description) or motion.get("reason_ja", "")
                            ),
                        )
                    )
        with ThreadPoolExecutor(max_workers=SOL_WORKERS) as pool:
            audits = list(pool.map(lambda item: audit_batch(item, prior_findings=prior_visual), enumerate(batches)))
        value = dict(issues=[issue for result, _ in audits for issue in result["issues"]])
        context_requests = [r for result, _ in audits for r in result.get("context_requests", [])]
        frames = list({f["source_ms"]: f for _, edge_frames in audits for f in edge_frames}.values())
        frame_by_time = {f["source_ms"]: f for f in frames}
        flagged_ids = {row["join_id"] for row in value["issues"] + context_requests}
        for join in pending:
            if join["id"] not in flagged_ids:
                save_clear_join(run, speech, join, review_scope, target, frame_by_time, [])
        run.save(folder / "initial-result.json", value)
        run.save(folder / "semantic-reuse.json", dict(reviewed=len(pending), reused=len(joins) - len(pending)))
        lookup = {j["id"]: j for j in joins}
        if value["issues"]:
            from . import semantic_join_audio

            initial_issues = list(value["issues"])
            flagged = [lookup[key] for key in dict.fromkeys(e["join_id"] for e in initial_issues)]
            audio_ids = {e["join_id"] for e in initial_issues if e["category"] != "join_quality"}

            def attach_audio(audio_joins):
                rows = semantic_join_audio.inspect_wave(
                    run, [(join, folder / "actual-audio" / join["id"]) for join in audio_joins]
                )
                for join, evidence in zip(audio_joins, rows, strict=True):
                    join["actual_selected_audio"] = evidence

            attach_audio([join for join in flagged if join["id"] in audio_ids])
            awaiting_context = {
                r["join_id"] for r in context_requests if material_motion_dimensions(lookup.get(r["join_id"], {}))
            }
            flagged = [join for join in flagged if join["id"] not in awaiting_context]
            with ThreadPoolExecutor(max_workers=SOL_WORKERS) as pool:
                confirmed = list(
                    pool.map(
                        lambda item: audit_batch(item, confirmed=True, prior_findings=initial_issues),
                        [(i, flagged[i : i + 4]) for i in range(0, len(flagged), 4)],
                    )
                )
            value = dict(
                issues=[issue for issue in initial_issues if issue["join_id"] in awaiting_context]
                + [issue for result, _ in confirmed for issue in result["issues"]]
            )
            context_requests = [r for r in context_requests if r["join_id"] not in {j["id"] for j in flagged}] + [
                r for result, _ in confirmed for r in result.get("context_requests", [])
            ]
            # Guard against confirmation upgrading a join_quality finding into a semantic
            # category without having inspected actual_selected_audio first.
            upgraded_ids = [
                key
                for key in dict.fromkeys(e["join_id"] for e in value["issues"])
                if any(e["join_id"] == key and e["category"] != "join_quality" for e in value["issues"])
                and "actual_selected_audio" not in lookup[key]
            ]
            if upgraded_ids:
                upgraded_joins = [lookup[key] for key in upgraded_ids]
                attach_audio(upgraded_joins)
                upgraded_prior = [e for e in value["issues"] if e["join_id"] in set(upgraded_ids)]
                rechecked = [
                    inspect_batch(
                        run,
                        speech,
                        upgraded_joins[i : i + 4],
                        folder,
                        100 + i,
                        review_scope,
                        confirmed=True,
                        prior_findings=upgraded_prior,
                    )
                    for i in range(0, len(upgraded_joins), 4)
                ]
                value["issues"] = [e for e in value["issues"] if e["join_id"] not in set(upgraded_ids)] + [
                    e for result, _ in rechecked for e in result["issues"]
                ]
                context_requests = [r for r in context_requests if r["join_id"] not in set(upgraded_ids)] + [
                    r for result, _ in rechecked for r in result.get("context_requests", [])
                ]
        for context_round in range(2):
            if not context_requests:
                break
            from . import review_requested_context

            review_requested_context.collect(run, context_requests, lookup, folder / "requested-evidence")
            requested_ids = list(dict.fromkeys(r["join_id"] for r in context_requests))
            requested_joins = [lookup[key] for key in requested_ids]
            augmented = [
                audit_batch(
                    (i, requested_joins[i : i + 4]), context_round=context_round, prior_findings=value["issues"]
                )
                for i in range(0, len(requested_joins), 4)
            ]
            value["issues"] = [e for e in value["issues"] if e["join_id"] not in requested_ids] + [
                e for result, _ in augmented for e in result["issues"]
            ]
            context_requests = [r for result, _ in augmented for r in result.get("context_requests", [])]
            frames = list({f["source_ms"]: f for f in frames + [f for _, rows in augmented for f in rows]}.values())
            frame_by_time = {f["source_ms"]: f for f in frames}
        value["issues"].extend(cached_advisories)
        value["issues"].extend(opening_audit_issues(owners, joins))
        blocking_issues = [e for e in value["issues"] if e.get("severity", "blocking") == "blocking"]
        advisory_issues = [e for e in value["issues"] if e.get("severity") == "advisory"]
        # Cache finally cleared joins (including those dismissed after audio or context
        # inspection) under their base neighborhood evidence so unchanged joins do not re-roll.
        unresolved_ids = {row["join_id"] for row in blocking_issues + context_requests}
        for join in pending:
            if join["id"] not in unresolved_ids and join["id"] in flagged_ids:
                save_clear_join(run, speech, join, review_scope, target, frame_by_time, advisory_issues)
        run.save(
            folder / "result.json",
            dict(
                issues=value["issues"],
                blocking_issues=blocking_issues,
                reused_join_ids=reused_ids,
                advisory_issues=advisory_issues,
                context_requests=context_requests,
                reused_join_evidence=reused_evidence,
            ),
        )
        if context_requests:
            run.save(
                target / "unresolved-context-request.json", dict(requests=context_requests, review_scope=review_scope)
            )
            raise ValueError(
                "Review context remains unresolved after two bounded source inspections; see unresolved-context-request.json"
            )
        if not blocking_issues:
            result = dict(
                disposition="completed",
                joins=len(joins),
                repair_rounds=attempt,
                advisory_issues=advisory_issues,
                selection_binding=selection_binding(owners),
                review_contract_version=REVIEW_VERSION,
            )
            run.save(target / "complete.json", result)
            return result
        if attempt == 2:
            if all(e.get("category") == "join_quality" for e in blocking_issues):
                result = dict(
                    disposition="completed_with_advisories",
                    joins=len(joins),
                    repair_rounds=attempt,
                    advisory_issues=advisory_issues + blocking_issues,
                    selection_binding=selection_binding(owners),
                    review_contract_version=REVIEW_VERSION,
                )
                run.save(target / "complete.json", result)
                return result
            raise ValueError(
                "Semantic joins remain materially unresolved after two evidence-based repairs; see preserved audit"
            )
        base_snapshots = {i: dict(plan=plan, packet=packet) for i, plan, packet in owners}

        def repair_spec(group):
            from copy import deepcopy

            snapshots = {i: dict(plan=plan, packet=deepcopy(packet)) for i, plan, packet in owners}
            relevant = [
                dict(issue=e, join=lookup[e["join_id"]])
                for e in blocking_issues
                if any(
                    str(index) in [lookup[e["join_id"]]["left"]["owner"], lookup[e["join_id"]]["right"]["owner"]]
                    for index in group
                )
            ]
            editable = {
                str(i): ranges
                for i, ranges in timing_repair_ranges(relevant, [row for row in owners if row[0] in group]).items()
            }
            hydrated = {}
            for index in group:
                if snapshots[index]["packet"].get("macro_thin") and editable.get(str(index)) != []:
                    item = iteration.hydrate_omitted_owner(
                        index, snapshots[index], folder=folder / "hydration" / f"{index:03}"
                    )
                    hydrated[index] = snapshots[index] = dict(plan=item["draft"], packet=item["packet"])
                seed_motion_repair_boundaries(snapshots[index]["packet"], index, relevant)
            properties = {f"owner_{index:03}": iteration.schema_for(snapshots[index]["packet"]) for index in group}
            joint_schema = dict(
                type="object", properties=properties, required=list(properties), additionalProperties=False
            )
            for index in group:
                snapshots[index]["packet"].update(cross_owner_semantic_findings=relevant, review_scope=review_scope)
            relevant_ids = {row["issue"]["join_id"] for row in relevant}
            visual_frames = repair_visual_frames(
                snapshots,
                group,
                [
                    f
                    for f in frames
                    if any(
                        abs(f["source_ms"] - lookup[e["join_id"]][side]["end_ms" if side == "left" else "start_ms"])
                        < 7000
                        for e in blocking_issues
                        if e["join_id"] in relevant_ids
                        for side in ["left", "right"]
                    )
                ],
            )
            repair_job = dict(
                operation=f"joint-semantic-repair-{attempt}-" + "-".join(map(str, group)),
                model="gpt-6.1-terra",
                reasoning_effort="medium",
                images=[f["path"] for f in visual_frames],
                schema=joint_schema,
                compact_image_labels=True,
                prompt=run.planning_prompt()
                + "\n"
                + iteration.POLICY
                + "\nFix these neighboring owners TOGETHER, with coordinated complete meanings. All returned owners "
                "will be applied together. Do not preserve an opening in one and omit its completion in the other. "
                "Explicitly weigh supplied performance_expression_native_evidence and vocal observations "
                "alongside these continuity findings. A distinctive performance may earn runtime, but "
                "its selected setup and resolution must remain coherent. Your repaired decision is also "
                "the delivery-aware selection for this known evidence; explain that tradeoff in its reasons. "
                "Preserve unrelated acceptable selections and each fixed ownership, but reconsider the "
                "value and unresolved expectations of passages whose neighbors change. Compare coherent "
                "omission of a retained passage with restoring a worthwhile resolution; do not limit "
                "repair to shifting endpoints or extending movement. Prefer a "
                "self-contained ending/entry. Keep or narrate the whole meaningful original thought, or omit its opening "
                "as well; do not end on a dependent fragment. A short original reset cue can establish the new attempt "
                "without administrative waiting. Your unit ownership remains fixed. If a necessary cut needs unavailable "
                "lexical/visual evidence, return a bounded missing_context request instead of inventing it.\n"
                + (
                    "When repairing paired_onsets, prefer the motion review's preferred_pair if both endpoints "
                    "preserve speech and the selected beat. Treat the pair as one splice when changing both sides.\n"
                    if any(onset_repair_dimensions(r["join"].get("assembled_motion_finding") or {}) for r in relevant)
                    else ""
                )
                + (
                    "This is a join-quality repair. Change presentation only inside editable_ranges_by_owner. "
                    "All other footage remains available as read-only context.\n"
                    if editable
                    else ""
                )
                + json.dumps(repair_payload(run, iteration, snapshots, group, relevant, editable), ensure_ascii=False),
            )
            repair_job = fit_repair_images(
                repair_job, visual_frames, relevant, [snapshots[i]["packet"]["scope_ms"] for i in group]
            )
            from subtitler.editorial_context_recovery import request_identity

            dest = folder / ("owners-" + "-".join(map(str, group))) / ("request-" + request_identity(repair_job))
            from subtitler.editorial_repair_journal import bind

            for index, pair in hydrated.items():
                run.save(dest / f"hydrated-{index:03}.json", pair)
            edges = selection_edges(owners)
            initial_live = dict(
                owners={str(i): bind(base_snapshots[i]) for i in group},
                predecessors={str(i): external_predecessor(owners, i) for i in group},
                neighbor_omissions={str(i): neighbor_omissions(i, edges) for i in group},
            )
            return dict(
                initial_live=initial_live,
                hydrated={str(i): bind(pair) for i, pair in hydrated.items()},
                owners=group,
                job=repair_job,
                destination=str(dest),
                findings=relevant,
                review_scope=review_scope,
                editable_ranges=editable,
                original_sections={key: snapshots[int(key)]["plan"]["sections"] for key in editable},
                large=len(visual_frames) > REPAIR_IMAGE_LIMIT,
                image_hashes=image_hashes(repair_job),
            )

        groups = [repair_spec(group) for group in repair_components(blocking_issues, lookup, owners)]
        visual_by_splice = {}
        for issue in value["issues"]:
            if issue["defect_dimension"].startswith("visual_") and not issue.get("opening_audit_contract"):
                visual_by_splice.setdefault(lookup[issue["join_id"]]["join_key"], []).append(issue)
        prior_history.append(dict(round=attempt, owners=[], visual_by_splice=visual_by_splice))
        write_json_artifact(
            history_path,
            prior_history
            + [
                dict(
                    round=attempt,
                    owners=spec["owners"],
                    issues=[
                        dict(
                            join_key=row["join"].get("join_key"),
                            out_ms=row["issue"].get("out_ms"),
                            in_ms=row["issue"].get("in_ms"),
                            category=row["issue"]["category"],
                            description_ja=row["issue"]["description_ja"],
                        )
                        for row in spec["findings"]
                    ],
                )
                for spec in groups
            ],
        )
        journal = folder / "repair-journal.json"
        origin = {key: review_state[key] for key in ("attempt", "selection_binding", "review_contract_version")}
        RepairRound.create(run.ROOT, journal, base_snapshots, groups, origin=origin)
        state = dict(review_state, phase="repairing", repair_journal=str(journal.relative_to(target)))
        write_json_artifact(state_path, state)
        finish_repair_round(run, iteration, target, state, current)
    raise AssertionError("Unreachable semantic handoff state")


def verify_export_joins(run, owner, packet, plan):
    """Check the owner's local departure certificates before the whole-source audit."""
    from subtitler.editorial_boundary_compile import assert_current_joins

    assert_current_joins(packet, plan, required=True)


def reconcile_fixed_entries(run, iteration, completed):
    """Undo only documented automatic fades on fixed scenes; repeat the same bound audit round."""
    from copy import deepcopy
    from subtitler.artifact_io import write_json_artifact
    from subtitler.editorial_repair_journal import bind

    target = run.ROOT / "semantic-handoffs"
    state_path = target / "resume-state.json"
    binding = completed.get("selection_binding")
    if not binding or not state_path.exists():
        return False
    journal = target / "fixed-cutscene-entries" / (binding + ".json")
    if journal.exists():
        change = run.load(journal)
    else:
        applied = {
            (a["owner"], a["in_ms"], a["duration_frames"])
            for path in target.glob(f"contract-{REVIEW_VERSION}/selection-*/round-*/cross-owner-transitions.json")
            for a in run.load(path)["applied"]
        }
        if not applied:
            return False
        owners = [
            (int(p.parent.name), run.load(p), run.load(p.with_name("packet.json")))
            for p in sorted(run.ROOT.glob("local/*/validated.json"))
        ]
        before_state = run.load(state_path)
        after_state = deepcopy(before_state)
        edits = {}
        after = []
        for index, plan, packet in owners:
            if packet["treatment_route"]["route"] == "cutscene" and len(plan["sections"]) == 1:
                (row,) = plan["sections"]
                if (
                    row["treatment"] == "keep"
                    and row["transition"] == "crossfade"
                    and (index, row["start_ms"], row["duration_frames"]) in applied
                ):
                    fixed = deepcopy(plan)
                    fixed["sections"][0].update(transition="hard", duration_frames=0)
                    fixed = iteration.checked(fixed, packet, packet["treatment_route"], require_ready=True)
                    edits[str(index)] = dict(before=plan, after=fixed)
                    after_state["owner_bindings"][str(index)] = bind(dict(packet=packet, plan=fixed))
                    plan = fixed
            after.append((index, plan, packet))
        if not edits:
            return False
        if not (
            selection_binding(owners) == binding == before_state["selection_binding"]
            and before_state["review_contract_version"] == REVIEW_VERSION
            and before_state["phase"] == "auditing"
            and completed == run.load(target / "complete.json")
        ):
            raise ValueError("Fixed-cutscene correction requires the exact completed review")
        after_state["selection_binding"] = selection_binding(after)
        change = dict(edits=edits, before=before_state, after=after_state, previous_review=completed)
        write_json_artifact(journal, change)
    if run.load(state_path) not in (change["before"], change["after"]):
        raise ValueError("Fixed-cutscene review state changed outside its recorded correction")
    for identity, edit in change["edits"].items():
        path = run.ROOT / "local" / f"{int(identity):03}" / "validated.json"
        current = run.load(path)
        if current not in (edit["before"], edit["after"]):
            raise ValueError("Fixed-cutscene selection changed outside its recorded correction")
        if current != edit["after"]:
            write_json_artifact(path, edit["after"])
    write_json_artifact(state_path, change["after"])
    return True
