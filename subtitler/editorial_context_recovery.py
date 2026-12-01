"""Source-bound recovery state and invalidation of changed editorial joins."""
from copy import deepcopy
from typing import Any
import hashlib
import json


def next_attempt(pending: dict[str, Any] | None) -> int:
    """A new request after completion must never reuse that completed round."""
    return pending['attempt'] + 1 if pending is not None else 0


def request_identity(job: dict[str, Any]) -> str:
    """Bind cached answers to the actual request, evidence, schema and model."""
    return hashlib.sha256(json.dumps(job, sort_keys=True, ensure_ascii=False).encode()).hexdigest()[:24]


def current_recovery(packet: dict[str, Any], candidate: dict[str, Any],
                     pending: dict[str, Any] | None) -> dict[str, Any] | None:
    """Only resume recovery of the installed decision, never an earlier repair."""
    if pending is None or pending['status'] == 'complete':
        return None
    material, latest = pending['packet'], pending['candidate']
    if (material['source_id'] != packet['source_id'] or
            material['scope_ms'] != packet['scope_ms'] or
            latest['source_id'] != packet['source_id']):
        raise ValueError('Context recovery belongs to another source or owner')
    binding = pending.get('input_binding')
    if binding is not None:
        return pending if binding == request_identity(dict(packet=packet, candidate=candidate)) else None
    # Legacy state has no full input identity. Only an exact match establishes
    # that no new decision, authority or evidence would be discarded.
    if candidate != pending.get('previous_candidate') or packet != material:
        return None
    return pending


def recovery_input(packet: dict[str, Any], candidate: dict[str, Any],
                   pending: dict[str, Any] | None) -> tuple[dict[str, Any], dict[str, Any]]:
    pending = current_recovery(packet, candidate, pending)
    if pending is None:
        return deepcopy(packet), deepcopy(candidate)
    material, latest = pending['packet'], pending['candidate']
    return deepcopy(material), deepcopy(latest)


def changed_joins(previous: dict[str, Any], candidate: dict[str, Any]) -> bool:
    def joins(plan: dict[str, Any]) -> set[tuple[int, int]]:
        retained = [s for s in plan['sections'] if s['treatment'] != 'remove']
        return {(left['end_ms'], right['start_ms']) for left, right in zip(retained, retained[1:])
                if left['end_ms'] != right['start_ms']}
    # Removed joins need no motion review; every new or moved join does.
    return bool(joins(candidate) - joins(previous))


def retained_boundaries(base: dict[str, Any], previous: dict[str, Any]) -> list[dict[str, Any]]:
    guards = (base.get('voice_cut_envelopes', []) + base.get('protected_game_dialogue', [])
              + base.get('protected_visual_transitions', []))
    points = {b['id']: b for b in previous['boundaries']+base['boundaries']}
    return sorted((b for b in points.values() if b['source_ms'] in previous['scope_ms'] or
                   not any(g['start_ms'] < b['source_ms'] < g['end_ms'] for g in guards)),
                  key=lambda b:(b['source_ms'],b['id']))
