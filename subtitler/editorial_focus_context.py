"""Preserve connected entrances/exits when extracting disjoint review cases."""
from typing import Any


def focus_owners(indices: list[int], packets: dict[int, dict[str, Any]],
                 plans: dict[int, dict[str, Any]], black_choices: list[dict[str, Any]]) -> list[int]:
    selected = set(indices)
    changed = True
    while changed:
        changed = False
        for right in sorted(packets):
            left = right-1
            if left not in packets or (left in selected) == (right in selected):
                continue
            edge = packets[right]['scope_ms'][0]
            before = [s for s in plans[left]['sections'] if s['treatment'] != 'remove']
            after = [s for s in plans[right]['sections'] if s['treatment'] != 'remove']
            if not (before and after and before[-1]['treatment'] == after[0]['treatment'] == 'keep'
                    and before[-1]['end_ms'] == after[0]['start_ms'] == edge):
                continue
            thoughts = packets[left].get('speech_thoughts', []) + packets[right].get('speech_thoughts', [])
            events = packets[left].get('event_context', {}).get('events', []) + packets[right].get('event_context', {}).get('events', [])
            guards = packets[left].get('protected_visual_transitions', []) + packets[right].get('protected_visual_transitions', [])
            crossing = any(row['start_ms'] < edge < row['end_ms'] for row in thoughts + events + guards)
            black = any(row['start_ms'] <= edge <= row['end_ms'] for row in black_choices)
            if crossing or black:
                selected.update((left, right))
                changed = True
    return sorted(selected)
