"""Source-bound Decider comparison of whole-activity editorial alternatives."""

import hashlib
import json
import time

from .run_full import classify
from subtitler.editorial_activity_choices import MODEL, task, questions, report, assessed_view


def prepare(run, packet, base, folder):
    started = time.monotonic()
    value = task(packet)
    context = {k: v for k, v in value.items() if k != "frames"}
    response = classify(
        folder / "decision",
        value["frames"],
        questions(value),
        json.dumps(context, ensure_ascii=False, separators=(",", ":")),
        budget=run.BUDGET,
        model=MODEL,
    )
    result = report(value, response)
    result.update(
        elapsed_sec=time.monotonic() - started,
        manual_corrections=False,
        input_sha256=hashlib.sha256(json.dumps(packet, sort_keys=True, ensure_ascii=False).encode()).hexdigest(),
    )
    run.save(folder / "audit.json", result)
    view = assessed_view(packet, base, result)
    run.save(folder / "planner-view.json", view)
    return view
