"""Selectable source-frame choices for explicit bounded visual requests, not join certificates."""
from copy import deepcopy
import math
from typing import Any


def requested_visual_times(packet: dict[str, Any], requests: list[dict[str, Any]]) -> list[int]:
    """Use the source half-second grid in the first 30 seconds of each request."""
    points = {b['id']: b['source_ms'] for b in packet['boundaries']}
    owner_start, owner_end = packet['scope_ms']
    times: set[int] = set()
    for request in requests:
        if request['kind'] != 'visual_detail':
            continue
        start, end = points[request['start_id']], points[request['end_id']]
        if end <= start:
            raise ValueError('Visual request must have ordered boundaries')
        lo, hi = max(owner_start, start), min(owner_end, end, start + 30000)
        times.update(t for t in range(math.ceil(lo / 500) * 500, math.ceil(hi), 500)
                     if owner_start < t < owner_end)
    return sorted(times)


def available_requested_visual_times(packet: dict[str, Any], requests: list[dict[str, Any]]) -> list[int]:
    """Return new selectable times before collecting any source frames."""
    known_times = {b['source_ms'] for b in packet['boundaries']}
    guards = (packet.get('voice_cut_envelopes', packet.get('protected_audio', []))
              + packet.get('protected_game_dialogue', [])
              + packet.get('protected_visual_transitions', []))
    return [t for t in requested_visual_times(packet, requests)
            if t not in known_times and not any(g['start_ms'] < t < g['end_ms'] for g in guards)]


def enrich_requested_boundaries(packet: dict[str, Any], requests: list[dict[str, Any]],
                                frames: list[dict[str, Any]]) -> dict[str, Any]:
    """Preserve identity/old IDs; add only evidenced, unguarded local choices.

    Frames must be supplied by the source-bound frame collector and already belong
    to the packet. Their presence does not certify motion, meaning or an actual join.
    """
    result = deepcopy(packet)
    known_ids = {b['id'] for b in packet['boundaries']}
    packet_frames = {f['id']: f for f in packet['frames']}
    supplied = {}
    for frame in frames:
        if frame.get('source_id', packet['source_id']) != packet['source_id']:
            raise ValueError('Requested frame belongs to another source')
        if packet_frames.get(frame['id']) == frame and frame.get('path'):
            supplied[frame['source_ms']] = frame
    added = []
    for t in available_requested_visual_times(packet, requests):
        if t not in supplied:
            continue
        boundary_id = f'requested-visual-edge-{t}'
        if boundary_id in known_ids:
            raise ValueError('Requested boundary ID conflicts with an existing boundary')
        boundary = dict(id=boundary_id, source_ms=t)
        result['boundaries'].append(boundary)
        added.append(dict(boundary, frame_id=supplied[t]['id']))
    result['boundaries'].sort(key=lambda b: (b['source_ms'], b['id']))
    result['requested_visual_boundary_refinement'] = dict(
        source_id=packet['source_id'], scope_ms=list(packet['scope_ms']),
        candidates=added, authority='source-frame-backed selectable choices; actual joins require review')
    return result
