"""Bounded relevance decisions with complete per-range evidence ownership."""
from typing import Any


def relevance_batches(guards: list[dict[str, Any]], frames: dict[str, dict[str, Any]], *,
                      max_images: int = 48, max_ranges: int = 6,
                      max_span_ms: int = 60000) -> list[list[dict[str, Any]]]:
    if min(max_images, max_ranges, max_span_ms) <= 0:
        raise ValueError('Relevance batch limits must be positive')
    if len({g['id'] for g in guards}) != len(guards):
        raise ValueError('Duplicate dialogue guard')
    parts = []
    for guard in sorted(guards, key=lambda g: (g['start_ms'], g['id'])):
        ids = guard['evidence_frame_ids']
        if not ids or len(ids) != len(set(ids)) or set(ids)-frames.keys():
            raise ValueError('Dialogue relevance needs complete unique frame evidence')
        ordered = sorted(ids, key=lambda key: frames[key]['source_ms'])
        chunks: list[list[str]] = []
        for key in ordered:
            if (not chunks or len(chunks[-1]) == max_images
                    or frames[key]['source_ms']-frames[chunks[-1][0]]['source_ms'] > max_span_ms):
                chunks.append([])
            chunks[-1].append(key)
        for index, chunk in enumerate(chunks):
            parts.append(dict(decision_id=f"{guard['id']}-part-{index:03}", guard_id=guard['id'],
                start_ms=frames[chunk[0]]['source_ms'], end_ms=frames[chunk[-1]]['source_ms'],
                evidence_frame_ids=chunk))
    batches: list[list[dict[str, Any]]] = []
    for part in parts:
        batch = batches[-1] if batches else []
        image_ids = {key for row in batch for key in row['evidence_frame_ids']}
        if (not batch or len(batch) == max_ranges
                or len(image_ids | set(part['evidence_frame_ids'])) > max_images
                or part['end_ms']-batch[0]['start_ms'] > max_span_ms):
            batches.append([])
        batches[-1].append(part)
    return batches


def combine_relevance(guards: list[dict[str, Any]], batches: list[list[dict[str, Any]]],
                      decisions: list[dict[str, Any]]) -> list[dict[str, Any]]:
    parts = [part for batch in batches for part in batch]
    if [row['decision_id'] for row in decisions] != [p['decision_id'] for p in parts]:
        raise ValueError('Relevance decision ownership/order mismatch')
    by_guard: dict[str, list[dict[str, Any]]] = {}
    evidence: dict[str, list[str]] = {}
    for part, decision in zip(parts, decisions):
        if decision['relevance'] not in {'story_dialogue', 'generic_combat_bark', 'uncertain'}:
            raise ValueError('Unknown dialogue relevance')
        by_guard.setdefault(part['guard_id'], []).append(decision)
        evidence.setdefault(part['guard_id'], []).extend(part['evidence_frame_ids'])
    if set(by_guard) != {g['id'] for g in guards}:
        raise ValueError('Relevance decisions omit dialogue ranges')
    result = []
    for guard in guards:
        rows = by_guard[guard['id']]
        if sorted(evidence[guard['id']]) != sorted(guard['evidence_frame_ids']):
            raise ValueError('Relevance fragments changed source evidence')
        labels = {r['relevance'] for r in rows}
        relevance = ('story_dialogue' if 'story_dialogue' in labels else
                     'uncertain' if 'uncertain' in labels else 'generic_combat_bark')
        result.append(dict(guard_id=guard['id'], relevance=relevance,
            reason_ja=' / '.join(dict.fromkeys(r['reason_ja'] for r in rows)),
            evidence_frame_ids=guard['evidence_frame_ids']))
    return result
