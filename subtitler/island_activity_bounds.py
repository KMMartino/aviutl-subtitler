"""Bound audible ownership before lexical midpoints; do not certify wording."""
import math
from typing import Any

from .settled_voice_tail import STRETCHED_TOKEN_MS, settled_voice_tail


def activity_bounds(context: dict[str, int], tokens: list[dict[str, Any]], *, rate: int = 60,
                    pcm: Any = None, sample_rate: int = 16000) -> dict[str, Any]:
    a, b = context["start_ms"], context["end_ms"]
    lo, hi = context["speech_start_ms"], context["speech_end_ms"]
    vad_end = hi
    if not 0 <= a <= lo < hi <= b or type(rate) is not int or rate <= 0:
        raise ValueError("Invalid native speech island")
    for token in tokens:
        start, end = token["start_ms"], token["end_ms"]
        if (not all(math.isfinite(t) for t in (start, end)) or not a <= start <= end
                or not (end <= b or context["speech_start_ms"] <= start < vad_end)):
            raise ValueError("Aligned token escapes its native speech context")
        if start < end <= b:
            lo, hi = min(lo, start), max(hi, end)
    end = min(b, hi + 2000 / rate)
    tail = None
    if pcm is not None:
        voiced = [t for t in tokens if t['start_ms'] < t['end_ms']]
        final = max((t for t in voiced if t.get('recovery_eligible', True)
                     and any(c.isalnum() for c in t.get('text', ''))),
                    key=lambda t: t['end_ms'], default=None)
        aligned_end = max((t['end_ms'] for t in voiced if t['end_ms'] <= b), default=lo)
        if final and (final['end_ms'] > vad_end or final['end_ms'] - final['start_ms'] >= STRETCHED_TOKEN_MS):
            other_end = max((t['end_ms'] for t in voiced if t is not final and t['end_ms'] <= b), default=lo)
            tail = settled_voice_tail(
                pcm, sample_rate, context_start_ms=a, current_end_ms=min(b, max(vad_end, other_end) + 2000 / rate),
                aligned_end_ms=other_end, rate=rate, suspect_token_start_ms=final['start_ms'],
            )
        if tail is None or 'syllable_end_ms' not in tail:
            tail = settled_voice_tail(pcm, sample_rate, context_start_ms=a,
                                      current_end_ms=end, aligned_end_ms=aligned_end, rate=rate)
        end = tail['end_ms']
    return dict(start_ms=max(a, lo - 1000 / rate), end_ms=end,
                timing_basis="native_speech_island_with_aligned_edge_support",
                lexical_alignment_verified=False, tail_evidence=tail)
