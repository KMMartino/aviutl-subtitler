"""Source-bound, eight-worker Decider speech-reference prepass."""

from concurrent.futures import ThreadPoolExecutor
import hashlib
import json
import time

from .run_full import classify
from subtitler.editorial_speech_links import MODEL, VERSION, tasks, questions, report, linked_view


def prepare(run, packet, base_view, folder):
    started = time.monotonic()
    inputs = tasks(packet)

    def inspect(task):
        context = {k: v for k, v in task.items() if k != "frames"}
        response = classify(
            folder / task["speech"]["id"],
            task["frames"],
            questions(task),
            json.dumps(context, ensure_ascii=False, separators=(",", ":")),
            budget=run.BUDGET,
            model=MODEL,
        )
        return report(task, response)

    with ThreadPoolExecutor(max_workers=8) as pool:
        reports = list(pool.map(inspect, inputs))
    run.save(
        folder / "audit.json",
        dict(
            version=VERSION,
            model=MODEL,
            max_workers=8,
            source_id=packet["source_id"],
            scope_ms=packet["scope_ms"],
            reports=reports,
            input_sha256=hashlib.sha256(json.dumps(packet, sort_keys=True, ensure_ascii=False).encode()).hexdigest(),
            elapsed_sec=time.monotonic() - started,
            manual_corrections=False,
        ),
    )
    view = linked_view(packet, base_view, reports)
    run.save(folder / "planner-view.json", view)
    return view
