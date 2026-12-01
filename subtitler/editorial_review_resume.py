"""Resume a bounded assembled review without resetting its repair allowance."""
import json
from pathlib import Path

from .editorial_review_context import REVIEW_VERSION


def start_round(target: Path, binding: str) -> int:
    state_path = target/'resume-state.json'
    if state_path.exists():
        state = json.loads(state_path.read_text(encoding='utf-8'))
        if state['review_contract_version'] == REVIEW_VERSION:
            attempt = state['attempt']
            if state['phase'] == 'repairing':
                raise ValueError('Finish the recorded semantic repair before starting another audit')
            if state['selection_binding'] != binding:
                raise ValueError('Selection changed outside a recorded review repair')
            if not 0 <= attempt <= 2:
                raise ValueError('Assembled review repair allowance exhausted')
            return attempt
    # Compatible historical reviews already bind complete assembled coverage to
    # the exact selection. Reuse their current audit round rather than replay it.
    attempts = []
    folder = target/f'contract-{REVIEW_VERSION}'/f'selection-{binding[:16]}'
    for path in folder.glob('round-*/assembled-motion/coverage.json'):
        coverage = json.loads(path.read_text(encoding='utf-8'))
        if coverage['selection_binding'] == binding:
            attempts.append(int(path.parent.parent.name.removeprefix('round-')))
    attempt = max(attempts, default=0)
    if not 0 <= attempt <= 2:
        raise ValueError('Assembled review repair allowance exhausted')
    return attempt
