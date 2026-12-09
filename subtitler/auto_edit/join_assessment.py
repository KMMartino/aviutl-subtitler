"""Assess departures, attention on arrival and local action continuity from source evidence."""

from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
import hashlib
import json

import numpy as np
from PIL import Image

from subtitler.editorial_cut_benefit import FINAL_BENEFIT_POLICY

ASSESSMENT_VERSION = 24


def last_retained_frame_ms(t, rate=60):
    """Return the source ms of the last exported frame before exclusive boundary t."""
    from subtitler.exo import time_to_frame

    return int(max(0, time_to_frame(t / 1000.0, rate) - 2) * 1000 / rate)


def _frame_retained(source_ms, sections, rate=60):
    from subtitler.exo import time_to_frame

    f = time_to_frame(source_ms / 1000.0, rate)
    return any(
        time_to_frame(s["start_ms"] / 1000.0, rate) <= f < time_to_frame(s["end_ms"] / 1000.0, rate) for s in sections
    )


def _burst_onset(frames, stamps, *, idle_steps):
    """Find a sustained rise in broad central image motion on the 125ms grid."""
    if any(t not in frames for t in stamps):
        return None
    samples = []
    try:
        for t in stamps:
            with Image.open(frames[t]["path"]) as image:
                sample = image.convert("L").resize((160, 90), Image.Resampling.BOX)
                samples.append(np.asarray(sample, dtype=np.float32)[18:76, 32:128])
    except OSError:
        return None
    differences = [np.abs(b - a) for a, b in zip(samples, samples[1:])]
    activity = [(float(d.mean()), float((d >= 12).mean())) for d in differences]
    idle = [mean <= 6 and area < 0.15 for mean, area in activity]
    moving = [mean >= 8 and 0.20 <= area <= 0.65 for mean, area in activity]
    for i in range(idle_steps, len(moving) - 1):
        if all(idle[:idle_steps]) and all(moving[i:]) and not any(moving[:i]):
            return stamps[i + 1]
    return None


def paired_onset_candidates(frames, left, right, packet):
    """Offer a bounded set of speech-safe trims when both sides replay an onset."""
    ownership = packet.get("motion_endpoint_ownership")
    if not ownership:
        return None
    out_ms, in_ms = left["end_ms"], right["start_ms"]
    left_stamps = list(range(round(out_ms) - 750, round(out_ms), 125))
    right_stamps = list(range(round(in_ms), round(in_ms) + 626, 125))
    if left_stamps[0] < left["start_ms"] or right_stamps[-1] >= right["end_ms"]:
        return None
    from subtitler.exo import time_to_frame

    by_time = {f["source_ms"]: f for f in frames if f["retained"]}
    departure = _burst_onset(by_time, left_stamps, idle_steps=1)
    arrival = _burst_onset(by_time, right_stamps, idle_steps=2)
    if departure is None or arrival is None:
        return None
    rate = packet.get("export_rate", 60)
    guards = [
        g
        for key in ("protected_audio", "voice_cut_envelopes", "protected_game_dialogue",
                    "optional_game_dialogue", "protected_visual_transitions")
        for g in packet.get(key, [])
    ]

    def legal(start, end):
        return start == end or not any(
            g["start_ms"] < end and g["end_ms"] > start
            or g.get("open_start") and g["start_ms"] == start
            or g.get("open_end") and g["end_ms"] == end
            for g in guards
        )

    def frame_pair(out, entry):
        return time_to_frame(out / 1000, rate), time_to_frame(entry / 1000, rate)

    used = {frame_pair(out_ms, in_ms)}
    pairs = []
    for offset in (0, 125, 250):
        out = out_ms if ownership["lock_out"] else min(out_ms, departure + offset)
        # The first sustained changed sample brackets onset with the preceding frame.
        entry = in_ms if ownership["lock_in"] else arrival - 125 + offset
        if not (ownership["out_floor"] < out <= out_ms and in_ms <= entry < ownership["in_ceiling"]):
            continue
        if not legal(out, out_ms) or not legal(in_ms, entry):
            continue
        native_pair = frame_pair(out, entry)
        if native_pair in used:
            continue
        used.add(native_pair)
        pairs.append(dict(id=f"onset-pair-{len(pairs) + 1}", out_ms=out, in_ms=entry))
    if len(pairs) < 2:
        return None
    return dict(departure_onset_ms=departure, arrival_onset_ms=arrival, pairs=pairs)


def resolve_assessment(
    value, rows, packet, *, selection_limit, certify_options, model, reasoning_effort, actual_cut_only=False
):
    """Validate source/option ownership before any finding can certify a join."""
    value = deepcopy(value)
    rate = packet.get("export_rate", 60)
    if [r["join_id"] for r in value["joins"]] != [r["join_id"] for r in rows]:
        raise ValueError("Join assessment changed ordered ownership")
    output = [
        dict(
            result,
            out_ms=row["out_ms"],
            in_ms=row["in_ms"],
            omitted_ms=row["omitted_ms"],
            assessment_model=model,
            assessment_reasoning_effort=reasoning_effort,
        )
        for row, result in zip(rows, value["joins"])
    ]
    for result, row in zip(output, rows):
        if result.get("arrival_status") == "absent" and result.get("suggestion") in ("crossfade", "dip_to_black"):
            result["suggestion"] = "reconsider_endpoints"
        frames = {f["id"]: f["source_ms"] for f in row["frames"]}
        if actual_cut_only:
            refs = result.get("evidence_frame_ids", [])
            if not refs or set(refs) - frames.keys():
                raise ValueError("Actual-cut assessment references unseen frames")
            t = row["out_ms"]
            if not any(frames[f] < t for f in refs) or not any(frames[f] >= t for f in refs):
                raise ValueError("Actual-cut assessment needs evidence before and after out_ms")
            result.setdefault("boundary_options", [])
            onset = row.get("paired_onsets")
            if onset is not None:
                selected_id = result.pop("preferred_onset_pair_id")
                alternate = next((p for p in onset["pairs"] if p["id"] == selected_id), None)
                if selected_id != "current" and alternate is None:
                    raise ValueError("Motion review selected an endpoint pair owned by another join")
                result["paired_onsets"] = dict(
                    onset, preferred_pair=alternate, comparison_ja=result.pop("onset_comparison_ja")
                )
            continue
        expected = {b["id"]: b for b in row["boundary_candidates"]}
        options = result["boundary_options"]
        identities = [o["boundary_id"] for o in options]
        if len(identities) != len(set(identities)) or set(identities) - expected.keys():
            raise ValueError("Motion refinement requires distinct supplied boundaries")
        if selection_limit is None and set(identities) != expected.keys():
            raise ValueError("Motion refinement must assess each supplied boundary exactly once")
        if selection_limit is not None and len(options) > selection_limit:
            raise ValueError("Motion refinement exceeded selection budget")
        for option in options:
            refs = option["evidence_frame_ids"]
            if not refs or set(refs) - frames.keys():
                raise ValueError("Motion refinement references unseen frames")
            t = expected[option["boundary_id"]]["source_ms"]
            if not any(frames[f] < t for f in refs) or not any(frames[f] >= t for f in refs):
                raise ValueError("Motion phase needs evidence before and after the candidate")
            option["source_ms"] = t
            if certify_options:
                assessment = option.pop("join_assessment")
                if assessment.get("arrival_status") == "absent" and assessment.get("suggestion") in ("crossfade", "dip_to_black"):
                    assessment["suggestion"] = "reconsider_endpoints"
                # Only the transport adapter may create this source-bound proof.
                # Missing near-edge evidence preserves the ordinary confirmation.
                witness_ms = last_retained_frame_ms(t, rate)
                if (
                    assessment.pop("status") == "supported"
                    and any(frames[f] == witness_ms for f in refs)
                    and any(t <= frames[f] < row["in_ms"] and frames[f] <= t + 750 for f in refs)
                    and any(frames[f] == row["in_ms"] for f in refs)
                ):
                    option["endpoint_certification"] = dict(
                        version=2,
                        source_id=packet["source_id"],
                        scope_ms=packet["scope_ms"],
                        original_out_ms=row["out_ms"],
                        boundary_id=option["boundary_id"],
                        out_ms=t,
                        in_ms=row["in_ms"],
                        retained_sections=row["retained_sections"],
                        model=model,
                        reasoning_effort=reasoning_effort,
                        evidence_frame_ids=list(refs),
                        finding=dict(
                            assessment,
                            departure_phase=option["phase"],
                            out_ms=t,
                            in_ms=row["in_ms"],
                            omitted_ms=row["in_ms"] - t,
                            join_id=row["join_id"],
                        ),
                    )
    return output


def _build_prompt(
    rows, *, motion_step_ms, selection_limit, actual_cut_only, certify_options, viewer_feedback, payload_json
):
    parts = [
        "Assess the actual proposed video joins from ordered local source evidence.\n"
        "1. Exposure & lookahead: Each frames item has retained=true (seen by the viewer) or retained=false "
        "(omitted lookahead after out_ms / before in_ms). Use omitted lookahead only to detect a setup whose "
        "resolution was removed—never assume the viewer sees it. Earlier retained samples and speech establish "
        "prior exposure and acknowledgement.\n"
        "2. Departure (departure_phase): Set from the visible action at the exclusive out_ms boundary:\n"
        "- resolved_beat: visible impact plus reaction, recovery, or settled lull already retained BEFORE out_ms "
        "(name the completion in reason_ja; an enemy disappearing/occluded alone is not resolution).\n"
        "- before_action: BEFORE the first wind-up or preparatory movement, not merely before contact.\n"
        "- routine_transit: disposable travel without an unresolved expectation. Approaching a target, continuing "
        "a confrontation, or retaining a physical combat-object pickup while omitting its use establishes an "
        "unresolved expectation even if motion looks routine.\n"
        "- interrupted_action / uncertain: cut-off action, an active cutscene or encounter-intro camera pan/pullback "
        "handing control into gameplay, or a newly flashed UI/tutorial whose explanation is omitted (already-"
        "explained menus/tutorials need not close). If wind-up vs recovery cannot be distinguished, return uncertain.\n"
        "Compare retained buildup and the last retained outgoing frame with omitted follow-through and first "
        "retained arrival. A stagger, posture/guard break, exposed target or held finishing stance can OPEN "
        "an imminent payoff. Mark interrupted_action if lost, uncertain if unresolved. Independently judge "
        "whether an airborne jump lands or carries intelligibly across the cut, and whether a combat-swing "
        "arrival has a readable onset or approach; a mid-swing pose alone cannot anchor entry.\n"
        "Flag an avoidable tail when an earlier supplied boundary preserves the last worthwhile event and its hold.\n"
        "3. Arrival (arrival_status) & visual_relation: Judge departure and arrival separately. Assess the actual "
        "cut independently of proposed_entry_value; if its stated mode fails, check if another entry purpose fits. "
        "Set arrival_status=present ONLY if evidenced by one of: (a) punctual redirect (immediate pull within 400ms, "
        "target 200ms; native voice onset is authoritative, approximate transcript is context only; passive item "
        "notifications/overlays/travel do not qualify), (b) essential establishing (<=5000ms concrete causal setup "
        "that materially changes the payoff), (c) active buildup (>=3000ms from in_ms to payoff onset with sustained "
        "expectation; name cue, onset, elapsed time), or (d) compatible screen-space motion continuity (compare "
        "dominant subject direction and action phase literally; camera/location changes do not create a match). "
        "Cite the accepted purpose and timing/movement in arrival_ja. Also verify the arrival event survives long "
        "enough rather than flashing before another skip. Otherwise set absent or uncertain.\n"
        "4. Visual compatibility & transition suggestion: Distinguish distinct_scene from same_scene_compatible and "
        "same_scene_mismatch literally (camera angle, subject position, facing, AND movement direction/gait phase). "
        "Certify same_scene_compatible ONLY when framing/angle, subject pose/gait phase, and screen motion genuinely "
        "match seamlessly (or identical UI/death-screen match cuts)—a shared rough movement direction with a camera "
        "jump or gait-phase mismatch is same_scene_mismatch, NOT same_scene_compatible. Choose suggestion as:\n"
        "- hard: true seamless match (same_scene_compatible), OR distinct_scene with an immediate punctual arrival "
        "hook (commentary onset, immediate action, or clear new visual beat).\n"
        "- crossfade: same_scene_mismatch near-misses (same area/subject where slight position, camera angle, or "
        "gait-phase shifts would read as an accidental jump cut) while arrival_status is present and departure is "
        "not abandoned—a short dissolve turns the near-miss into an intentional time-compression smooth.\n"
        "- dip_to_black: distinct_scene cuts with a non-punctual arrival or a major time/location/chapter break "
        "where a hard cut feels abrupt and a crossfade would create muddy double-exposure (while arrival_status is "
        "present and departure is not abandoned).\n"
        "- reconsider_endpoints: abandoned expectations, interrupted departures, or absent/empty arrivals (no "
        "transition can fix an absent arrival or abandoned action). "
        "Do not flag taste-only refinements, invent motion matches, or invent unsampled times. Return Japanese findings."
    ]
    parts.append(FINAL_BENEFIT_POLICY + " Apply independently to every hypothetical option as well.")
    if any(r.get("voice_tail_trim") for r in rows):
        parts.append(
            "voice_tail_trim confirms this exact outgoing edge preserves audible words while trimming "
            "incidental breath/sniff; broader native_voice still shows detected activity."
        )
    if any(r.get("gameplay_energy_candidates") for r in rows):
        parts.append(
            "gameplay_energy_candidates are unidentified energy rises from gameplay track 0 only (not "
            "commentator mic, possibly music); never invent a sound identity or treat a peak as completion."
        )
    if actual_cut_only:
        parts.append("Actual-cut review: cite supporting evidence_frame_ids both before and after out_ms.")
    elif motion_step_ms is not None:
        selection_rules = (
            "For each boundary option, set selection_effect=timing_only when adjusting to that boundary only completes "
            "or avoids the same local action beat (e.g. finishing the same strike through recovery or leaving before "
            "its wind-up) without crossing speech, a new display, a pickup/use setup, a consequential kill/payoff, "
            "or a different activity (those are meaning_change; use uncertain if unclear). Cite evidence_frame_ids on "
            "both sides of the candidate (including the last retained frame before it); a later frame cannot prove "
            "completion before the candidate. Explain both phase and selection effect in reason_ja."
        )
        if selection_limit is not None:
            parts.append(
                f"For dense discovery, inspect the complete ordered window and return at most {selection_limit} "
                "boundary_options: the nearest supported resolved_beat or before_action alternatives on BOTH sides "
                "of out_ms. Return no alternatives if none are supported; do not fill the quota with uncertain poses. "
                "The top-level departure_phase still describes out_ms. Selection is optional editorial evidence, never "
                "a requirement to retain the fight. " + selection_rules
            )
        else:
            parts.append(
                "For dense review, assess EVERY boundary_candidates item and return one boundary_options entry for "
                "each. " + selection_rules
            )
    else:
        parts.append("Sparse review has boundary_options empty.")
    if certify_options:
        parts.insert(
            0,
            "For EACH returned boundary option, also assess the hypothetical join with out_ms replaced by that exact "
            "candidate and the SAME in_ms and retained section limits in join_assessment (separately from the original "
            "failed join). Set status=supported only when supplied ordered frames establish the candidate phase BEFORE "
            "its exclusive boundary, a valid arrival, and hard/crossfade treatment; cite the last retained frame "
            "before the candidate, omitted follow-through and first retained arrival in evidence_frame_ids. Otherwise set status=uncertain.",
        )
    if isinstance(viewer_feedback, dict) and "witness_repair" in viewer_feedback:
        parts.insert(0, viewer_feedback["witness_repair"])
    elif viewer_feedback:
        parts.insert(
            0,
            "Human evaluation of the prior candidate (not machine observations or prescribed timings): "
            + json.dumps(viewer_feedback, ensure_ascii=False)
            + "\nReconcile this concern explicitly against source evidence; do not silently relabel the known "
            "interruption as safe merely because contact is absent.",
        )
    return "\n".join(parts) + "\n" + payload_json


def assess(
    run,
    plan,
    packet,
    folder,
    *,
    motion_step_ms=None,
    search_radius_ms=6000,
    candidates_per_side=2,
    selection_limit=None,
    viewer_feedback=None,
    model="gpt-6-luna",
    reasoning_effort="high",
    allow_widen=True,
    certify_options=False,
    arrival_burst=False,
    require_pair_witnesses=False,
    review_requests=None,
):
    if selection_limit is not None and not 1 <= selection_limit <= 8:
        raise ValueError("Motion selection limit must be between one and eight")
    retained = [s for s in plan["sections"] if s["treatment"] != "remove"]
    pairs = [(left, r) for left, r in zip(retained, retained[1:]) if left["end_ms"] != r["start_ms"]]
    if not pairs:
        return []
    rate = packet.get("export_rate", 60)
    actual_cut_only = motion_step_ms is not None and candidates_per_side == 0 and selection_limit is None
    entry_values = {a["start_id"]: a["entry_value"] for a in plan.get("entry_context_audits", [])}
    scoped_entries = [entry_values.get(r.get("start_id")) for _, r in pairs]
    tail_trims = {p["cut_ms"]: p for p in packet.get("voice_tail_trims", [])}
    combat_role = any(r.get("role") == "encounter_attempt" for r in packet.get("episode_roles", []))
    guards = (
        packet.get("voice_cut_envelopes", packet.get("protected_audio", []))
        + packet.get("protected_game_dialogue", [])
        + packet.get("protected_visual_transitions", [])
    )
    guard_radius = max(search_radius_ms, 6000)
    scoped_guards = [
        g
        for g in guards
        if any(
            g["start_ms"] < r["start_ms"] + 6000 and g["end_ms"] > max(left["start_ms"], left["end_ms"] - guard_radius)
            for left, r in pairs
        )
    ]
    scoped_boundaries = [
        b
        for b in packet["boundaries"]
        if any(
            abs(b["source_ms"] - left["end_ms"]) <= guard_radius or abs(b["source_ms"] - r["start_ms"]) <= 6000
            for left, r in pairs
        )
    ]
    scoped_speech = [
        s
        for s in packet.get("semantic_speech", [])
        if any(
            s["start_ms"] < r["start_ms"] + 3000 and s["end_ms"] > max(left["start_ms"], left["end_ms"] - 12000)
            for left, r in pairs
        )
    ]
    scoped_audio = [
        c
        for c in packet.get("gameplay_audio_cues", {}).get("candidates", [])
        if any(abs(c["source_ms"] - p) <= 6000 for left, r in pairs for p in (left["end_ms"], r["start_ms"]))
    ]
    cited_entry_ids = {ev["event_frame_id"] for ev in scoped_entries if ev and ev.get("event_frame_id")}
    scoped_frames = [
        (f["id"], f["source_ms"])
        for f in packet.get("frames", [])
        if f["id"] in cited_entry_ids
        or any(max(left["start_ms"], left["end_ms"] - 12000) <= f["source_ms"] < left["end_ms"] for left, _ in pairs)
    ]
    scoped_trims = [tail_trims[left["end_ms"]] for left, _ in pairs if left["end_ms"] in tail_trims]
    cache_contract = dict(
        version=ASSESSMENT_VERSION,
        source_id=packet["source_id"],
        scope_ms=packet["scope_ms"],
        export_rate=rate,
        presentations=[(r.get("transition"), r.get("relation")) for _, r in pairs],
        entry_values=scoped_entries,
        voice_tail_trims=scoped_trims,
        combat_role=combat_role,
        motion_step_ms=motion_step_ms,
        search_radius_ms=search_radius_ms,
        candidates_per_side=candidates_per_side,
        selection_limit=selection_limit,
        viewer_feedback=viewer_feedback,
        model=model,
        reasoning_effort=reasoning_effort,
        allow_widen=allow_widen,
        certify_options=certify_options,
        joins=[(left["start_ms"], left["end_ms"], r["start_ms"], r["end_ms"]) for left, r in pairs],
        guards=scoped_guards,
        boundaries=scoped_boundaries,
        audio=scoped_audio,
        retained_context=scoped_frames,
        semantic_context=scoped_speech,
    )
    if require_pair_witnesses:
        cache_contract["required_witnesses"] = "outgoing_frame_lookahead_and_retained_arrival"
    if arrival_burst:
        cache_contract["verified_menu_arrival_burst"] = True
    if packet.get("motion_endpoint_ownership"):
        cache_contract["motion_endpoint_ownership"] = packet["motion_endpoint_ownership"]
    key = hashlib.sha256(json.dumps(cache_contract, sort_keys=True).encode()).hexdigest()[:16]
    target = folder / key
    if review_requests is None and (target / "validated.json").exists():
        return run.load(target / "validated.json")
    rows = []
    images = []
    lo, hi = packet["scope_ms"]
    for i, ((left, right), entry_value) in enumerate(zip(pairs, scoped_entries)):
        eligible = [
            b
            for b in packet["boundaries"]
            if left["start_ms"] < b["source_ms"] < right["start_ms"]
            and abs(b["source_ms"] - left["end_ms"]) <= search_radius_ms
            and not any(g["start_ms"] < b["source_ms"] < g["end_ms"] for g in guards)
        ]
        before = sorted((b for b in eligible if b["source_ms"] < left["end_ms"]), key=lambda b: -b["source_ms"])[
            :candidates_per_side
        ]
        after = sorted((b for b in eligible if b["source_ms"] > left["end_ms"]), key=lambda b: b["source_ms"])[
            :candidates_per_side
        ]
        candidates = (
            []
            if actual_cut_only
            else sorted(
                before + [b for b in eligible if b["source_ms"] == left["end_ms"]] + after, key=lambda b: b["source_ms"]
            )
        )
        stamps = sorted(
            {
                max(lo, min(hi - 1, t))
                for t in [
                    left["end_ms"] - 3000,
                    left["end_ms"] - 1500,
                    left["end_ms"] - 500,
                    last_retained_frame_ms(left["end_ms"], rate),
                    left["end_ms"] + 500,
                    left["end_ms"] + 1500,
                    left["end_ms"] + 3000,
                    right["start_ms"],
                    right["start_ms"] + 500,
                    right["start_ms"] + 1500,
                    right["start_ms"] + 3000,
                ]
            }
        )
        if motion_step_ms is not None:
            if motion_step_ms != 125:
                raise ValueError("Dense motion review uses a bounded 125ms source grid")
            burst_centers = sorted({round(b["source_ms"]) for b in candidates} | {round(left["end_ms"])})
            stamps = sorted(
                {
                    max(lo, min(hi - 1, t))
                    for c in burst_centers
                    for t in list(range(c - 750, c + 751, motion_step_ms)) + [last_retained_frame_ms(c, rate)]
                }
                | {right["start_ms"], right["start_ms"] + 500, min(hi - 1, right["start_ms"] + 1500)}
            )
        if selection_limit is not None and candidates:
            # A continuous candidate grid already supplies surrounding motion. Avoid
            # multiplying shifted 125ms bursts for every native-rounded endpoint.
            edge_times = [round(b["source_ms"]) for b in candidates]
            stamps = sorted(
                {
                    max(lo, min(hi - 1, t))
                    for t in edge_times
                    + [last_retained_frame_ms(t, rate) for t in edge_times]
                    + list(range(min(edge_times) - 750, min(edge_times), 125))
                    + list(range(max(edge_times) + 125, max(edge_times) + 751, 125))
                    + [right["start_ms"], right["start_ms"] + 500, right["start_ms"] + 1500]
                }
            )
        if motion_step_ms is not None:
            entry = round(right["start_ms"])
            stamps.extend(range(entry, min(round(right["end_ms"]), entry + 626), motion_step_ms))
            if entry + 3000 < right["end_ms"]:
                stamps.append(entry + 3000)
        stamps.extend([left["end_ms"] - 1500, left["end_ms"] + 1500, left["end_ms"] + 3000, right["start_ms"] - 250])
        # Sample the passage being traded away as well as the splice itself.
        stamps.extend(
            round(left["end_ms"] + (right["start_ms"] - left["end_ms"]) * fraction / 4) for fraction in (1, 2, 3)
        )
        if arrival_burst:
            entry = round(right["start_ms"])
            stamps.extend(range(entry - 750, entry + 751, 125))
        if entry_value and entry_value["mode"] in ("essential_establishing", "active_buildup"):
            cited = next(
                (f["source_ms"] for f in packet.get("frames", []) if f["id"] == entry_value["event_frame_id"]), None
            )
            if cited is not None and right["start_ms"] <= cited < right["end_ms"]:
                entry = round(right["start_ms"])
                stamps.extend(round(entry + (cited - entry) * fraction / 4) for fraction in range(1, 5))
        # Near-edge bursts cannot establish how long a display has already been
        # visible. Reuse a bounded set of earlier retained source frames as context.
        history = [
            f
            for f in packet.get("frames", [])
            if max(left["start_ms"], left["end_ms"] - 12000) <= f["source_ms"] < left["end_ms"]
        ]
        history.sort(key=lambda f: f["source_ms"])
        if history:
            stamps = sorted(set(stamps) | {history[round(k * (len(history) - 1) / 3)]["source_ms"] for k in range(4)})
        stamps = sorted({max(lo, min(hi - 1, t)) for t in stamps})
        with ThreadPoolExecutor(max_workers=2) as pool:
            raw_frames = list(pool.map(lambda t: run.frame(t, prefix="join-motion-frames"), stamps))
        frames = [dict(f, retained=_frame_retained(f["source_ms"], [left, right], rate)) for f in raw_frames]
        onset = paired_onset_candidates(frames, left, right, packet) if actual_cut_only else None
        rows.append(
            dict(
                join_id=f"join-{i}",
                out_ms=left["end_ms"],
                in_ms=right["start_ms"],
                omitted_ms=right["start_ms"] - left["end_ms"],
                frames=frames,
                proposed_entry_value=entry_value,
                transition=right.get("transition"),
                relation=right.get("relation"),
                voice_tail_trim=tail_trims.get(left["end_ms"]),
                retained_sections=[dict(start_ms=s["start_ms"], end_ms=s["end_ms"]) for s in [left, right]],
                boundary_candidates=candidates if (motion_step_ms is not None and not actual_cut_only) else [],
                speech=[
                    s
                    for s in packet.get("semantic_speech", [])
                    if s["start_ms"] < right["start_ms"] + 3000
                    and s["end_ms"] > max(left["start_ms"], left["end_ms"] - 12000)
                ],
                native_voice=[
                    dict(id=v["id"], start_ms=v["start_ms"], end_ms=v["end_ms"])
                    for v in packet.get("voice_cut_envelopes", packet.get("protected_audio", []))
                    if any(
                        v["start_ms"] < p + 6000 and v["end_ms"] > p - 6000 for p in [left["end_ms"], right["start_ms"]]
                    )
                ],
                nearby_boundaries=[
                    b
                    for b in packet["boundaries"]
                    if any(abs(b["source_ms"] - p) <= 6000 for p in [left["end_ms"], right["start_ms"]])
                ],
                gameplay_energy_candidates=[
                    c
                    for c in packet.get("gameplay_audio_cues", {}).get("candidates", [])
                    if any(abs(c["source_ms"] - p) <= 6000 for p in [left["end_ms"], right["start_ms"]])
                ],
            )
        )
        if onset is not None:
            rows[-1]["paired_onsets"] = onset
        images.extend(f["path"] for f in frames)

    def obj(props):
        return dict(type="object", properties=props, required=list(props), additionalProperties=False)

    all_frame_ids = sorted({f["id"] for r in rows for f in r["frames"]})
    item_props = dict(
        join_id=dict(type="string", enum=[r["join_id"] for r in rows]),
        visual_relation=dict(
            type="string", enum=["distinct_scene", "same_scene_compatible", "same_scene_mismatch", "uncertain"]
        ),
        motion_ja=dict(type="string"),
        event_ja=dict(type="string"),
        departure_ja=dict(type="string"),
        arrival_ja=dict(type="string"),
        arrival_status=dict(type="string", enum=["present", "absent", "uncertain"]),
        departure_phase=dict(
            type="string", enum=["resolved_beat", "before_action", "interrupted_action", "routine_transit", "uncertain"]
        ),
        suggestion=dict(type="string", enum=["hard", "crossfade", "dip_to_black", "reconsider_endpoints"]),
        reason_ja=dict(type="string"),
        cut_benefit=obj(
            dict(
                decision=dict(type="string", enum=["worthwhile", "prefer_continuous", "needs_editor"]),
                reason_ja=dict(type="string"),
            )
        ),
    )
    onset_ids = []
    if actual_cut_only:
        item_props["evidence_frame_ids"] = dict(type="array", minItems=2, items=dict(type="string", enum=all_frame_ids))
        onset_ids = sorted({p["id"] for r in rows for p in r.get("paired_onsets", {}).get("pairs", [])})
        if onset_ids:
            item_props["preferred_onset_pair_id"] = dict(type="string", enum=["current", *onset_ids])
            item_props["onset_comparison_ja"] = dict(type="string")
    else:
        item_props["boundary_options"] = dict(
            type="array",
            items=obj(
                dict(
                    boundary_id=dict(
                        type="string",
                        enum=sorted({b["id"] for r in rows for b in r["boundary_candidates"]}) or ["not_applicable"],
                    ),
                    phase=dict(
                        type="string",
                        enum=["resolved_beat", "before_action", "interrupted_action", "routine_transit", "uncertain"],
                    ),
                    selection_effect=dict(type="string", enum=["timing_only", "meaning_change", "uncertain"]),
                    evidence_frame_ids=dict(type="array", minItems=1, items=dict(type="string", enum=all_frame_ids)),
                    reason_ja=dict(type="string"),
                )
            ),
        )
    item = obj(item_props)
    schema = obj(dict(joins=dict(type="array", items=item, minItems=len(rows), maxItems=len(rows))))
    if selection_limit is not None:
        item["properties"]["boundary_options"]["maxItems"] = selection_limit
    if certify_options:
        if selection_limit is None or motion_step_ms != 125:
            raise ValueError("Endpoint certification requires dense bounded discovery")
        # Assess the hypothetical join for each selected endpoint in the same
        # factual request. The original join's failed judgment remains intact.
        certificate = obj(
            {k: v for k, v in item["properties"].items() if k not in ("join_id", "boundary_options", "departure_phase")}
        )
        certificate["properties"]["status"] = dict(type="string", enum=["supported", "uncertain"])
        certificate["required"].append("status")
        option_schema = item["properties"]["boundary_options"]["items"]
        option_schema["properties"]["join_assessment"] = certificate
        option_schema["required"].append("join_assessment")
    payload_json = json.dumps(run.editorial_payload(rows), ensure_ascii=False)
    job = dict(
        operation="localized-join-motion",
        model=model,
        reasoning_effort=reasoning_effort,
        schema=schema,
        images=images,
        prompt=_build_prompt(
            rows,
            motion_step_ms=motion_step_ms,
            selection_limit=selection_limit,
            actual_cut_only=actual_cut_only,
            certify_options=certify_options,
            viewer_feedback=viewer_feedback,
            payload_json=payload_json,
        ),
    )
    if require_pair_witnesses:
        job["prompt"] = (
            "Cite the exact last retained outgoing frame, one outgoing lookahead within "
            "750ms, and a retained arrival frame. Assess the supplied pair from source evidence.\n" + job["prompt"]
        )
    if actual_cut_only and onset_ids:
        job["prompt"] = (
            "For paired_onsets, the coarse pixel burst only flags two possible motion starts. Verify the player "
            "locomotion visually. Compare the actual splice with each supplied speech-safe endpoint pair. "
            "Select one only if a phase match or clean post-interaction exit fixes a noticeable repeat "
            "or disruption while preserving the meaningful beat. Otherwise select current. "
            "Explain the comparison in onset_comparison_ja. "
            "Judge the existing splice independently in the ordinary finding fields.\n" + job["prompt"]
        )

    def submit(current, destination):
        if review_requests is not None:
            # The standalone inspection cache binds the full prompt and image bytes.
            # The assembled and local motion caches only bind packet metadata.
            from subtitler.editorial_inspection_cache import request_identity

            identity = request_identity(current, dict(source_id=packet["source_id"]))
            result = run.inspect(current, destination)
            review_requests.append(dict(identity=identity, result=result))
            return result
        return run.inspect(current, destination)

    value = (
        run.load(target / "result.json")
        if review_requests is None and (target / "result.json").exists()
        else submit(job, target)
    )
    from subtitler.editorial_split_structure import checked

    # Reuse the bounded contract repair used by source structure. The original job,
    # rejected answer and exact failure remain at this target; valid findings incur
    # no additional call. A separate subfolder avoids changing the historical list cache.
    # Seed the first candidate from the existing immutable response, not a new request.
    initial = value
    first = True

    class ContractRun:
        save = staticmethod(run.save)

        @staticmethod
        def inspect(current, destination):
            nonlocal first
            if first:
                first = False
                return initial
            feedback = current["prompt"][len(job["prompt"]) :]
            return submit(dict(current, prompt=feedback + "\n" + job["prompt"]), destination)

    checked_value = checked(
        ContractRun(),
        job,
        target / "contract-check",
        lambda candidate: dict(
            joins=resolve_assessment(
                candidate,
                rows,
                packet,
                selection_limit=selection_limit,
                certify_options=certify_options,
                model=model,
                reasoning_effort=reasoning_effort,
                actual_cut_only=actual_cut_only,
            )
        ),
    )
    output = [dict(row, motion_sampling_ms=motion_step_ms) for row in checked_value["joins"]]
    if motion_step_ms is None:
        for i, result in enumerate(output):
            if result["departure_phase"] == "interrupted_action" or (
                combat_role and result["departure_phase"] == "uncertain"
            ):
                left, right = pairs[i]
                dense = assess(
                    run,
                    dict(plan, sections=[left, right]),
                    packet,
                    target / "dense",
                    motion_step_ms=125,
                    viewer_feedback=viewer_feedback,
                    model=model,
                    reasoning_effort=reasoning_effort,
                    allow_widen=allow_widen,
                )[0]
                output[i] = dict(
                    dense, join_id=result["join_id"], coarse_departure_ja=result["departure_ja"], motion_sampling_ms=125
                )
    elif allow_widen and selection_limit is None and not actual_cut_only and candidates_per_side == 2:
        # Widen only the unresolved join(s) rather than re-assessing the entire batch.
        for i, result in enumerate(output):
            if not any(o["phase"] in ("resolved_beat", "before_action") for o in result["boundary_options"]):
                left, right = pairs[i]
                widened = assess(
                    run,
                    dict(plan, sections=[left, right]),
                    packet,
                    target / "wider" / f"join-{i}",
                    motion_step_ms=125,
                    search_radius_ms=10000,
                    candidates_per_side=3,
                    viewer_feedback=viewer_feedback,
                    model=model,
                    reasoning_effort=reasoning_effort,
                )[0]
                output[i] = dict(widened, join_id=result["join_id"])
    run.save(target / "validated.json", output)
    return output


def assess_outer_pair(run, plan, packet, folder, left, right, *, moved_arrival=False, repair_witnesses=False):
    from .automatic_boundary_pass import _overlay_arrival_black
    from subtitler.editorial_boundary_compile import clear_join

    selected = dict(plan, sections=[left, right])
    out, entry = left["end_ms"], right["start_ms"]
    witness = last_retained_frame_ms(out, packet.get("export_rate", 60))
    feedback = None
    while True:
        findings = assess(
            run,
            selected,
            packet,
            folder,
            model="gpt-6.1-terra",
            reasoning_effort="medium",
            motion_step_ms=125,
            candidates_per_side=0,
            search_radius_ms=750,
            allow_widen=False,
            arrival_burst=moved_arrival,
            require_pair_witnesses=True,
            viewer_feedback=feedback,
        )
        findings, _ = _overlay_arrival_black(run, packet, selected, findings)
        (finding,) = findings
        if (
            (finding["out_ms"], finding["in_ms"]) != (out, entry)
            or not clear_join(finding)
            or finding.get("arrival_black_lead")
        ):
            return finding, False
        refs = [
            float(f.removeprefix("game-frame-")) for f in finding["evidence_frame_ids"] if f.startswith("game-frame-")
        ]
        if (
            witness in refs
            and any(out <= t < entry and t <= out + 750 for t in refs)
            and any(entry <= t < right["end_ms"] for t in refs)
        ):
            return finding, True
        if not repair_witnesses or feedback is not None:
            return finding, False
        feedback = dict(
            witness_repair=(
                f"Reassess the actual pair. The previous citations {refs} did not include all required witnesses. "
                f"Inspect and cite game-frame-{witness}, omitted lookahead within 750ms of {out}, and "
                f"retained arrival evidence in [{entry}, {right['end_ms']}). Return your visual judgment."
            )
        )
