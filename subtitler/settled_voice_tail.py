"""Remove detector release lag only when native audio has settled to quiet."""
import math
from typing import Any

import numpy as np


STRETCHED_TOKEN_MS = 1000


def separated_final_syllable(
    pcm: Any, sample_rate: int, *, context_start_ms: float, token_start_ms: float,
) -> tuple[float, float] | None:
    """Bound the audible syllable and the later rise for classification."""
    audio = np.asarray(pcm, dtype=float)
    hop = max(1, round(sample_rate * .01))
    step = hop * 1000 / sample_rate
    blocks = audio[:len(audio) // hop * hop].reshape(-1, hop, *audio.shape[1:])
    if len(blocks) < 18:
        return None
    rms = np.sqrt(np.mean(blocks ** 2, axis=tuple(range(1, blocks.ndim))))
    threshold = max(.003, float(np.quantile(rms, .2)) * 2.8)
    active = rms > threshold
    first = max(0, math.ceil((token_start_ms - context_start_ms) / step))
    if np.count_nonzero(active[first:first + 8]) < 4:
        return None
    silent_hops = math.ceil(100 / step)
    rise_hops = math.ceil(40 / step)
    for onset in range(first + silent_hops + 4, len(active) - rise_hops + 1):
        if active[onset - silent_hops:onset].any() or not active[onset:onset + rise_hops].all():
            continue
        preceding = np.flatnonzero(active[first:onset])
        if len(preceding):
            sound_end = context_start_ms + (first + int(preceding[-1]) + 1) * step
            if sound_end - token_start_ms <= 600:
                return sound_end, context_start_ms + onset * step
    return None


def settled_voice_tail(
    pcm: Any, sample_rate: int, *, context_start_ms: float,
    current_end_ms: float, aligned_end_ms: float, rate: int = 60,
    suspect_token_start_ms: float | None = None,
) -> dict[str, Any]:
    audio = np.asarray(pcm, dtype=float)
    if audio.ndim == 1:
        audio = audio[:, None]
    if (audio.ndim != 2 or not np.isfinite(audio).all() or sample_rate <= 0
            or rate <= 0 or not np.isfinite([context_start_ms, current_end_ms, aligned_end_ms]).all()
            or not context_start_ms <= aligned_end_ms <= current_end_ms
            or current_end_ms > context_start_ms + len(audio) * 1000 / sample_rate):
        raise ValueError("Invalid native tail context")
    hop = max(1, round(sample_rate * .01))
    levels = np.array([20 * np.log10(max(1e-12, float(np.sqrt(np.mean(audio[i:i+hop] ** 2)))))
                       for i in range(0, len(audio) - hop + 1, hop)])
    fallback = dict(end_ms=current_end_ms, status="unchanged")
    if suspect_token_start_ms is not None:
        first = max(0, round((suspect_token_start_ms - 100 - context_start_ms) * sample_rate / 1000))
        # Sound in the padding beyond the current guard cannot license an earlier cut.
        last = round((current_end_ms - context_start_ms) * sample_rate / 1000)
        split = separated_final_syllable(
            audio[first:last], sample_rate, context_start_ms=context_start_ms + first * 1000 / sample_rate,
            token_start_ms=suspect_token_start_ms,
        )
        if split is not None:
            fallback.update(syllable_end_ms=split[0], trailing_activity_onset_ms=split[1])
    if len(levels) < 10:
        return fallback
    floor = float(np.quantile(levels, .2))
    if float(np.quantile(levels, .8)) < floor + 10:
        return fallback
    active = np.flatnonzero(levels > max(-100, floor + 6))
    if not len(active):
        return fallback
    # Inspect the complete owned context: a later breath/sound prevents trimming.
    sound_end = context_start_ms + (int(active[-1]) + 1) * hop * 1000 / sample_rate
    if sound_end <= fallback.get("trailing_activity_onset_ms", context_start_ms):
        return fallback
    context_end = context_start_ms + len(audio) * 1000 / sample_rate
    if context_end - sound_end < 60 or current_end_ms - sound_end > 250:
        return fallback
    end = max(sound_end, aligned_end_ms, fallback.get("syllable_end_ms", aligned_end_ms)) + 2000 / rate
    if end >= current_end_ms:
        return fallback
    return dict(fallback, end_ms=end, status="settled_quiet_tail", sound_end_ms=sound_end,
                floor_dbfs=floor, lexical_alignment_verified=False)
