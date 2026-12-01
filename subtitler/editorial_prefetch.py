"""Factual pre-editor evidence selection and footage-based review identities."""
import hashlib
import json
from typing import Any


def selection_signature(plan: dict[str, Any], observations: list[dict[str, Any]]) -> str:
    sections = [{k: s.get(k) for k in ('start_ms', 'end_ms', 'treatment', 'transition', 'duration_frames')}
                for s in plan['sections']]
    return hashlib.sha256(json.dumps(dict(sections=sections, observations=observations),
                         sort_keys=True, ensure_ascii=False).encode()).hexdigest()


def vocal_scopes(packet: dict[str, Any]) -> list[tuple[int, int]]:
    a, b = packet['scope_ms']
    ranges = sorted((max(a, r['source_interval_ms'][0]), min(b, r['source_interval_ms'][1]))
                    for r in packet.get('vocal_observations', []) if r['kind'] not in ('breath', 'sniff'))
    merged: list[tuple[int, int]] = []
    for lo, hi in ranges:
        if hi <= lo:
            continue
        if merged and lo <= merged[-1][1]:
            merged[-1] = (merged[-1][0], max(hi, merged[-1][1]))
        else:
            merged.append((lo, hi))
    return [(lo, min(lo + 30000, hi)) for a, hi in merged for lo in range(int(a), int(hi), 30000)]


def context_times(packet: dict[str, Any], duration: int) -> list[int]:
    a, b = packet['scope_ms']
    units = packet.get('shared_story', {}).get('units', [])
    previous = [u for u in units if u['end_ms'] <= a]
    following = [u for u in units if u['start_ms'] >= b]
    lo = max(0, a - 12000, max((u['start_ms'] for u in previous), default=0))
    hi = min(duration, b + 12000, min((u['end_ms'] for u in following), default=duration))
    # Full local observations remain available; adjacent images add the actual
    # setup/result crossing ownership rather than only its textual summary.
    times = set(range(int(lo), int(a), 2000)) | set(range(int(b), int(hi), 2000))
    boundaries = sorted({r['source_ms'] for r in packet['boundaries']})
    picks = {boundaries[round(i * (len(boundaries)-1) / 7)] for i in range(8)} if boundaries else set()
    times.update(max(lo, min(hi - 1, round(t + offset))) for t in picks for offset in (-500, 0, 500))
    # A seek within the final frame can follow its presentation timestamp and yield no image.
    last_frame = max(0, duration - 17)  # One complete frame at the canonical 60 fps.
    return sorted({min(t, last_frame) for t in times})
