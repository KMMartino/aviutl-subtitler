"""Inspect source props before planning, using eight-image Decider batches."""

from concurrent.futures import ThreadPoolExecutor
import hashlib
import json
import time

from .run_full import classify
from subtitler.editorial_object_actions import (
    MODEL,
    VERSION,
    scan_batches,
    scan_questions,
    scan_rows,
    action_candidates,
    detail_times,
    detail_questions,
    action_report,
    action_view,
)


def prepare(run, packet, base_view, folder):
    started = time.monotonic()
    binding = dict(
        source_id=packet["source_id"],
        scope_ms=packet["scope_ms"],
        limitation="Source visual samples only. No source words, cut decisions, or negative absence claims.",
    )
    context = json.dumps(binding, separators=(",", ":"))
    batches = scan_batches(packet)

    def scan(item):
        i, frames = item
        response = classify(
            folder / "scan" / f"{i:03}", frames, scan_questions(frames), context, budget=run.BUDGET, model=MODEL
        )
        return scan_rows(frames, response)

    with ThreadPoolExecutor(max_workers=8) as pool:
        rows = [r for group in pool.map(scan, enumerate(batches)) for r in group]
    candidates = action_candidates(rows)

    # Extraction owns the shared two-worker I/O ceiling. Calls still share BUDGET;
    # eight Decider workers never create another global model budget.
    def detail(item):
        i, candidate = item
        frames = [
            run.frame(t, prefix="object-action-detail")
            for t in detail_times(candidate, packet["scope_ms"], packet.get("export_rate", 60))
        ]
        response = classify(
            folder / "detail" / f"{i:03}", frames, detail_questions(frames), context, budget=run.BUDGET, model=MODEL
        )
        report = action_report(packet, candidate, frames, response)
        run.save(folder / "detail" / f"{i:03}" / "report.json", report)
        return report

    with ThreadPoolExecutor(max_workers=8) as pool:
        reports = list(pool.map(detail, enumerate(candidates)))
    run.save(
        folder / "audit.json",
        dict(
            version=VERSION,
            **binding,
            scan=rows,
            reports=reports,
            input_sha256=hashlib.sha256(json.dumps(packet, sort_keys=True, ensure_ascii=False).encode()).hexdigest(),
            model=MODEL,
            max_workers=8,
            elapsed_sec=time.monotonic() - started,
            no_detection_means="unresolved coverage, not proof of no object actions",
        ),
    )
    view = action_view(packet, base_view, reports)
    run.save(folder / "planner-view.json", view)
    return view
