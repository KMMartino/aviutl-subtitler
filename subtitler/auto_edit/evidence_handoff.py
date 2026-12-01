"""Reusable planner handoff adapter under the canonical request pool."""

from concurrent.futures import ThreadPoolExecutor
import json

from .run_full import classify
from subtitler.editorial_evidence_handoff import VERSION, image_candidate, passthrough, questions, report, windows


def prepare(run, packet, folder, *, profile="combined"):
    groups = windows(packet)

    def inspect(window):
        if profile == "images" and not image_candidate(window):
            return passthrough(window)
        images = list({f["id"]: f for f in window["frames"] + window["references"]}.values())
        response = classify(
            folder / window["id"],
            images,
            questions(window),
            json.dumps(run.model_values(window["context"]), ensure_ascii=False, separators=(",", ":")),
            budget=run.BUDGET,
        )
        record = report(window, response)
        run.save(folder / window["id"] / "report.json", record)
        return record

    with ThreadPoolExecutor(max_workers=4) as pool:
        records = list(pool.map(inspect, groups))
    run.save(
        folder / "reports.json",
        dict(
            version=VERSION,
            profile=profile,
            source_id=packet["source_id"],
            scope_ms=packet["scope_ms"],
            records=records,
        ),
    )
    return records


def planning_view(run, packet, folder):
    from .visual_preanalysis import prepare as preanalyse

    return preanalyse(run, packet, folder)
