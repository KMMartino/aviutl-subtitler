"""Recovery of reviewed source-observed failures inside a bound owner controller."""

from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
import json

from subtitler.editorial_boundary_compile import (
    clear_join,
    current_join_certificates,
    gap_index,
    gap_span,
    joins,
    restore_gap,
)
from subtitler.editorial_cut_benefit import compile_join_transitions, worthwhile
from subtitler.editorial_context_recovery import request_identity
from subtitler.editorial_conversation import EditorialConversationBlocked
from subtitler.editorial_entry_pacing import (
    ACTIVE_BUILDUP_MINIMUM_MS,
    ENTRY_MODES,
    ESTABLISHING_LIMIT_MS,
    PUNCTUAL_LIMIT_MS,
    validate_entry_pacing,
)
from subtitler.editorial_local_plan import assert_changed_audio_edges, evidence_owned, linked_thoughts
from subtitler.editorial_voice_cut_margin import assert_voice_cut_margin


def target_findings(plan, findings, review):
    if plan.get("missing_context") or plan.get("continuation_status") != "sufficient_context":
        return []
    repairs = {(j["out_ms"], j["in_ms"]) for j in review.get("join_judgments", []) if j["decision"] == "repair"}
    targets = [
        f
        for f in findings
        if (f["out_ms"], f["in_ms"]) in repairs
        and (
            f.get("departure_phase") == "interrupted_action"
            or f.get("arrival_black_lead")
            or f.get("arrival_status") == "absent"
            or (f.get("departure_phase") == "uncertain" and f.get("suggestion") == "reconsider_endpoints")
        )
    ]
    if not 0 < len(targets) <= 4 or len(targets) != len(repairs):
        return []
    if any(
        i["category"] not in ("transition", "unfinished_event", "idle_time")
        or not any(str(t[k]) in i["description_ja"] for t in targets for k in ("out_ms", "in_ms"))
        for i in review["issues"]
    ):
        return []
    try:
        for pair in repairs:
            gap_span(plan, pair)
    except ValueError:
        return []
    return targets


def move_pair(plan, packet, pair, new):
    result = deepcopy(plan)
    left_i, right_i = gap_span(result, pair)
    left = result["sections"][left_i]
    gaps = result["sections"][left_i + 1 : right_i]
    right = result["sections"][right_i]
    ids = {b["source_ms"]: b["id"] for b in packet["boundaries"]}
    a, b = new
    if not left["start_ms"] < a < b < right["end_ms"]:
        raise ValueError("Recovery cannot consume an exterior section")
    old = deepcopy([left, *gaps, right])
    gap = gaps[0]
    if len(gaps) > 1:
        gap["evidence_ids"] = list(dict.fromkeys(x for row in gaps for x in row["evidence_ids"]))
        del result["sections"][left_i + 2 : right_i]
    out_id = left["end_id"] if a == pair[0] else ids[a]
    in_id = right["start_id"] if b == pair[1] else ids[b]
    left.update(end_ms=a, end_id=out_id)
    gap.update(start_ms=a, start_id=out_id, end_ms=b, end_id=in_id)
    right.update(start_ms=b, start_id=in_id)
    for audit in result["entry_context_audits"]:
        if audit["start_id"] == old[-1]["start_id"]:
            audit["start_id"] = right["start_id"]
    refs = {r["id"]: r for r in packet["evidence"]}
    cited = list(dict.fromkeys(x for row in old for x in row["evidence_ids"]))
    for row in (left, gap, right):

        def owned(key):
            return evidence_owned(refs[key], row["start_ms"], row["end_ms"], packet.get("export_rate", 60))

        row["evidence_ids"] = [k for k in cited if owned(k)] or [k for k in refs if owned(k)][:1]
    from subtitler.editorial_unit_ledger import validate_unit_ledger

    for unit in result.get("unit_ledger", []):
        try:
            validate_unit_ledger([unit], result["sections"], packet["evidence"])
        except ValueError:
            original_sel = unit.get("selection")
            for selection in ("keep_setup_and_outcome", "unresolved_uncut", "outcome_only", "omit_whole"):
                unit["selection"] = selection
                try:
                    validate_unit_ledger([unit], result["sections"], packet["evidence"])
                except ValueError:
                    continue
                unit["meaning_ja"] = "動作を中断しないよう境界を調整し、選択した根拠に合わせる。"
                break
            else:
                unit["selection"] = original_sel
    return result


def object_schema(props):
    return dict(type="object", properties=props, required=list(props), additionalProperties=False)


def changed_ids(packet, base, pair, new):
    intervals = [(min(a, b), max(a, b)) for a, b in zip(pair, new) if a != b]

    def intersects(row):
        return any(row["start_ms"] < hi and row["end_ms"] >= lo for lo, hi in intervals)

    refs = {r["id"] for r in packet["evidence"] if intersects(r)}
    units = [u["id"] for u in base["unit_ledger"] if refs.intersection(u["setup_ids"] + u["outcome_ids"])]
    events = [r["id"] for r in packet.get("event_context", {}).get("events", []) if intersects(r)]
    thoughts = [r["id"] for r in packet.get("speech_thoughts", []) if intersects(r)]
    return units, events, thoughts


def realizes_transition(finding, right, rate):
    if finding.get("suggestion") != "crossfade":
        return True
    frames = int((right["end_ms"] - right["start_ms"]) * rate / 1000)
    return right["transition"] == "crossfade" and 0 < right["duration_frames"] < frames - 1


def verify_survivors(run, packet, plan, proofs, folder, *, failures=None):
    from .join_assessment import assess_outer_pair

    for cert, (left, right) in zip(current_join_certificates(packet, plan), joins(plan)):
        if cert in proofs:
            continue
        finding, ok = assess_outer_pair(run, plan, packet, folder / cert, left, right, repair_witnesses=True)
        if not ok or not realizes_transition(finding, right, packet.get("export_rate", 60)):
            pair = left["end_ms"], right["start_ms"]
            if failures is not None:
                failures[pair] = finding
            return pair
        proofs.add(cert)
    return None


ENTRY_VALUE_RULES = (
    "Every keep immediately after an omission needs an entry audit. Cite an in-window source frame and "
    "explain its viewer-relevant purpose. Use punctual_event for a visible attention-grabbing onset, "
    f"including zero lead (at most {PUNCTUAL_LIMIT_MS}ms). Use essential_establishing only when a "
    f"specific detail needs time to register before payoff (at most {ESTABLISHING_LIMIT_MS}ms). "
    f"Use active_buildup only when a specific expectation is sustained for at least "
    f"{ACTIVE_BUILDUP_MINIMUM_MS}ms before payoff onset. Use motion_continuity only for evidenced "
    f"incoming motion that carries from departure (within {PUNCTUAL_LIMIT_MS}ms). "
    "Each option lists in-window cue frame IDs and their lead_ms from the retained start. "
    "Use the source observations to judge what those frames show."
)


def entry_cues(packet, section, preferred=()):
    start, end = section["start_ms"], section["end_ms"]
    frames = sorted(
        (f for f in packet.get("frames", []) if start <= f["source_ms"] < end), key=lambda f: f["source_ms"]
    )
    by_id = {f["id"]: f for f in frames}
    chosen = {key: by_id[key] for key in preferred if key in by_id}
    immediate = [
        f for f in frames if f["source_ms"] - start <= PUNCTUAL_LIMIT_MS + 1000 / packet.get("export_rate", 60)
    ]
    for group in (
        immediate[:3],
        [f for f in frames if f["source_ms"] - start >= ACTIVE_BUILDUP_MINIMUM_MS][:4],
        frames[:4],
        frames[-2:],
    ):
        chosen.update((f["id"], f) for f in group)
    return [
        dict(frame_id=f["id"], lead_ms=f["source_ms"] - start)
        for f in sorted(chosen.values(), key=lambda f: (f["source_ms"], f["id"]))
    ]


def correct_entry_values(run, packet, proposed, chosen, candidates, job, destination, error):
    """Allow one correction to the selected plan's existing entry values."""
    if "frames" not in packet:
        return None
    try:
        validate_entry_pacing(proposed["entry_context_audits"], proposed, packet)
    except ValueError as pacing_error:
        if str(pacing_error) != str(error):
            return None
    else:
        return None
    assert_voice_cut_margin(proposed, packet)
    selected = [candidates[option] for option in chosen]
    cues = {start_id: frames for option in selected for start_id, frames in option["entry_cues"].items() if frames}
    audits = {a["start_id"]: a for a in proposed["entry_context_audits"] if a["start_id"] in cues}
    if not audits:
        return None
    properties = {
        key: dict(
            anyOf=[
                object_schema(
                    dict(
                        mode=dict(type="string", enum=list(ENTRY_MODES)),
                        event_frame_id=dict(type="string", enum=[f["frame_id"] for f in cues[key]]),
                        reason=dict(type="string"),
                    )
                ),
                dict(type="null"),
            ]
        )
        for key in audits
    }
    correction = dict(
        operation="verified-menu-entry-pacing",
        model=job["model"],
        reasoning_effort=job["reasoning_effort"],
        images=[],
        schema=object_schema(properties),
        prompt="Correct only the entry_value for affected selected entries. Use null to leave an entry "
        "unchanged. The selected options, source windows, endpoints and motion findings are fixed. "
        + ENTRY_VALUE_RULES
        + "\n"
        + json.dumps(
            dict(
                error=str(error), audits=audits, selected_options=selected, available_cues={k: cues[k] for k in audits}
            ),
            ensure_ascii=False,
        ),
    )
    reply = run.inspect(correction, destination / "entry-pacing" / request_identity(correction))
    if reply.keys() != audits.keys():
        raise ValueError("Entry correction changed a locked identity")
    repaired = deepcopy(proposed)
    for audit in repaired["entry_context_audits"]:
        key = audit["start_id"]
        focus = reply.get(key)
        if focus is not None:
            if focus["event_frame_id"] not in {f["frame_id"] for f in cues[key]}:
                raise ValueError("Entry correction cites a frame outside the locked cue list")
            audit["entry_value"] = {field: focus[field] for field in ("mode", "event_frame_id", "reason")}
    return repaired


def recover(run, packet, base, folder, review, findings, validate, make_job, prior=()):
    from .boundary_refinement import outer_pairs
    from .join_assessment import assess_outer_pair

    prior = [tuple(pair) for pair in prior]
    targets = target_findings(base, findings, review)
    if not targets:
        raise EditorialConversationBlocked("Review is outside targeted recovery")
    source_path = run.ROOT / "audio" / "planner-evidence.json"
    source = run.load(source_path) if source_path.exists() else {}
    thoughts = linked_thoughts(packet, source)
    contract = dict(
        version="verified-menu-v1",
        witness_contract="payoff_aware_survivors_v2",
        packet=packet,
        base=base,
        findings=findings,
        review=review,
        prior=prior,
        linked_thoughts=thoughts,
    )
    root = folder / "verified-menu-v1" / request_identity(contract)
    run.save(root / "discovery-contract.json", contract)
    base = validate(base, packet)
    fallback = base
    proofs = {
        cert
        for cert, sides in zip(current_join_certificates(packet, base), joins(base))
        if any(
            (f["out_ms"], f["in_ms"]) == (sides[0]["end_ms"], sides[1]["start_ms"])
            and clear_join(f)
            and realizes_transition(f, sides[1], packet.get("export_rate", 60))
            and not f.get("arrival_black_lead")
            for f in findings
        )
    }

    def try_restore(plan, pair):
        try:
            return validate(restore_gap(plan, packet, pair), packet)
        except ValueError:
            return None

    def is_retry_locked(pair):
        return any(s["start_ms"] < pair[1] and pair[0] < s["end_ms"] for s in packet.get("retry_omissions", []))

    def repair_survivor(plan, pair, finding):
        # Try bounded legal menu choices, preserving substantial or retry-locked omissions.
        locked = is_retry_locked(pair)
        try:
            options = outer_pairs(packet, plan, finding, source, [pair, *prior])
        except ValueError as exc:
            return None, str(exc)
        ranked = sorted(options, key=lambda item: max(abs(item[0] - pair[0]), abs(item[1] - pair[1])))
        if locked:
            candidates = ranked[:6]
        else:
            candidates = [item for item in ranked if max(abs(item[0] - pair[0]), abs(item[1] - pair[1])) <= 3000][:3]
        if not candidates:
            return None, "no bounded timing option"
        last_reason = "timing option failed source or cut-benefit comparison"
        for new in candidates:
            try:
                moved = move_pair(plan, packet, pair, new)
                assert_changed_audio_edges(plan, moved, packet, source)
                i = gap_index(moved, new)
                left, _, right = moved["sections"][i : i + 3]
                checked, ok = assess_outer_pair(
                    run,
                    moved,
                    packet,
                    root / "surviving-repair" / request_identity(moved),
                    left,
                    right,
                    moved_arrival=new[1] != pair[1],
                )
                if (
                    not ok
                    or checked.get("cut_benefit", {}).get("decision") == "prefer_continuous"
                    or (not locked and new[1] - new[0] < pair[1] - pair[0] and not worthwhile(checked))
                ):
                    last_reason = "timing option failed source or cut-benefit comparison"
                    continue
                moved = validate(compile_join_transitions(moved, [checked]), packet)
                if not realizes_transition(checked, moved["sections"][i + 2], packet.get("export_rate", 60)):
                    last_reason = "timing option cannot realize transition"
                    continue
                proofs.add(
                    next(
                        cert
                        for cert, (outgoing, incoming) in zip(current_join_certificates(packet, moved), joins(moved))
                        if (outgoing["end_ms"], incoming["start_ms"]) == new
                    )
                )
                return moved, "verified timing repair"
            except ValueError as exc:
                last_reason = str(exc)
        return None, last_reason

    restoration_reasons = {}
    attempted = set()

    def check_restoration(plan, protected=()):
        # Each step consumes one original omission. Certificates bind both
        # retained windows, so an adjacent merge forces a fresh assessment.
        remaining = {(a["end_ms"], b["start_ms"]) for a, b in joins(plan)}
        restored_pairs = []
        failures = {}
        repairs = 0
        while (
            failed := verify_survivors(run, packet, plan, proofs, root / "surviving-joins", failures=failures)
        ) is not None:
            if failed in protected:
                return plan, restored_pairs, failed
            if failed not in remaining:
                raise EditorialConversationBlocked(f"Restoration made no progress at {failed}")
            remaining.remove(failed)
            left_i, right_i = gap_span(plan, failed)
            attempt_key = (failed, plan["sections"][left_i]["start_ms"], plan["sections"][right_i]["end_ms"])
            reason = "fresh assessment failed"
            if (
                (failed[1] - failed[0] >= 30_000 or is_retry_locked(failed))
                and attempt_key not in attempted
                and repairs < 3
            ):
                attempted.add(attempt_key)
                moved, reason = repair_survivor(plan, failed, failures[failed])
                if moved is not None:
                    repairs += 1
                    new_pairs = {(left["end_ms"], r["start_ms"]) for left, r in joins(moved)}
                    (new_pair,) = new_pairs - {(left["end_ms"], r["start_ms"]) for left, r in joins(plan)}
                    new_left_i, new_right_i = gap_span(moved, new_pair)
                    attempted.add(
                        (new_pair, moved["sections"][new_left_i]["start_ms"], moved["sections"][new_right_i]["end_ms"])
                    )
                    remaining.add(new_pair)
                    plan = moved
                    continue
            restoration_reasons[failed] = reason
            if is_retry_locked(failed):
                return plan, restored_pairs, None
            try:
                plan = validate(restore_gap(plan, packet, failed), packet)
            except ValueError as exc:
                raise EditorialConversationBlocked(f"Cannot restore surviving gap {failed}: {exc}") from exc
            restored_pairs.append(failed)
        return plan, restored_pairs, None

    judgments = {(j["out_ms"], j["in_ms"]): j for j in review["join_judgments"]}
    menus = []
    candidates = {}
    for n, target in enumerate(targets):
        pair = target["out_ms"], target["in_ms"]
        locked_retry = any(
            s["start_ms"] < pair[1] and pair[0] < s["end_ms"] for s in packet.get("retry_omissions", [])
        )
        restored = try_restore(base, pair)
        if fallback is base:
            fallback = restored if restored is not None else (base if locked_retry else None)
        elif fallback is not None:
            if restored is not None:
                fallback = try_restore(fallback, pair)
            elif not locked_retry:
                fallback = None
        i, _ = gap_span(base, pair)
        rejections = [dict(kind="rejected_pair", out_ms=a, in_ms=b) for a, b in dict.fromkeys([pair, *prior])]
        if target.get("arrival_black_lead"):
            lead = target["arrival_black_lead"]
            end = lead.get("first_non_black_ms")
            if end is not None:
                rejections.append(dict(kind="observed_black_interval", start_ms=pair[1], end_ms=end))
        hint_keys = ("suggested_out_boundary_id", "suggested_in_boundary_id")
        hint_ids = {key: judgments[pair].get(key) for key in hint_keys}
        hint_report = {}
        if any(value is not None for value in hint_ids.values()):
            options = outer_pairs(
                packet, base, dict(target, **hint_ids), source, [pair, *prior], hint_report=hint_report
            )
        else:
            options = outer_pairs(packet, base, target, source, [pair, *prior])
        hinted_pair = hint_report.get("pair") if not hint_report.get("reason") else None

        def reject_hint(reason, **evidence):
            rejections.append(dict(kind="reviewer_hint", pair=hinted_pair, reason=reason, **hint_ids, **evidence))

        if hint_report.get("reason"):
            reject_hint(hint_report["reason"])

        def prepare(new):
            a, b = new
            is_hint = new == hinted_pair
            if any(
                max(pair[0], lock["start_ms"]) < min(pair[1], lock["end_ms"])
                and (a > lock["start_ms"] or b < lock["end_ms"])
                for lock in packet.get("retry_omissions", [])
            ):
                if is_hint:
                    reject_hint("Reviewer hint would shorten a locked retry omission")
                return None
            try:
                moved = move_pair(base, packet, pair, new)
                assert_changed_audio_edges(base, moved, packet, source)
            except ValueError as exc:
                if not is_hint:
                    raise
                reject_hint(str(exc))
                return None
            left, _, right = moved["sections"][i : i + 3]
            fid = f"join-{n}-{left['end_id']}-{right['start_id']}"
            return a, b, moved, left, right, fid

        def assess(candidate):
            a, b, moved, left, right, fid = candidate
            try:
                finding, ok = assess_outer_pair(
                    run, moved, packet, root / "pairs" / fid, left, right, moved_arrival=b != pair[1]
                )
                moved = compile_join_transitions(moved, [finding])
            except ValueError as exc:
                if (a, b) != hinted_pair:
                    raise
                return dict(kind="assessed_pair", out_ms=a, in_ms=b, reason=str(exc)), None
            left, _, right = moved["sections"][i : i + 3]
            if (
                not ok
                or not realizes_transition(finding, right, packet.get("export_rate", 60))
                or finding.get("cut_benefit", {}).get("decision") == "prefer_continuous"
                or ((a, b) == hinted_pair and not worthwhile(finding))
            ):
                return dict(kind="assessed_pair", out_ms=a, in_ms=b, finding=finding), None
            certs = current_join_certificates(packet, moved)
            proof = next(
                cert
                for cert, (outgoing, incoming) in zip(certs, joins(moved))
                if (outgoing["end_ms"], incoming["start_ms"]) == (a, b)
            )
            units, events, affected = changed_ids(packet, base, pair, (a, b))
            audits = [
                u["start_id"]
                for u in base["entry_context_audits"]
                if u["start_id"] in {left["start_id"], base["sections"][i + 2]["start_id"]}
            ]
            preferred = finding.get("evidence_frame_ids", []) + [
                audit.get("entry_value", {}).get("event_frame_id") for audit in moved["entry_context_audits"]
            ]
            cues = {section["start_id"]: entry_cues(packet, section, preferred) for section in (left, right)}
            return dict(
                option_id=fid,
                out_ms=a,
                in_ms=b,
                windows=[[left["start_ms"], a], [b, right["end_ms"]]],
                assessment=finding,
                entry_cues=cues,
                affected_ledger_ids=units,
                affected_audit_ids=audits,
                changed_events=events,
                changed_thoughts=affected,
                newly_kept=[[x, y] for x, y in ((pair[0], a), (b, pair[1])) if x < y],
                newly_omitted=[[x, y] for x, y in ((a, pair[0]), (pair[1], b)) if x < y],
            ), proof

        prepared = [candidate for option in options if (candidate := prepare(option)) is not None]
        with ThreadPoolExecutor(max_workers=2) as pool:
            assessed = list(pool.map(assess, prepared))
        hint_verified = any(
            (row["out_ms"], row["in_ms"]) == hinted_pair and proof is not None for row, proof in assessed
        )
        if hinted_pair is not None and not hint_verified and (backup := hint_report.get("backup_pair")):
            if (candidate := prepare(backup)) is not None:
                assessed.append(assess(candidate))
        opts = []
        for result, proof in assessed:
            if proof is None:
                if (result["out_ms"], result["in_ms"]) == hinted_pair:
                    reason = result.get("reason", "Reviewer hint failed motion, transition or cut-benefit verification")
                    reject_hint(reason, finding=result.get("finding"))
                else:
                    rejections.append(result)
            else:
                opts.append(result)
                candidates[result["option_id"]] = result
                proofs.add(proof)
        menus.append(
            dict(
                target=pair,
                locked=dict(
                    section_ids=[s["start_id"] for s in base["sections"][:i] + base["sections"][i + 3 :]],
                    arrival=pair[1]
                    if target["arrival_status"] == "present" and not target.get("arrival_black_lead")
                    else None,
                    ledger_ids=[
                        u["id"]
                        for u in base["unit_ledger"]
                        if all(u["id"] not in o["affected_ledger_ids"] for o in opts)
                    ],
                    audit_ids=[
                        u["start_id"]
                        for u in base["entry_context_audits"]
                        if all(u["start_id"] not in o["affected_audit_ids"] for o in opts)
                    ],
                ),
                rejections=rejections,
                verified_options=opts,
                fallback=(
                    dict(option_id="restore_gap")
                    if restored is not None
                    else (dict(option_id="keep_locked_retry") if locked_retry and not opts else None)
                ),
            )
        )
    menu = dict(
        version="verified-menu-v1",
        source_id=packet["source_id"],
        owner_scope_ms=packet["scope_ms"],
        rate=packet.get("export_rate", 60),
        base_plan_hash=request_identity(base),
        targets=menus,
        uncertain_thought_ids=[t["id"] for t in thoughts if not t["resolved"]],
    )
    menu["menu_hash"] = request_identity(menu)
    run.save(root / "menu.json", menu)
    turns = []
    chosen = []
    cascaded = []
    plan = fallback
    if any(not m["fallback"] and not m["verified_options"] for m in menus):
        raise EditorialConversationBlocked("No verified option or valid restoration for target")
    if candidates:
        original_job = make_job(packet)
        schema = original_job["schema"]["properties"]
        choices = {}
        for n, m in enumerate(menus):
            choices[str(n)] = object_schema(
                dict(
                    option_id=dict(
                        type="string",
                        enum=([m["fallback"]["option_id"]] if m["fallback"] else [])
                        + [o["option_id"] for o in m["verified_options"]],
                    ),
                    ledger=dict(type="array", items=schema["unit_ledger"]["items"]),
                    audits=dict(type="array", items=schema["entry_context_audits"]["items"]),
                    reasons=dict(type="array", items=dict(type="string")),
                )
            )
        job = dict(
            operation="verified-menu-selection",
            model=original_job.get("model", "gpt-6.1-sol"),
            reasoning_effort="medium",
            images=[],
            schema=object_schema(choices),
            prompt="Choose one verified pair or restore_gap per target. Return replacements only for affected ledger/audit "
            "IDs, and three updated section reasons (left keep, gap, right keep) for a verified pair. For a moved "
            "arrival use the new start ID for that audit. For restore_gap return empty lists. Preserve source "
            "meaning and citations. "
            + ENTRY_VALUE_RULES
            + " Full base plan and compact source evidence follow.\n"
            + json.dumps(
                dict(
                    menu=menu,
                    base=base,
                    evidence=packet["evidence"],
                    boundaries=packet["boundaries"],
                    thoughts=packet.get("speech_thoughts"),
                    issues=review["issues"],
                ),
                ensure_ascii=False,
            ),
        )
        destination = root / "selection" / request_identity(dict(menu=menu["menu_hash"], job=job))
        selection = run.inspect(job, destination)
        turns.append("menu-selection")
        proposed = base
        try:
            for n, m in enumerate(menus):
                reply = selection[str(n)]
                option = reply["option_id"]
                pair = m["target"]
                if option == "keep_locked_retry":
                    if not m["fallback"] or m["fallback"].get("option_id") != "keep_locked_retry":
                        raise ValueError("Locked retry retention outside verified menu")
                    continue
                if option == "restore_gap":
                    if not m["fallback"]:
                        raise ValueError("Restoration outside verified menu")
                    if reply["ledger"] or reply["audits"] or reply["reasons"]:
                        raise ValueError("Restoration accepts no metadata overrides")
                    proposed = restore_gap(proposed, packet, pair)
                    continue
                opt = next((o for o in m["verified_options"] if o["option_id"] == option), None)
                if opt is None:
                    raise ValueError("Choice outside verified menu")
                i, _ = gap_span(proposed, pair)
                proposed = move_pair(proposed, packet, pair, (opt["out_ms"], opt["in_ms"]))
                left, _, right = proposed["sections"][i : i + 3]
                for field, updates, key, allowed in (
                    ("unit_ledger", reply["ledger"], "id", opt["affected_ledger_ids"]),
                    ("entry_context_audits", reply["audits"], "start_id", [left["start_id"], right["start_id"]]),
                ):
                    rows = {r[key]: r for r in proposed[field]}
                    if len({r[key] for r in updates}) != len(updates):
                        raise ValueError("Duplicate recovery metadata identity")
                    for row in updates:
                        if row[key] not in allowed or row[key] not in rows:
                            raise ValueError("Selection changed a locked identity")
                        rows[row[key]] = row
                    proposed[field] = list(rows.values())
                if len(reply["reasons"]) != 3:
                    raise ValueError("Incomplete section rationale")
                for section, reason in zip(proposed["sections"][i : i + 3], reply["reasons"]):
                    section["reason"] = reason
                proposed = compile_join_transitions(proposed, [opt["assessment"]])
                chosen.append(option)
            windows = {
                (left["start_ms"], left["end_ms"], right["start_ms"], right["end_ms"])
                for left, right in joins(proposed)
            }
            for option in chosen:
                left_window, right_window = candidates[option]["windows"]
                if (*left_window, *right_window) not in windows:
                    raise ValueError("Adjacent selections changed a verified retained window")
            assert_changed_audio_edges(base, proposed, packet, source)
            try:
                plan = validate(proposed, packet)
            except ValueError as exc:
                repaired = correct_entry_values(run, packet, proposed, chosen, candidates, job, destination, exc)
                if repaired is None:
                    raise
                turns.append("entry-pacing-correction")
                plan = validate(repaired, packet)
        except ValueError as exc:
            run.save(destination / "target-rejection.json", dict(reason=str(exc)))
            chosen = []
            plan = fallback
        if chosen:
            selected_pairs = {(candidates[o]["out_ms"], candidates[o]["in_ms"]) for o in chosen}
            if any(reply["option_id"] == "restore_gap" for reply in selection.values()):
                plan, cascaded, failed = check_restoration(plan, selected_pairs)
            else:
                failed = verify_survivors(run, packet, plan, proofs, root / "surviving-joins")
            if failed in selected_pairs:
                run.save(destination / "target-rejection.json", dict(pair=failed, reason="updated presentation failed"))
                chosen = []
                plan = fallback
            elif failed:
                raise EditorialConversationBlocked("An unaffected join failed revalidation")
        if chosen:
            review_job = dict(
                operation="verified-menu-review",
                model="gpt-6.1-terra",
                reasoning_effort="medium",
                images=[],
                schema=object_schema(
                    dict(
                        decision=dict(
                            type="string", enum=["accept", "target_failure", "unrelated_defect", "missing_context"]
                        ),
                        reason=dict(type="string"),
                    )
                ),
                prompt="Review the actual selected plan against source evidence and the original review. "
                "Return target_failure only for a defect removed by restoring the target gap.\n"
                + json.dumps(
                    dict(
                        plan=plan,
                        selection=chosen,
                        menu=menu,
                        issues=review["issues"],
                        events=packet.get("event_context"),
                        speech=packet.get("semantic_speech"),
                    ),
                    ensure_ascii=False,
                ),
            )
            verdict = run.inspect(review_job, destination / "review" / request_identity(review_job))
            turns.append("review")
            if verdict["decision"] == "target_failure":
                chosen = []
                plan = fallback
            elif verdict["decision"] == "unrelated_defect" and any(
                (m.get("fallback") or {}).get("option_id") == "keep_locked_retry" for m in menus
            ):
                pass
            elif verdict["decision"] != "accept":
                raise EditorialConversationBlocked(str(verdict))
    if plan is None:
        raise EditorialConversationBlocked("Rejected selection has no valid restoration")
    if not chosen:
        plan, cascaded, _ = check_restoration(plan)
    result = dict(
        plan=plan,
        turns=turns,
        review_gate="verified-menu-v1",
        conversations=int(bool(turns)),
        selection=chosen or ["restore_gap"],
        menu_hash=menu["menu_hash"],
        review_issues=[],
        contract_failures=[],
        episode_choices=[],
    )
    if cascaded:
        result["restored_surviving_gaps"] = cascaded
        result["restoration_reasons"] = [dict(pair=pair, reason=restoration_reasons[pair]) for pair in cascaded]
    run.save(root / "resolution.json", result)
    return result
