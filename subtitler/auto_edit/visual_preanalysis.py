"""Eight-worker proactive Decider substitution before the editor's first prompt."""

from concurrent.futures import ThreadPoolExecutor
import json
import time

from .run_full import classify
from subtitler.editorial_deferred_context import deferred_view
from subtitler.editorial_evidence_handoff import passthrough, windows
from subtitler.editorial_visual_preanalysis import (
    MODEL,
    VERSION,
    preanalysis_questions,
    preanalysis_report,
    preanalysis_view,
)


def prepare(run, packet, folder):
    started = time.monotonic()
    groups = windows(packet, window_ms=28000)

    def inspect(window):
        if window["protected"] or len(window["frames"]) < 2:
            return passthrough(window)
        # Target images alone use the entire eight-image budget. No unrelated
        # recurrence references or source speech are needed for visual claims.
        window = dict(
            window,
            references=[],
            context={k: window["context"][k] for k in ["source_id", "scope_ms", "target_frame_ids", "authority"]},
        )
        response = classify(
            folder / window["id"],
            window["frames"],
            preanalysis_questions(window),
            json.dumps(run.model_values(window["context"]), ensure_ascii=False, separators=(",", ":")),
            budget=run.BUDGET,
            model=MODEL,
        )
        result = preanalysis_report(window, response)
        run.save(folder / window["id"] / "report.json", result)
        return result

    with ThreadPoolExecutor(max_workers=8) as pool:
        records = list(pool.map(inspect, groups))
    base = deferred_view(packet) if run.CONFIG.get("planner_context", "deferred") == "deferred" else packet
    view = preanalysis_view(packet, base, records)
    from .preanalysis_facts import prepare as prepare_facts

    view = prepare_facts(run, packet, view, folder / "source-facts")
    from .object_action_preanalysis import prepare as prepare_actions

    view = prepare_actions(run, packet, view, folder / "object-actions")
    if run.CONFIG.get("planner_speech_links", False):
        from .speech_link_preanalysis import prepare as prepare_links

        view = prepare_links(run, packet, view, folder / "speech-links")
    run.save(
        folder / "reports.json",
        dict(
            version=VERSION,
            model=MODEL,
            records=records,
            elapsed_sec=time.monotonic() - started,
            max_workers=8,
            input_images=len(base["frames"]),
            output_images=len(view["frames"]),
        ),
    )
    run.save(folder / "planner-view.json", view)
    return view
