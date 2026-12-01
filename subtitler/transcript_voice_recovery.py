"""Translate otherwise unowned aligned text into locally bounded microphone activity."""
from typing import Any

import numpy as np

from .island_activity_bounds import activity_bounds
from .vad_recognition_contexts import recognition_contexts

RECOVERY_VERSION = 2


def transcribed_voice_activities(result: dict[str, Any], *, pcm: Any, sample_rate: int,
                                duration_ms: int) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    intervals = [dict(start_ms=round(r['start']*1000), end_ms=round(r['end']*1000))
                 for r in result['raw_vad_speech_intervals']]
    scopes = recognition_contexts(intervals, duration_ms=duration_ms, gap_ms=0)
    tokens = [dict(start_ms=t['start']*1000, end_ms=t['end']*1000, text=t['text'],
                   recovery_eligible=not s.get('fallback_timing', False))
              for s in result['segments'] for t in s['tokens']
              if t['start'] is not None and t['end'] is not None and t['start'] <= t['end']]
    activities = []
    for context in scopes:
        a, b = context['start_ms'], context['end_ms']
        owned = [t for t in tokens if a <= t['start_ms'] < t['end_ms'] <= b]
        activities.append(activity_bounds(context, owned,
            pcm=pcm[round(a*sample_rate/1000):round(b*sample_rate/1000)], sample_rate=sample_rate))
    if any(left['end_ms'] > right['start_ms'] for left, right in zip(activities, activities[1:])):
        raise ValueError('Fresh native voice ownership overlaps')
    return recover_transcribed_activity(activities, tokens, pcm=pcm, sample_rate=sample_rate)


def recover_transcribed_activity(
    activities: list[dict[str, Any]], tokens: list[dict[str, Any]], *,
    pcm: Any, sample_rate: int, rate: int = 60,
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """Keep native VAD ownership; recover only text-supported sound in its gaps.

    Energy is evidence of sound, not a second speech classifier. The aligned text
    supplies the speech evidence. Long/zero-duration alignments are not sound bounds.
    Diagnostics stay outside the editor packet; both paths emit the same activities.
    """
    audio = np.asarray(pcm)
    if audio.ndim != 1 or sample_rate <= 0 or rate <= 0 or not np.isfinite(audio).all():
        raise ValueError('Recovery needs finite mono microphone audio')
    duration = len(audio) * 1000 / sample_rate
    previous = 0.0
    for row in activities:
        a, b = row['start_ms'], row['end_ms']
        if not np.isfinite([a, b]).all() or not previous <= a < b <= duration:
            raise ValueError('Recovery activities must be ordered inside microphone audio')
        previous = b
    hop = max(1, round(sample_rate * .01))
    usable = len(audio) // hop
    blocks = audio[:usable*hop].reshape(usable, hop)
    powers = np.einsum('ij,ij->i', blocks, blocks, dtype=np.float64) / hop
    levels = 10 * np.log10(np.maximum(powers, 1e-12))
    step = hop * 1000 / sample_rate
    recovered: list[dict[str, Any]] = []
    unresolved = []
    for token in tokens:
        a, b = token['start_ms'], token['end_ms']
        if not np.isfinite([a, b]).all() or not 0 <= a <= b <= duration:
            raise ValueError('Recovery token escapes microphone audio')
        if not str(token.get('text', '')).strip() or not any(c.isalnum() for c in token['text']):
            continue
        if any(v['start_ms'] <= (a+b)/2 <= v['end_ms'] for v in activities):
            continue
        if not token.get('recovery_eligible', True) or not 0 < b-a <= 1500:
            unresolved.append(dict(start_ms=a, end_ms=b, reason='unreliable_alignment_duration'))
            continue
        lo = max(0, int((a-600)//step))
        hi = min(usable, int(np.ceil((b+600)/step)))
        local = levels[lo:hi]
        if len(local) < 10:
            continue
        floor = float(np.quantile(local, .2))
        active = local > max(-55.0, floor+10)
        # Bridge brief within-syllable dips, but never long silence between remarks.
        indices = np.flatnonzero(active)
        groups: list[list[int]] = []
        for index in indices.tolist():
            if groups and index-groups[-1][-1] <= 8:
                groups[-1].append(index)
            else:
                groups.append([index])
        matched = False
        for group in groups:
            start, end = (lo+group[0])*step, (lo+group[-1]+1)*step
            if end <= a or start >= b or end-start < 40:
                continue
            # Require a bounded rise above the local noise, rather than constant hum.
            if group[0] == 0 or group[-1] == len(local)-1 or float(local[group].max()) < floor+15:
                continue
            recovered.append(dict(start_ms=max(0.0, start-1000/rate),
                                  end_ms=min(duration, end+2000/rate)))
            matched = True
        if not matched:
            unresolved.append(dict(start_ms=a, end_ms=b, reason='no_bounded_local_sound'))
    merged: list[dict[str, Any]] = []
    for row in sorted([*activities, *recovered], key=lambda r: r['start_ms']):
        if merged and row['start_ms'] <= merged[-1]['end_ms']:
            merged[-1] = dict(merged[-1], end_ms=max(merged[-1]['end_ms'], row['end_ms']))
        else:
            merged.append(dict(row))
    audit = dict(version=RECOVERY_VERSION, recovered_intervals=recovered, unresolved_tokens=unresolved,
                 input_activity_count=len(activities), output_activity_count=len(merged),
                 timing_basis='transcript_supported_local_microphone_activity',
                 lexical_alignment_verified=False)
    return merged, audit
