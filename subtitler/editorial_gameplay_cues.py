"""Local gameplay energy landmarks, never semantic labels or mandatory cut points."""
from __future__ import annotations

import math
from typing import Any

import numpy as np
from numpy.typing import NDArray


def energy_cues(samples: NDArray[np.float32], start_ms: int, *, rate: int = 4000,
                maximum: int = 8) -> list[dict[str, Any]]:
    """Select separated energy rises/peaks across time; no microphone input is used."""
    width, hop = max(1, rate // 50), max(1, rate // 100)
    if len(samples) < width or maximum <= 0:
        return []
    # Squared cumulative sums avoid allocating an owner-sized window matrix.
    power = np.concatenate(([0.0], np.cumsum(samples.astype(np.float64) ** 2)))
    offsets = np.arange(0, len(samples)-width+1, hop)
    db = 10*np.log10(np.maximum((power[offsets+width]-power[offsets])/width, 1e-12))
    candidates = []
    for i in range(20, len(db)-1):
        rise = float(db[i]-np.mean(db[i-20:i]))
        if db[i] < -45 or db[i] < db[i-1] or db[i] <= db[i+1] or rise < 4:
            continue
        candidates.append(dict(source_ms=start_ms+round((int(offsets[i])+width/2)*1000/rate),
                               peak_dbfs=round(float(db[i]), 2), rise_db=round(rise, 2)))
    # One candidate per temporal region prevents a single noisy battle monopolizing the set.
    duration_ms = len(samples)*1000/rate
    output: list[dict[str, Any]] = []
    for region in range(maximum):
        rows = [r for r in candidates if int((r['source_ms']-start_ms)*maximum/duration_ms) == region
                and all(abs(r['source_ms']-x['source_ms']) >= 500 for x in output)]
        if rows:
            output.append(max(rows, key=lambda r: r['rise_db'] + .25*r['peak_dbfs']))
    return output


def safe_cues(cues: list[dict[str, Any]], packet: dict[str, Any]) -> list[dict[str, Any]]:
    """Round to the export grid, rejecting protected speech, dialogue and transitions."""
    guards = (packet.get('voice_cut_envelopes', packet.get('protected_audio', []))
              + packet.get('protected_game_dialogue', []) + packet.get('protected_visual_transitions', []))
    a, b = packet['scope_ms']
    rate = packet.get('export_rate', 60)
    result = []
    for cue in cues:
        t = math.ceil(math.ceil(cue['source_ms']*rate/1000)*1000/rate)
        if a < t < b and not any(g['start_ms'] < t < g['end_ms'] for g in guards):
            result.append(dict(cue, source_ms=t))
    return result
