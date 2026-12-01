"""Eight-worker context validation after planning, before the existing review."""

from concurrent.futures import ThreadPoolExecutor
import hashlib
import json
import time

from .run_full import classify
from subtitler.editorial_omission_review import MODEL, VERSION, REVIEW_POLICY, cases, questions, finding


def check(run, plan, packet, context, folder):
    started = time.monotonic()
    bound = dict(version=VERSION, source_id=packet["source_id"], plan=plan)
    digest = hashlib.sha256(json.dumps(bound, sort_keys=True, ensure_ascii=False).encode()).hexdigest()
    target = folder / digest[:16]
    inputs = cases(plan, packet, context)

    def inspect(case):
        response = None
        if case["eligible"]:
            response = classify(
                target / case["id"],
                case["frames"],
                questions(),
                json.dumps(case["material"], ensure_ascii=False, separators=(",", ":")),
                budget=run.BUDGET,
                model=MODEL,
            )
        return dict(finding=finding(case, response), eligible=case["eligible"], response=response)

    with ThreadPoolExecutor(max_workers=8) as pool:
        reports = list(pool.map(inspect, inputs))
    run.save(
        target / "audit.json",
        dict(
            binding=bound,
            input_sha256=digest,
            reports=reports,
            elapsed_sec=time.monotonic() - started,
            manual_corrections=False,
            max_workers=8,
            coverage="Internal proposed gaps only; leading/trailing omissions and unknown checks remain for Sol review.",
        ),
    )
    return dict(
        policy=REVIEW_POLICY,
        findings=[r["finding"] for r in reports],
        coverage="Internal proposed gaps; this does not certify selection value or unexamined material.",
    )
