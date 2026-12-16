"""Experimental planner-only deferral of dense visual evidence, with intact authority."""
from copy import deepcopy
from typing import Any

POLICY = """This is a sparse visual overview, not an exhaustive event record. Dense per-frame
descriptions and most images were deferred; their source IDs/times remain in evidence.
Activity labels locate evidence but do not establish action completion or absence.
Episode summaries and treatment recommendations remain interpretations, not factual proof.
Resolve any consequential uncertain visual fact through available verification_requests;
if that facility is unavailable, report the missing evidence rather than inventing the fact.
Speech, story connections, dialogue/transition guards and permitted boundaries remain authoritative.
An unpictured event is not an event that did not happen. Omission remains an editorial choice.
"""


def deferred_view(packet: dict[str, Any], *, interval_ms: int = 15000) -> dict[str, Any]:
    """Reduce only planner payload; never modify the full packet used for validation/retrieval."""
    if interval_ms < 1000:
        raise ValueError('Deferred visual overview interval must be at least one second')
    view = deepcopy(packet)
    frames = sorted(packet['frames'], key=lambda f: f['source_ms'])
    if not frames:
        return view
    selected = {frames[0]['id'], frames[-1]['id']}
    last = frames[0]['source_ms']
    guards = packet.get('protected_visual_transitions', [])
    cue_times = {c['source_ms'] for c in packet.get('gameplay_audio_cues', {}).get('candidates', [])}
    for frame in frames:
        t = frame['source_ms']
        if t-last >= interval_ms:
            selected.add(frame['id'])
            last = t
        if t in cue_times or any(g['start_ms'] <= t <= g['end_ms'] for g in guards):
            selected.add(frame['id'])
    view['frames'] = [f for f in frames if f['id'] in selected]
    # Preserve literal character dialogue and transition descriptions. Other dense
    # event/UI prose is retrievable from original frames, not an upfront assertion.
    observations = []
    for row in packet.get('connected_episode_observations', []):
        if row.get('dialogue_role') in ('character_subtitle', 'uncertain') or row.get('transition_state') != 'stable':
            observations.append(deepcopy(row))
        else:
            observations.append({k: row[k] for k in ['frame_id', 'activity', 'dialogue_role', 'transition_state', 'loading_state'] if k in row})
    view['connected_episode_observations'] = observations
    view['deferred_visual_evidence'] = dict(policy=POLICY, overview_interval_ms=interval_ms,
        original_images=len(frames), supplied_images=len(view['frames']),
        authority='Original packet and source media remain intact; supplied images are overview only.')
    return view
