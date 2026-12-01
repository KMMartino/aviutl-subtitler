"""Retain full connected narration context without sending an unrelated playthrough."""
from typing import Any


def bounded_context(sections: list[dict[str, Any]], thoughts: dict[str, Any],
                    speech: list[dict[str, Any]]) -> dict[str, Any]:
    narrated = [s for s in sections if s['treatment'] == 'narrate']
    if not narrated:
        return dict(sections=[], connected_thoughts=dict(thoughts=[]), semantic_speech=[])
    # Keep every section BETWEEN first and last narration: consolidation may cross
    # intervening original inserts or owners. Include one entrance and exit child.
    first = next(i for i, s in enumerate(sections) if s['treatment'] == 'narrate')
    last = max(i for i, s in enumerate(sections) if s['treatment'] == 'narrate')
    selected = sections[max(0, first-1):last+2]
    lo, hi = selected[0]['start_ms'], selected[-1]['end_ms']
    groups = [g for g in thoughts['thoughts'] if g.get('start_ms', hi) < hi and g.get('end_ms', lo) > lo]
    # Stored groups may lack timing; recover it from their source-owned members.
    refs = {r['id']: r for r in speech}
    if any('start_ms' not in g for g in thoughts['thoughts']):
        groups = [g for g in thoughts['thoughts'] if any(
            refs[mid]['start_ms'] < hi and refs[mid]['end_ms'] > lo for mid in g['member_ids'])]
    members = {mid for g in groups for mid in g['member_ids']}
    words = [r for r in speech if r['id'] in members or (r['start_ms'] < hi and r['end_ms'] > lo)]
    return dict(sections=selected, connected_thoughts=dict(thoughts, thoughts=groups), semantic_speech=words)


def isolated_parent(sections: list[dict[str, Any]], lookup: dict[str, float]) -> dict[str, Any] | None:
    """One narrated child needs no grouping decision or internal original inserts."""
    narrated = [s for s in sections if s['treatment'] == 'narrate']
    if len(narrated) != 1:
        return None
    child = narrated[0]
    # Preserve an existing complete purpose rather than invent a new brief.
    if not child.get('narration_purpose', '').strip():
        return None
    reverse = {value: key for key, value in lookup.items()}
    return dict(passages=[dict(start_id=reverse[child['start_ms']], end_id=reverse[child['end_ms']],
        purpose_ja=child['narration_purpose'], original_clips=[], handoff_hint_ja='',
        end_reason_ja='選択済みの単独ナレーションを終え、後続の原音へ渡す。')])
