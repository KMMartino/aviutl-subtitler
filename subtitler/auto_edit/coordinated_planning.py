"""Canonical content drafts, neighboring coordination, then unchanged join checks."""

from concurrent.futures import ThreadPoolExecutor, as_completed
import json
import time

from subtitler.editorial_concurrency import SOL_WORKERS
from subtitler.editorial_entry_pacing import neighbor_omissions
from subtitler.editorial_project import EDITORIAL_STAGE_VERSIONS
from subtitler.editorial_run_metrics import measure


def parallel(run, owners, callback):
    results, failures = {}, []
    with ThreadPoolExecutor(max_workers=SOL_WORKERS) as pool:
        jobs = {pool.submit(callback, i): i for i in owners}
        for future in as_completed(jobs):
            index = jobs[future]
            try:
                results[index] = future.result()
            except Exception as error:
                failures.append(
                    dict(owner=index, category=getattr(error, "category", type(error).__name__), reason=str(error))
                )
    if failures:
        run.save(run.ROOT / "local-planning-failures.json", dict(completed=sorted(results), blocked=failures))
        raise RuntimeError("Local planning blocked: " + json.dumps(failures, ensure_ascii=False))
    return results


def whole_omission(item):
    return (
        (item["packet"].get("retry_whole") or item["packet"].get("macro_culling", {}).get("decision") == "omit_whole")
        and item["draft"].get("continuation_status") == "sufficient_context"
        and all(s["treatment"] == "remove" for s in item["draft"]["sections"])
    )


def finish(run, iteration, snapshots):
    """No coordinated proposal is accepted without the normal downstream local checks."""

    def owner(index):
        item = snapshots[index]
        if whole_omission(item):
            return iteration.finish_omitted(index, item["packet"], item["draft"], run.ROOT / "local" / f"{index:03}")
        return iteration.plan_prepared(
            index, item["packet"], item["view"], run.ROOT / "local" / f"{index:03}", initial_candidate=item["draft"]
        )

    plans = parallel(run, snapshots, owner)
    return dict(owners=[dict(owner=i, readiness=plans[i]["continuation_status"]) for i in sorted(plans)])


def timing_start(run):
    journals = [run.ROOT / name for name in ("component-timings.jsonl", "request-timings.jsonl")]
    return time.monotonic(), [(p, p.stat().st_size if p.exists() else 0) for p in journals]


def record_timing(run, start, component, local_hits, status):
    """Separate fresh requests, lower-level cache reuse, and deterministic local work."""
    started, journals = start
    elapsed = time.monotonic() - started
    inspections, requests, reused = 0, 0, local_hits
    for journal, offset in journals:
        if not journal.exists():
            continue
        with journal.open("rb") as stream:
            stream.seek(offset)
            for line in stream:
                row = json.loads(line)
                if row.get("invocation") != getattr(run, "INVOCATION_ID", "standalone"):
                    continue
                if journal.name == "request-timings.jsonl":
                    requests += 1
                elif row.get("component") == "inspection":
                    if row.get("disposition") == "submitted":
                        inspections += 1
                    elif row.get("disposition") in ("cache_hit", "recovered"):
                        reused += 1
    submitted = max(requests, inspections)
    mode = ("mixed" if reused else "cold") if submitted else ("replay" if reused else "local_only")
    path = run.ROOT / "local-planning-components.json"
    summary = run.load(path) if path.exists() else {}
    for key in ("initial_drafts_sec", "coordination_sec", "local_checks_sec"):
        if key in summary:
            summary.setdefault("legacy_unclassified", {})[key] = summary.pop(key)
    profiles = summary.setdefault("component_timings", {}).setdefault(component, {})
    profiles[mode] = dict(elapsed_sec=elapsed, submitted=submitted, reused=reused)
    profiles["latest_mode"] = mode
    summary["status"] = status
    run.save(path, summary)


def plan_snapshots(run, iteration, snapshots):
    """Shared entry point for full runs and source-bound frozen-draft comparisons."""
    from .shared_draft_board import coordinate

    started = timing_start(run)
    with measure(run.ROOT, getattr(run, "INVOCATION_ID", "standalone"), "draft_coordination", owners=len(snapshots)):
        coordinated = coordinate(run, iteration, snapshots, run.ROOT / "shared-board")
    board_path = run.ROOT / "shared-board/resolved.json"
    groups = run.load(board_path)["groups"] if board_path.exists() else []
    record_timing(run, started, "coordination", sum(g["local_cache_hits"] for g in groups), "checking_joins")
    started = timing_start(run)

    def controllers():
        return {
            i: {
                p: p.stat().st_mtime_ns
                for p in (run.ROOT / "local" / f"{i:03}" / "conversation").glob("input-*/outcome.json")
            }
            for i, item in coordinated.items()
            if item["packet"]["treatment_route"].get("route") != "cutscene" and not whole_omission(item)
        }

    before = controllers()
    with measure(run.ROOT, getattr(run, "INVOCATION_ID", "standalone"), "local_join_checks", owners=len(coordinated)):
        result = finish(run, iteration, coordinated)
    reused = sum(bool(paths) and paths == before[i] for i, paths in controllers().items())
    record_timing(run, started, "local_checks", reused, "complete")
    return result


def main(run, iteration, visual, speech, shared, *, macro=None):
    if macro and (
        macro["source_id"] != run.SID
        or [r["unit_id"] for r in macro["decisions"]] != [u["id"] for u in shared["units"]]
    ):
        raise ValueError("Macro decisions do not match the planning source roster")
    from subtitler.editorial_retry_culling import main as retry_prepass
    from subtitler.editorial_context_recovery import request_identity

    retries = retry_prepass(run, shared, speech)
    # Bind all safety/projection inputs once per source, before parallel drafts.
    source_binding = (
        request_identity(
            dict(
                version=1,
                shared=shared,
                speech=speech,
                visual=visual,
                meaning=run.load(run.ROOT / "meaning/validated.json"),
                features=run.load(run.ROOT / "features/combined.json"),
            )
        )
        if retries
        else None
    )
    cached = set()

    def preflight(index):
        folder = run.ROOT / "local" / f"{index:03}"
        path = folder / "initial-draft.json"
        unit = shared["units"][index]
        decision = macro["decisions"][index] if macro else None
        retry = retries.get(unit.get("id"))
        binding = request_identity(dict(source=source_binding, retry=retry, macro=decision)) if retry else None
        work = folder / ("retry-" + binding) if binding else folder
        effective, saved, omitted, retry_packet = decision, None, None, None
        if path.exists():
            saved = run.load(path)
            if (
                saved.get("planning_contract_version") != EDITORIAL_STAGE_VERSIONS["action_planning"]
                or saved.get("macro_input", saved["packet"].get("macro_culling")) != decision
                or saved.get("retry_binding") != binding
            ):
                saved = None
        if saved is not None:
            effective = saved["packet"].get("macro_culling")
            is_omitted = bool(whole_omission(saved))
        elif decision and decision["decision"] == "omit_whole":
            try:
                packet = iteration.base_owner_packet(index, unit, shared, visual, speech)
                omitted = iteration.omitted_snapshot(index, packet, decision)
            except ValueError as error:
                effective = dict(
                    decision,
                    decision="plan_normally",
                    forced_plan_reason=str(error),
                    retention_basis_ja=unit["purpose_ja"],
                    forgone_ja="",
                )
            is_omitted = omitted is not None
        else:
            is_omitted = False
        if retry and saved is None and not is_omitted and len(shared["units"]) > 1:
            retry_packet = iteration.prepare_retry_packet(index, unit, shared, visual, speech, work, retry)
            is_omitted = retry_packet["retry_whole"]
        return dict(
            work=work,
            decision=decision,
            effective=effective,
            retry=retry,
            binding=binding,
            saved=saved,
            omitted=omitted,
            retry_packet=retry_packet,
            is_omitted=is_omitted,
        )

    def _omitted_pair(flags):
        return (bool((flags or {}).get("left_neighbor_omitted")), bool((flags or {}).get("right_neighbor_omitted")))

    def draft(index):
        folder = run.ROOT / "local" / f"{index:03}"
        path = folder / "initial-draft.json"
        state = prepared[index]
        saved, omitted = state["saved"], state["omitted"]
        hints = neighbor_omissions(index, roster)
        if saved is not None and _omitted_pair(saved["packet"].get("neighbor_omissions")) == _omitted_pair(hints):
            cached.add(index)
            return saved
        if omitted is not None or (saved is not None and saved["packet"].get("macro_thin")):
            item = omitted if omitted is not None else saved
            item["packet"]["neighbor_omissions"] = hints
            item["view"]["neighbor_omissions"] = hints
        else:
            kwargs = dict(macro=state["effective"]) if state["effective"] else {}
            if state["retry"]:
                kwargs.update(retry=state["retry"], folder=state["work"])
                if state["retry_packet"] is not None:
                    kwargs["retry_packet"] = state["retry_packet"]
            if any(hints.values()):
                kwargs["neighbor_omissions"] = hints
            packet, view = iteration.prepare_owner(index, shared["units"][index], shared, visual, speech, **kwargs)
            if packet.get("retry_whole"):
                item = iteration.omitted_snapshot(
                    index, packet, dict(decision="omit_whole", forgone_ja=packet["retry_omissions"][0]["reason"])
                )
            else:
                item = iteration.draft_prepared(index, packet, view, state["work"])
        if state["retry"]:
            item["retry_binding"] = state["binding"]
        item["macro_input"] = state["decision"]
        item["planning_contract_version"] = EDITORIAL_STAGE_VERSIONS["action_planning"]
        run.save(path, item)
        return item

    started = timing_start(run)
    with measure(run.ROOT, getattr(run, "INVOCATION_ID", "standalone"), "local_drafts", owners=len(shared["units"])):
        indices = range(len(shared["units"]))
        prepared = parallel(run, indices, preflight)
        roster = {
            i: ((unit["start_ms"], unit["end_ms"]), prepared[i]["is_omitted"], prepared[i]["is_omitted"])
            for i, unit in enumerate(shared["units"])
        }
        snapshots = parallel(run, indices, draft)
    record_timing(run, started, "initial_drafts", len(cached), "coordinating")
    return plan_snapshots(run, iteration, snapshots)
