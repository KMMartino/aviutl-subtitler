"""Add a bounded number of safe endpoint choices with actual source frames."""

from concurrent.futures import ThreadPoolExecutor
from subtitler.editorial_cut_benefit import refinement_points
from subtitler.game_dialogue_evidence import assert_game_dialogue_boundary, cut_safe_dialogue_guards


def splits_dialogue(t, guards):
    try:
        assert_game_dialogue_boundary(t, guards)
    except ValueError:
        return True
    return False


def enrich(run, packet):
    points = refinement_points(packet)
    from .gameplay_cues import collect

    packet["gameplay_audio_cues"] = collect(run, packet)
    known_times = {r["source_ms"] for r in packet["boundaries"]}
    dialogue = cut_safe_dialogue_guards(packet)
    points = sorted(
        set(
            points
            + [
                r["source_ms"]
                for r in packet["gameplay_audio_cues"]["candidates"]
                if not splits_dialogue(r["source_ms"], dialogue)
                and min(abs(r["source_ms"] - t) for t in known_times) >= 250
            ]
        )
    )
    with ThreadPoolExecutor(max_workers=2) as pool:
        frames = list(pool.map(lambda t: run.frame(t, prefix="boundary-detail-frames"), points))
    known = {f["id"] for f in packet["frames"]}
    for frame in frames:
        t = frame["source_ms"]
        packet["boundaries"].append(dict(id=f"refined-edge-{t}", source_ms=t))
        if frame["id"] not in known:
            packet["frames"].append(frame)
            packet["evidence"].append(dict(id=frame["id"], kind="native_frame", start_ms=t, end_ms=t + 1))
            known.add(frame["id"])
    packet["boundaries"].sort(key=lambda r: r["source_ms"])
    packet["frames"].sort(key=lambda r: (r["source_ms"], r["id"]))
    packet["boundary_refinement"] = dict(
        points_ms=points,
        basis="bounded voice/guard endpoints and separate gameplay-energy candidates; not automatic cuts",
    )
    return packet


def refine_motion(
    run,
    packet,
    plan,
    folder,
    *,
    radius_ms=6000,
    step_ms=125,
    viewer_feedback=None,
    model="gpt-6-luna",
    reasoning_effort="high",
    departures=None,
    fallback=True,
    certify_options=False,
    compiler_eligible_only=None,
):
    """Discover supported departures before binding a fresh planner schema.

    The copied packet gains at most eight choices per join; the dense catalog and
    model evidence remain in the audit folder. No edit is applied and no unresolved
    pose is promoted. Callers must bind BOTH schema and validator to the result.
    """
    from copy import deepcopy
    import math
    from pathlib import Path
    from .join_assessment import assess
    from subtitler.exo import time_to_frame

    if packet["source_id"] != run.SID or plan.get("source_id", run.SID) != run.SID:
        raise ValueError("Motion refinement belongs to another source")
    if step_ms != 125 or not 0 < radius_ms <= 6000:
        raise ValueError("Motion discovery requires 125ms sampling within six seconds")
    retained = [s for s in plan["sections"] if s["treatment"] != "remove"]
    pairs = [(left, right) for left, right in zip(retained, retained[1:]) if left["end_ms"] != right["start_ms"]]
    if departures is not None:
        available = {(left["end_ms"], right["start_ms"]) for left, right in pairs}
        if not set(departures) <= available:
            raise ValueError("Motion targets are not actual proposed joins")
        pairs = [(left, right) for left, right in pairs if (left["end_ms"], right["start_ms"]) in departures]
    if len(pairs) > 4:
        raise ValueError("Motion discovery is bounded to four joins per fresh conversation")
    result = deepcopy(packet)
    findings = []
    folder = Path(folder)
    rate = packet.get("export_rate", 60)
    guards = packet.get("voice_cut_envelopes", packet.get("protected_audio", [])) + packet.get(
        "protected_visual_transitions", []
    )
    dialogue = cut_safe_dialogue_guards(packet)
    lo, hi = packet["scope_ms"]
    strict_compiler = bool(certify_options) if compiler_eligible_only is None else bool(compiler_eligible_only)
    evidence_by_id = {e["id"]: e for e in packet.get("evidence", [])}
    compiler_guards = (
        (guards + packet.get("protected_game_dialogue", []) + packet.get("semantic_speech", []))
        if strict_compiler
        else []
    )
    keep_ledger_refs: set[str] = set()
    omit_ledger_refs: set[str] = set()
    if strict_compiler:
        for row in plan.get("unit_ledger", []):
            sel = row.get("selection")
            if sel == "keep_setup_and_outcome":
                keep_ledger_refs.update(row.get("setup_ids", []) + row.get("outcome_ids", []))
            elif sel == "omit_setup_and_outcome":
                omit_ledger_refs.update(row.get("setup_ids", []) + row.get("outcome_ids", []))
            elif sel == "outcome_only":
                omit_ledger_refs.update(row.get("setup_ids", []))
    for index, (left, right) in enumerate(pairs):
        search = deepcopy(packet)
        out_ms, in_ms = left["end_ms"], right["start_ms"]
        keep_refs = set(left.get("evidence_ids", [])) | keep_ledger_refs

        def _compiler_eligible(t):
            if not strict_compiler or left["treatment"] != "keep" or right["treatment"] != "keep":
                return True
            if in_ms - t < (in_ms - out_ms) / 2:
                return False
            span_lo, span_hi = sorted((t, out_ms))
            if any(g["start_ms"] < span_hi and g["end_ms"] > span_lo for g in compiler_guards):
                return False
            if t < out_ms and any(
                evidence_by_id[r]["start_ms"] < span_hi and evidence_by_id[r]["end_ms"] > span_lo
                for r in keep_refs
                if r in evidence_by_id
            ):
                return False
            if t > out_ms and any(
                evidence_by_id[r]["start_ms"] < span_hi and evidence_by_id[r]["end_ms"] > span_lo
                for r in omit_ledger_refs
                if r in evidence_by_id
            ):
                return False
            return True

        known = {
            b["source_ms"]: b
            for b in search["boundaries"]
            if b["source_ms"] == out_ms
            or (_compiler_eligible(b["source_ms"]) and not splits_dialogue(b["source_ms"], dialogue))
        }
        known_frames = {time_to_frame(ms / 1000, rate) for ms in known}
        known_frames.add(time_to_frame(out_ms / 1000, rate))
        center = round(out_ms)
        times = {
            math.ceil(math.ceil(t * rate / 1000) * 1000 / rate)
            for t in range(center - radius_ms, center + radius_ms + 1, step_ms)
        }
        for t in sorted(times):
            if not max(lo, left["start_ms"]) < t < min(hi, right["start_ms"]):
                continue
            if splits_dialogue(t, dialogue) or any(g["start_ms"] < t < g["end_ms"] for g in guards):
                continue
            if not _compiler_eligible(t):
                continue
            frame_num = time_to_frame(t / 1000, rate)
            if t not in known and frame_num not in known_frames:
                known[t] = dict(id=f"motion-edge-{t}", source_ms=t)
                known_frames.add(frame_num)
        search["boundaries"] = sorted(known.values(), key=lambda b: b["source_ms"])
        target = folder / f"join-{index:02}"
        run.save(target / "candidate-packet.json", search)
        rows = assess(
            run,
            dict(plan, sections=[left, right]),
            search,
            target,
            motion_step_ms=step_ms,
            search_radius_ms=radius_ms,
            candidates_per_side=100,
            selection_limit=8,
            viewer_feedback=viewer_feedback,
            model=model,
            reasoning_effort=reasoning_effort,
            certify_options=certify_options,
        )
        row = dict(rows[0], join_id=f"join-{index}")
        supported = [o for o in row["boundary_options"] if o["phase"] in ("resolved_beat", "before_action")]
        attempts = [
            dict(
                model=model, reasoning_effort=reasoning_effort, supported_count=len(supported), audit_folder=str(target)
            )
        ]
        if not supported and model == "gpt-6-luna" and fallback:
            # Rare seeded corrective search only: retry the identical evidence
            # once with the authorized stronger perception profile. No widening.
            fallback = target / "terra-fallback"
            rows = assess(
                run,
                dict(plan, sections=[left, right]),
                search,
                fallback,
                motion_step_ms=step_ms,
                search_radius_ms=radius_ms,
                candidates_per_side=100,
                selection_limit=8,
                certify_options=certify_options,
                viewer_feedback=viewer_feedback,
                model="gpt-6.1-terra",
                reasoning_effort="medium",
            )
            row = dict(rows[0], join_id=f"join-{index}")
            supported = [o for o in row["boundary_options"] if o["phase"] in ("resolved_beat", "before_action")]
            attempts.append(
                dict(
                    model="gpt-6.1-terra",
                    reasoning_effort="medium",
                    supported_count=len(supported),
                    audit_folder=str(fallback),
                )
            )
        row["assessment_attempts"] = attempts
        row["supported_options"] = supported
        findings.append(row)
        existing_times = {b["source_ms"] for b in result["boundaries"]}
        existing_frames = {f["id"] for f in result["frames"]}
        for option in supported:
            t = option["source_ms"]
            if t not in existing_times:
                result["boundaries"].append(known[t])
                existing_times.add(t)
            frame = run.frame(t, prefix="boundary-detail-frames")
            if frame["id"] not in existing_frames:
                result["frames"].append(frame)
                result["evidence"].append(dict(id=frame["id"], kind="native_frame", start_ms=t, end_ms=t + 1))
                existing_frames.add(frame["id"])
    result["boundaries"].sort(key=lambda b: b["source_ms"])
    result["frames"].sort(key=lambda f: (f["source_ms"], f["id"]))
    result.setdefault("boundary_refinement", dict(points_ms=[], basis="source motion discovery"))
    result["motion_boundary_refinement"] = dict(
        source_id=packet["source_id"],
        sampling_ms=step_ms,
        radius_ms=radius_ms,
        status="supported_options" if any(r["supported_options"] for r in findings) else "unresolved",
        findings=findings,
        viewer_feedback=viewer_feedback,
        instruction="Choose omission content separately from precise placement. Alternatives are advisory; "
        "bind a fresh schema and validator to this packet. No action completion was assumed.",
    )
    run.save(folder / "enriched-packet.json", result)
    return result


def outer_pairs(packet, plan, finding, source, rejected=(), *, hint_report=None):
    """Rank both outer sides before sampling any frames."""
    from itertools import product
    from subtitler.editorial_boundary_compile import gap_span
    from subtitler.editorial_local_plan import linked_thoughts, thought_split_at
    from subtitler.editorial_voice_cut_margin import permits_incidental_tail_cut
    from subtitler.exo import time_to_frame

    out, entry = finding["out_ms"], finding["in_ms"]
    left_i, right_i = gap_span(plan, (out, entry))
    left, right = plan["sections"][left_i], plan["sections"][right_i]
    rate = packet.get("export_rate", 60)

    def frame(t):
        return time_to_frame(t / 1000, rate)

    times = sorted(set(b["source_ms"] for b in packet["boundaries"]))
    thoughts = linked_thoughts(packet, source)
    dialogue = cut_safe_dialogue_guards(packet)

    def neighbors(point, departure):
        voices = packet.get("voice_cut_envelopes", packet.get("protected_audio", []))
        from subtitler.transition_evidence import assert_transition_boundary

        def protected(t):
            try:
                assert_game_dialogue_boundary(t, dialogue)
                assert_transition_boundary(t, packet.get("protected_visual_transitions", []))
            except ValueError:
                return True
            return False

        legal = [
            t
            for t in times
            if frame(left["start_ms"]) < frame(t) < frame(right["end_ms"])
            and (frame(t) < frame(entry) if departure else frame(t) > frame(out))
            and frame(t) != frame(point)
            and not thought_split_at(packet, t, source)
            and not any(
                v["start_ms"] < t < v["end_ms"] and not (departure and permits_incidental_tail_cut(v, t, packet))
                for v in voices
            )
            and not protected(t)
        ]
        relevant = [r for r in thoughts if r["resolved"] and r["start_ms"] <= point]
        anchors = []
        if relevant:
            rows = max(relevant, key=lambda r: r["end_ms"])["voices"]
            before = [t for t in legal if t <= min(v["start_ms"] for v in rows)]
            after = [t for t in legal if t >= max(v["end_ms"] for v in rows)]
            anchors.extend(before[-1:] + after[:1])
        below, above = [t for t in legal if t < point], [t for t in legal if t > point]
        events = packet.get("event_context", {}).get("events", [])
        for side, points in ((1, above), (-1, below[::-1])):
            event_edges = [e[k] for e in events for k in ("start_ms", "end_ms") if (e[k] - point) * side > 0]
            if points and event_edges:
                edge = min(event_edges, key=lambda t: abs(t - point))
                anchors.append(min(points, key=lambda t: abs(t - edge)))
        return list(dict.fromkeys(anchors + above[:1] + below[-1:] + sorted(legal, key=lambda t: abs(t - point))))

    move_out = finding["departure_phase"] in ("interrupted_action", "uncertain")
    move_in = finding["arrival_status"] != "present" or finding.get("arrival_black_lead")
    hint_movable = move_out, move_in
    if not move_out and not move_in and finding.get("suggestion") == "reconsider_endpoints":
        move_out = move_in = True
    departures = neighbors(out, True) if move_out else [out]
    arrivals = neighbors(entry, False) if move_in else [entry]
    seen = {(frame(a), frame(b)) for a, b in rejected}
    result = []
    hint = reviewer_pair(packet, finding, (out, entry), departures, arrivals, *hint_movable)
    if hint is not None:
        pair, reason = hint
        if reason is None and tuple(map(frame, pair)) in seen:
            reason = "Reviewer hint repeats a rejected export-frame pair"
        if reason is None:
            seen.add(tuple(map(frame, pair)))
            result.append(pair)
        if hint_report is not None:
            hint_report.update(pair=pair, reason=reason)
    ranked = sorted(product(enumerate(departures), enumerate(arrivals)), key=lambda p: sum(x[0] for x in p))
    for (_, a), (_, b) in ranked:
        pair = frame(a), frame(b)
        if pair[0] >= pair[1] or pair in seen:
            continue
        if len(result) == 4:
            if hint_report is not None and hint_report.get("reason") is None and "pair" in hint_report:
                hint_report["backup_pair"] = (a, b)
            break
        seen.add(pair)
        result.append((a, b))
    return result


def reviewer_pair(packet, finding, original, departures, arrivals, move_out, move_in):
    from subtitler.exo import time_to_frame

    ids = (finding.get("suggested_out_boundary_id"), finding.get("suggested_in_boundary_id"))
    if not any(identity is not None for identity in ids):
        return None
    rate = packet.get("export_rate", 60)

    def frame(t):
        return time_to_frame(t / 1000, rate)

    by_id = {row["id"]: row["source_ms"] for row in packet["boundaries"]}
    pair = list(original)
    moved = False
    # Absence of one hint pins a clean side and uses the best ranked candidate
    # on an unresolved side if the remaining hint actually proposes a move.
    for i, (identity, allowed, can_move) in enumerate(zip(ids, (departures, arrivals), (move_out, move_in))):
        if identity is None:
            if can_move:
                if not allowed:
                    return None, "No legal endpoint on the unresolved side"
                pair[i] = allowed[0]
            continue
        t = by_id.get(identity)
        if t is None:
            return None, "Reviewer hint is outside the source-owned boundary table"
        if not can_move:
            # Keep the exact original timestamp even if the reviewer requests a
            # different arrival already confirmed clean.
            continue
        if t not in allowed:
            return None, "Reviewer hint fails the legal endpoint checks"
        pair[i] = t
        moved = True
    if not moved:
        return None, "Reviewer hint does not move an unresolved endpoint"
    if frame(pair[0]) >= frame(pair[1]):
        return None, "Reviewer hint leaves no omitted export frames"
    return tuple(pair), None
