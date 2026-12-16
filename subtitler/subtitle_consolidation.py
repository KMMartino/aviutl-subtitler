"""Source-owned repeated-subtitle groups for relevance evidence compression."""
from __future__ import annotations

from collections.abc import Iterable, Iterator
from concurrent.futures import ThreadPoolExecutor
from functools import cached_property, lru_cache
from pathlib import Path
from typing import Any

import numpy as np
from numpy.typing import NDArray
from PIL import Image, ImageFilter

from .analysis_decisions import classify
from .artifact_io import write_json_artifact
from .editorial_concurrency import DECIDER_WORKERS
from .model_request_budget import ModelRequestBudget
from .perplexity_decisions import MAX_IMAGES

VERSION = 5
MODEL = 'pplx-decider-v1.3'


def subtitle_strokes(path: str) -> NDArray[np.float32]:
    """Suppress broad lighting changes and retain narrow bright strokes at native crop resolution."""
    with Image.open(path) as image:
        return CropEvidence(image.convert('L')).strokes


class CropEvidence:
    """Share one decode between adjacent pairs. Only compute ridges for uncertain matches."""

    def __init__(self, gray: Image.Image):
        self.pixels = np.asarray(gray, dtype=np.float32)
        self.detail = self.pixels - np.asarray(gray.filter(ImageFilter.GaussianBlur(1)), dtype=np.float32)

    @cached_property
    def strokes(self) -> NDArray[np.float32]:
        return np.clip((self.detail - 12) / 60, 0, 1) * np.clip((self.pixels - 68) / 100, 0, 1)

    @cached_property
    def ridges(self) -> NDArray[np.float32]:
        return _ridges(self.pixels)

    def matches(self, other: CropEvidence) -> bool:
        if self.detail.shape != other.detail.shape:
            return False
        # Widespread fine-grained noise can hide a localized glyph change in the residual.
        delta = np.abs(self.detail - other.detail)
        if np.count_nonzero(delta > 12) > .05 * self.detail.size:
            return False
        if not (obvious_repeat(self.strokes, other.strokes)
                or obvious_repeat(self.ridges, other.ridges, ridges=True)):
            return False
        # Check the unthresholded detail as well. A faint accent can disappear from
        # both stroke maps. Ignore changes away from the shared lettering.
        changed = np.maximum(delta - 16, 0)**2
        total = changed.sum()
        if total < 64:
            return True
        blocks = _tile_sums(changed, 12)
        i, j = np.unravel_index(blocks.argmax(), blocks.shape)
        if blocks[i, j] < .23 * total:
            return True
        shared = _tile_sums(self.strokes * other.strokes, 12)
        return bool(shared[max(0, int(i)-1):i+2, max(0, int(j)-1):j+2].sum() <= 2)


def _tile_sums(values: NDArray[np.float32], size: int) -> NDArray[np.float32]:
    rows = np.add.reduceat(values, np.arange(0, values.shape[0], size), axis=0)
    return np.add.reduceat(rows, np.arange(0, values.shape[1], size), axis=1)


def _ridges(pixels: NDArray[np.float32]) -> NDArray[np.float32]:
    """Keep strokes brighter than both sides, suppressing one-sided edges from moving scenery."""
    best = np.zeros_like(pixels)
    for src, dst in ((pixels, best), (pixels.T, best.T)):
        for d in (1, 2):
            contrast = src[:, d:-d] - np.maximum(src[:, :-2*d], src[:, 2*d:])
            np.maximum(dst[:, d:-d], contrast, out=dst[:, d:-d])
    return np.clip((best - 30) / 95, 0, 1) * np.clip((pixels - 75) / 95, 0, 1)


def obvious_repeat(x: NDArray[np.float32], y: NDArray[np.float32], *, ridges: bool = False) -> bool:
    """Positive shortcut for adjacent dialogue crops. Any doubt leaves the pair for Decider."""
    if x.shape != y.shape:
        return False
    # Sub-character tiles keep a single altered glyph from being averaged into a whole line.
    a, b, shared = _tile_sums(x*x, 6), _tile_sums(y*y, 6), _tile_sums(x*y, 6)
    # Static corner overlays alone must never certify a line.
    cols = shared.shape[1]
    center = shared[:, cols//4:3*cols//4]
    if (center > .4).sum(axis=1).max() < 5:
        return False
    if shared.sum() < (.96 if ridges else .9) * np.sqrt(a.sum() * b.sum() + 1e-6):
        return False
    if ridges:
        # Only after whole-strip agreement, isolate the span of shared lettering.
        # Include separated speaker names and four tiles of context on both sides.
        dense = np.convolve(np.any(shared > .4, axis=0), np.ones(5), 'same')
        span = np.flatnonzero(dense >= 3)
        if not len(span):
            return False
        left, right = max(0, int(span[0])-4), min(cols, int(span[-1])+5)
        x, y = x[:, left*6:right*6], y[:, left*6:right*6]
        a, b = a[:, left:right], b[:, left:right]
    # Motion can change the background across many tiles. A difference concentrated
    # in one glyph, even a single extra stroke, deserves a model comparison.
    residual = np.square(x - y)
    if residual.max() >= (.8 if ridges else .9)**2:
        return False
    errors = _tile_sums(residual, 6)
    if np.any(errors > .6 * (np.maximum(a, b) + 1.5)):
        return False
    total = errors.sum()
    if total < .03:
        return True
    glyphs = _tile_sums(errors, 2)
    return bool(glyphs.max() < .25 * total)


def comparison_batches(comparisons: list[dict[str, Any]]) -> list[list[dict[str, Any]]]:
    return list(_packed(comparisons))


def _packed(comparisons: Iterable[dict[str, Any]]) -> Iterator[list[dict[str, Any]]]:
    """Pack adjacent pairs in source order, counting a shared crop only once."""
    batch: list[dict[str, Any]] = []
    ids: set[str] = set()
    for pair in comparisons:
        keys = {pair['left'], pair['right']}
        if len(ids | keys) > MAX_IMAGES:
            yield batch
            batch = []
            ids.clear()
        batch.append(pair)
        ids.update(keys)
    if batch:
        yield batch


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
             if a['type'] == 'stroke_match' or (a['type'] == 'predicate' and a['probability'] >= .9)}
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
                budget: ModelRequestBudget, cropped: bool, input_digest: str | None = None) -> list[dict[str, Any]]:
    comparisons = pairs(guards, frames)
    @lru_cache(maxsize=2)
    def evidence(key: str) -> CropEvidence:
        with Image.open(comparison_frames[key]['path']) as image:
            return CropEvidence(image.convert('L'))

    # Dispatch completed batches while the CPU is still checking later crops.
    local: set[str] = set()

    def pending() -> Iterator[dict[str, Any]]:
        for pair in comparisons:
            left, right = pair['left'], pair['right']
            if cropped and evidence(left).matches(evidence(right)):
                local.add(pair['name'])
            else:
                yield pair

    def inspect(item: tuple[int, list[dict[str, Any]]]) -> list[dict[str, Any]]:
        index, batch = item
        ids = list(dict.fromkeys(key for pair in batch for key in [pair['left'], pair['right']]))
        questions = [dict(name=p['name'], type='predicate', instructions=
            f'Do images {p["left"]} and {p["right"]} show the SAME spoken subtitle content AND speaker? '
            'Compare only these two images. Ignore background/camera, animation and opacity changes when the same '
            'words remain identifiable. Different words, speaker, added/removed sentence or incomplete text '
            'that cannot establish the same full line are not a match. Blank or unreadable text is not a match. '
            'Similar meaning is insufficient; this is literal subtitle identity, not relevance.') for p in batch]
        response = classify(folder/f'comparisons-{index:04}', [comparison_frames[key] for key in ids], questions,
            'Independent pairs of native subtitle crops. Preserve different lines and separate occurrences.',
            repo=None, budget=budget, model=MODEL)
        return response['answers']
    with ThreadPoolExecutor(max_workers=DECIDER_WORKERS) as pool:
        remote = [answer for batch in pool.map(inspect, enumerate(_packed(pending()))) for answer in batch]
    if [a['name'] for a in remote] != [p['name'] for p in comparisons if p['name'] not in local]:
        raise ValueError('Decider subtitle comparison ownership differs')
    replies = iter(remote)
    answers = [dict(name=p['name'], type='stroke_match') if p['name'] in local else next(replies)
               for p in comparisons]
    result = groups(guards, frames, comparisons, answers, comparison_frames)
    write_json_artifact(folder/'groups.json', dict(version=VERSION, model=MODEL, groups=result, input_digest=input_digest,
        comparisons=comparisons, answers=answers, input_frames=sum(len(g['evidence_frame_ids']) for g in guards),
        representatives=len(result)), indent=2)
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
