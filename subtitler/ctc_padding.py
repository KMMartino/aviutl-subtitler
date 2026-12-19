"""Bound transcript token padding using forced alignment and existing voice intervals."""
from __future__ import annotations

from bisect import bisect_left, bisect_right
from copy import copy
from typing import Any, Iterable, Iterator

from .models import AlignedChunk, AlignedToken
from .transcription_backend import TranscriptSegment


def apply_ctc_timing(chunks: list[AlignedChunk], segments: list[TranscriptSegment],
                           intervals: list[tuple[float, float]]) -> None:
    """Project tighter text timing without changing the native audio detector's input."""
    ordered = sorted(chunks, key=lambda c: (c.chunk.start, c.chunk.end, c.chunk.index))
    for chunk, segment in zip(ordered, segments, strict=True):
        if chunk.fallback or not any(t.metadata.get("ctc_match") for t in chunk.tokens):
            continue
        adjusted = [copy(t) for t in chunk.tokens]
        bound_padding(adjusted, intervals, chunk_end=chunk.chunk.end)
        for token, revised in zip(segment.tokens, adjusted, strict=True):
            if (token.start, token.end) != (revised.start, revised.end):
                token.metadata["ctc_padded_seconds"] = [token.start, token.end]
                token.start, token.end = revised.start, revised.end
            if region := revised.metadata.get("alignment_region_ms"):
                token.metadata.update(alignment_region_ms=region, alignment_region_basis="vad_between_ctc_matches")


def match_metadata(labels: list[str], targets: list[str], spans: list[Any], blank: str,
                   stride_ms: float, offset: float) -> Iterator[dict[str, Any]]:
    """Raw CTC runs use inclusive last-frame indices, unlike transcript intervals."""
    for label, target, span in zip(labels, targets, spans, strict=True):
        if label == "<star>":
            continue
        if not target.strip():
            # The library duplicates the preceding span for an unpronounced target.
            yield {"ctc_unmatched": True}
            continue
        core = [part for part in span if part.label != blank]
        if not core:
            yield {}
            continue
        yield {"ctc_match": (offset + core[0].start * stride_ms / 1000,
                             offset + (core[-1].end + 1) * stride_ms / 1000)}


def bound_padding(tokens: list[AlignedToken], intervals: Iterable[tuple[float, float]], *,
                  chunk_end: float | None = None) -> None:
    """Trim only long exterior blanks. Never shorten the matched sound or a VAD run."""
    regions = sorted(intervals)
    if not regions or not tokens or any(a.end > b.start for a, b in zip(tokens, tokens[1:])):
        return
    starts = [a for a, _ in regions]
    ends = [b for _, b in regions]
    if any(a >= b for a, b in regions) or any(a > b for a, b in zip(ends, starts[1:])):
        return

    for index, t in enumerate(tokens):
        match = t.metadata.get("ctc_match")
        if not match:
            continue
        first, last = match
        if t.start == t.end and abs(first - t.start) < 1e-7 and last > first:
            # An unpadded single emission has equal inclusive indices. Move
            # only its dependent point labels, never the next matched sound.
            stop = index + 1
            while stop < len(tokens) and tokens[stop].metadata.get("ctc_unmatched") and (
                    tokens[stop].start == tokens[stop].end == t.end):
                stop += 1
            limit = tokens[stop].start if stop < len(tokens) else chunk_end
            if limit is not None and last <= limit + 1e-7:
                t.end = min(limit, last)
                for point in tokens[index+1:stop]:
                    point.start = point.end = t.end
        if t.end - t.start <= 1.0:
            continue
        if not t.start <= first <= t.end or last <= first:
            continue
        # A CTC blank can also cover a sustained sound. Only detach padding
        # beyond the nearest speech island, with 200 ms tolerance for VAD lag.
        i = bisect_right(ends, first - .2)
        j = bisect_left(starts, last + .2)
        if i < j:
            lo, hi = min(starts[i], first), max(ends[j-1], last)
        else:
            # No nearby detection. Keep uncertainty around the emission instead
            # of associating it with an unrelated voice across a long blank.
            lo, hi = first - .2, last + .2
        # With no following blank the library can end the token on the
        # matched frame itself. Never turn the trimmed label into a point.
        lo = min(lo, t.end - .02)
        if lo - t.start > .4:
            t.start = lo
        if t.end - hi > .4:
            t.end = hi

    # Punctuation and unromanized characters can share the old blank midpoint.
    # Leave punctuation at its sentence end. After a sentence break a leading
    # character belongs with the next word, without inventing a phoneme duration.
    previous = None
    for index in range(len(tokens) + 1):
        token = tokens[index] if index < len(tokens) else None
        if token and token.start == token.end and token.metadata.get("ctc_unmatched"):
            continue
        if previous is not None and index > previous + 1:
            before = tokens[previous].end
            after = token.start if token else tokens[-1].end
            points = tokens[previous+1:index]
            if after - before > .4 and all(before <= p.start <= after for p in points):
                breaks = [i for i, point in enumerate(points) if point.text in "。！？!?"]
                following = False
                for i, point in enumerate(points):
                    if token and breaks and i > breaks[0] and point.text.isalnum():
                        following = True
                    point.start = point.end = after if following else before
                # A complete sentence can lack pronunciation targets. If the
                # surrounding CTC matches bracket exactly one separate voice,
                # give it that context without claiming a word-level duration.
                if token and len(breaks) == 2:
                    middle = points[breaks[0]+1:breaks[1]+1]
                    islands = regions[bisect_right(starts, before):bisect_left(ends, after)]
                    if len(islands) == 1 and any(t.text.isalnum() for t in middle):
                        a, b = islands[0]
                        for point in middle:
                            point.start = point.end = a
                            point.metadata = dict(point.metadata, alignment_region_ms=[a*1000, b*1000])
        previous = index
