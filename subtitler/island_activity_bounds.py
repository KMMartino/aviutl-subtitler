"""Bound audible ownership before lexical midpoints; do not certify wording."""
import math
from typing import Any

from .settled_voice_tail import settled_voice_tail


def activity_bounds(context: dict[str, int], tokens: list[dict[str, Any]], *, rate: int = 60,
                    pcm: Any = None, sample_rate: int = 16000) -> dict[str, Any]:
    a, b = context["start_ms"], context["end_ms"]
    lo, hi = context["speech_start_ms"], context["speech_end_ms"]
    if not 0 <= a <= lo < hi <= b or type(rate) is not int or rate <= 0:
        raise ValueError("Invalid native speech island")
    for token in tokens:
        start, end = token["start_ms"], token["end_ms"]
        if not all(math.isfinite(t) for t in (start, end)) or not a <= start <= end <= b:
            raise ValueError("Aligned token escapes its native speech context")
        if start < end:
            lo, hi = min(lo, start), max(hi, end)
    end = min(b, hi + 2000 / rate)
    tail = None
    if pcm is not None:
        aligned_end = max((t['end_ms'] for t in tokens if t['start_ms'] < t['end_ms']), default=lo)
        tail = settled_voice_tail(pcm, sample_rate, context_start_ms=a,
                                  current_end_ms=end, aligned_end_ms=aligned_end, rate=rate)
        end = tail['end_ms']
    return dict(start_ms=max(a, lo - 1000 / rate), end_ms=end,
                timing_basis="native_speech_island_with_aligned_edge_support",
                lexical_alignment_verified=False, tail_evidence=tail)
