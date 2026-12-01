"""Canonical, source-bound factual reference-image selection; never a fact rewrite."""

from concurrent.futures import ThreadPoolExecutor
import hashlib
import json

from .run_full import classify
from subtitler.editorial_fact_anchor import anchor_question, candidates, selected_anchor
from subtitler.editorial_canonical_profile import DECISION_WORKERS
from .run_full import DECISION_MODEL


def fingerprint(plans):
    records = []
    for owner, plan, packet in plans:
        for s in plan["sections"]:
            if s["treatment"] != "narrate":
                continue
            fact_rows = []
            for fact in s.get("facts", []):
                cands = candidates(fact, s, packet.get("frames", []))
                cand_rows = [dict(id=f["id"], source_ms=f["source_ms"], sha256=f.get("sha256", "")) for f in cands]
                fact_rows.append(dict(fact=fact, candidates=cand_rows))
            records.append(dict(owner=owner, start_ms=s["start_ms"], end_ms=s["end_ms"], facts=fact_rows))
    return hashlib.sha256(json.dumps(records, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


def main(run):
    rows = [
        (p.parent.name, run.load(p), run.load(p.with_name("packet.json")))
        for p in sorted(run.ROOT.glob("local/*/validated.json"))
    ]
    initial = fingerprint(rows)
    target = run.ROOT / "fact-anchor-checks"
    complete = target / "complete.json"
    if complete.exists():
        cached = run.load(complete)
        if cached["output_fingerprint"] == initial and cached.get("model") == DECISION_MODEL:
            return cached
    jobs = []
    for owner, plan, packet in rows:
        for section_index, s in enumerate(plan["sections"]):
            if s["treatment"] != "narrate":
                continue
            for fact_index, fact in enumerate(s.get("facts", [])):
                frames = candidates(fact, s, packet["frames"])
                if frames:
                    jobs.append((owner, section_index, fact_index, fact, frames))

    def inspect(item):
        owner, section_index, fact_index, fact, frames = item
        identity = f"{owner}-{section_index}-{fact_index}"
        context = json.dumps(
            dict(statement=fact["statement"], original_anchor=fact["anchor_frame_id"]), ensure_ascii=False
        )
        result = classify(
            target / DECISION_MODEL / initial / identity,
            frames,
            [anchor_question(frames)],
            context,
            budget=run.BUDGET,
            model=DECISION_MODEL,
        )
        return dict(
            owner=owner,
            section_index=section_index,
            fact_index=fact_index,
            original_anchor=fact["anchor_frame_id"],
            selected_anchor=selected_anchor(result, frames),
        )

    with ThreadPoolExecutor(max_workers=DECISION_WORKERS) as pool:
        results = list(pool.map(inspect, jobs))
    by_owner = {owner: plan for owner, plan, _ in rows}
    changed = set()
    for result in results:
        chosen = result["selected_anchor"]
        if chosen and chosen != result["original_anchor"]:
            fact = by_owner[result["owner"]]["sections"][result["section_index"]]["facts"][result["fact_index"]]
            fact["anchor_frame_id"] = chosen
            fact["evidence_ids"] = list(dict.fromkeys([*fact["evidence_ids"], chosen]))
            changed.add(result["owner"])
    # All classification work must complete before committing any owner.
    for owner in sorted(changed):
        run.save(run.ROOT / "local" / owner / "validated.json", by_owner[owner])
    value = dict(
        status="complete",
        model=DECISION_MODEL,
        workers=DECISION_WORKERS,
        input_fingerprint=initial,
        output_fingerprint=fingerprint(rows),
        inspected=len(results),
        changed=sum(r["selected_anchor"] is not None and r["selected_anchor"] != r["original_anchor"] for r in results),
        fallback=sum(r["selected_anchor"] is None for r in results),
        results=results,
        authority="reference_image_only_not_factual_claim_certification",
    )
    run.save(complete, value)
    return value
