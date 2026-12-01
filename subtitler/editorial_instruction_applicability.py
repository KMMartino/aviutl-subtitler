"""Source-scenario classifications used only to omit irrelevant policy branches."""
from copy import deepcopy
from typing import Any

SCENARIOS = {
    'interruption_return': 'A real-world interruption or departure and a subsequent return to the activity.',
    'static_reference': 'Browsing or displaying a static reference (for example a reference page or diagram) with commentary.',
    'trigger_reaction': 'A spoken or expressive reaction to a mistake, crash, surprising sound, or other discrete audio trigger.',
}


def questions() -> list[dict[str, Any]]:
    return [dict(type='choice', name=name, instructions=(
        f'Does this source scope or its connected surrounding context contain this situation: {description} '
        'Classify source evidence, not a proposed edit or whether it deserves retention. '
        'Choose absent only when the observations and speech establish other activity throughout the scope '
        'and no connected context indicates this situation. Missing image samples or missing labels alone '
        'do not establish absence. Choose uncertain for incomplete, ambiguous or conflicting coverage.'),
        choices=[dict(value=value, description=value) for value in ('present', 'absent', 'uncertain')])
        for name, description in SCENARIOS.items()]


def apply_answers(facts: dict[str, Any], response: dict[str, Any],
                  frame_ids: list[str]) -> dict[str, Any]:
    if [a['name'] for a in response['answers']] != list(SCENARIOS):
        raise ValueError('Instruction applicability answer ownership mismatch')
    out = deepcopy(facts)
    out['instruction_applicability'] = dict(
        source_id=facts['source_id'], scope_ms=deepcopy(facts['scope_ms']), scenarios={})
    for answer in response['answers']:
        value = answer.get('choice')
        known = value in ('present', 'absent') and answer.get('confidence', 0) >= .9
        out['instruction_applicability']['scenarios'][answer['name']] = dict(
            status='decider' if known else 'unresolved', value=value if known else None,
            evidence_frame_ids=list(frame_ids))
    return out


def applicable(facts: dict[str, Any], name: str) -> bool:
    audit = facts.get('instruction_applicability')
    if not audit:
        return True
    if audit['source_id'] != facts['source_id'] or audit['scope_ms'] != facts['scope_ms']:
        raise ValueError('Instruction applicability crosses source ownership')
    row = audit['scenarios'].get(name, {})
    return not (row.get('status') == 'decider' and row.get('value') == 'absent')
