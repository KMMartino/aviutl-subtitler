"""Remove detector release lag only when native audio has settled to quiet."""
from typing import Any

import numpy as np


def settled_voice_tail(
    pcm: Any, sample_rate: int, *, context_start_ms: float,
    current_end_ms: float, aligned_end_ms: float, rate: int = 60,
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
    context_end = context_start_ms + len(audio) * 1000 / sample_rate
    if context_end - sound_end < 60 or current_end_ms - sound_end > 250:
        return fallback
    end = max(sound_end, aligned_end_ms) + 2000 / rate
    if end >= current_end_ms:
        return fallback
    return dict(end_ms=end, status="settled_quiet_tail", sound_end_ms=sound_end,
                floor_dbfs=floor, lexical_alignment_verified=False)
