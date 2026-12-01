"""Source-owned repeated-subtitle groups for relevance evidence compression."""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
from typing import Any

from PIL import Image

from .analysis_decisions import classify
from .model_request_budget import ModelRequestBudget

VERSION = 1


def workers(model: str) -> int:
    return 8 if model.startswith('pplx-decider-') else 4


def pairs(guards: list[dict[str, Any]], frames: dict[str, dict[str, Any]]) -> list[dict[str, Any]]:
    if len({g['id'] for g in guards}) != len(guards):
        raise ValueError('Duplicate subtitle guard identity')
    seen: set[str] = set()
    result = []
    for guard in guards:
        ids = guard['evidence_frame_ids']
        if not ids or len(ids) != len(set(ids)) or set(ids)-frames.keys() or seen.intersection(ids):
            raise ValueError('Subtitle consolidation requires unique source-owned frame coverage')
        seen.update(ids)
        ordered = sorted(ids, key=lambda key: frames[key]['source_ms'])
        for index, (a, b) in enumerate(zip(ordered, ordered[1:])):
            if 0 < frames[b]['source_ms']-frames[a]['source_ms'] <= 750:
                result.append(dict(name=f'{guard["id"]}-same-{index:03}', guard_id=guard['id'], left=a, right=b))
    return result


def clarity(frame: dict[str, Any]) -> float:
    """Favor legible bright subtitle strokes in the supplied native text crop."""
    with Image.open(frame['path']) as image:
        histogram = image.convert('L').histogram()
    return float(sum(count*(level-180) for level, count in enumerate(histogram) if level > 180))


def groups(guards: list[dict[str, Any]], frames: dict[str, dict[str, Any]],
           comparisons: list[dict[str, Any]], answers: list[dict[str, Any]],
           comparison_frames: dict[str, dict[str, Any]]) -> list[dict[str, Any]]:
    # Revalidate ownership even when a caller supplies no eligible pairs.
    expected = pairs(guards, frames)
    if comparisons != expected or [a['name'] for a in answers] != [p['name'] for p in comparisons]:
        raise ValueError('Subtitle equality comparison ownership differs')
    links = {(p['guard_id'], p['left'], p['right']) for p, a in zip(comparisons, answers)
             if a['type'] == 'predicate' and a['probability'] >= .9}
    result = []
    for guard in guards:
        chunks: list[list[str]] = []
        for key in sorted(guard['evidence_frame_ids'], key=lambda k: frames[k]['source_ms']):
            if not chunks or (guard['id'], chunks[-1][-1], key) not in links:
                chunks.append([])
            chunks[-1].append(key)
        for index, members in enumerate(chunks):
            ranked = sorted(enumerate(members), key=lambda item: (
                clarity(comparison_frames[item[1]]), -abs(item[0]-(len(members)-1)/2)), reverse=True)
            representative = ranked[0][1]
            result.append(dict(id=f'{guard["id"]}-subtitle-{index:03}', guard_id=guard['id'],
                start_ms=frames[members[0]]['source_ms'], end_ms=frames[members[-1]]['source_ms'],
                evidence_frame_ids=members, representative_frame_id=representative))
    return result


def consolidate(guards: list[dict[str, Any]], frames: dict[str, dict[str, Any]],
                comparison_frames: dict[str, dict[str, Any]], folder: Path, *,
                repo: Path | None, budget: ModelRequestBudget, model: str, classifier=None) -> list[dict[str, Any]]:
    comparisons = pairs(guards, frames)
    batches = [comparisons[i:i+4] for i in range(0, len(comparisons), 4)]
    def inspect(item: tuple[int, list[dict[str, Any]]]) -> list[dict[str, Any]]:
        index, batch = item
        ids = list(dict.fromkeys(key for pair in batch for key in [pair['left'], pair['right']]))
        questions = [dict(name=p['name'], type='predicate', instructions=
            f'Do images {p["left"]} and {p["right"]} show the SAME spoken subtitle content AND speaker? '
            'Compare only these two images. Ignore background/camera, animation and opacity changes when the same '
            'words remain identifiable. Different words, speaker, added/removed sentence or incomplete text '
            'that cannot establish the same full line are not a match. Blank or unreadable text is not a match. '
            'Similar meaning is insufficient; this is literal subtitle identity, not relevance.') for p in batch]
        response = (classifier or classify)(folder/f'comparisons-{index:04}', [comparison_frames[key] for key in ids], questions,
            'Independent pairs of native subtitle crops. Preserve different lines and separate occurrences.',
            repo=repo, budget=budget, model=model)
        return response['answers']
    with ThreadPoolExecutor(max_workers=workers(model)) as pool:
        answers = [answer for batch in pool.map(inspect, enumerate(batches)) for answer in batch]
    result = groups(guards, frames, comparisons, answers, comparison_frames)
    folder.mkdir(parents=True, exist_ok=True)
    (folder/'groups.json').write_text(json.dumps(dict(version=VERSION, model=model, groups=result,
        comparisons=comparisons, answers=answers, input_frames=sum(len(g['evidence_frame_ids']) for g in guards),
        representatives=len(result)), ensure_ascii=False, indent=2), encoding='utf-8')
    return result


def batches(groups_: list[dict[str, Any]]) -> list[list[dict[str, Any]]]:
    result: list[list[dict[str, Any]]] = []
    for group in sorted(groups_, key=lambda g: (g['start_ms'], g['id'])):
        part = dict(decision_id=group['id'], guard_id=group['guard_id'], start_ms=group['start_ms'],
                    end_ms=group['end_ms'], evidence_frame_ids=[group['representative_frame_id']],
                    represented_frame_ids=group['evidence_frame_ids'])
        if not result or len(result[-1]) == 8 or part['end_ms']-result[-1][0]['start_ms'] > 60000:
            result.append([])
        result[-1].append(part)
    return result


def expand(batches_: list[list[dict[str, Any]]]) -> list[list[dict[str, Any]]]:
    """Restore every original frame before the existing conservative guard reducer."""
    return [[dict(part, evidence_frame_ids=part['represented_frame_ids']) for part in batch] for batch in batches_]


def project(batches_: list[list[dict[str, Any]]], decisions: list[dict[str, Any]]) -> list[dict[str, Any]]:
    parts = [p for batch in batches_ for p in batch]
    if [p['decision_id'] for p in parts] != [d['decision_id'] for d in decisions]:
        raise ValueError('Subtitle classification projection ownership differs')
    return [dict(frame_id=key, guard_id=p['guard_id'], subtitle_group_id=p['decision_id'],
                 representative_frame_id=p['evidence_frame_ids'][0], relevance=d['relevance'])
            for p, d in zip(parts, decisions) for key in p['represented_frame_ids']]
