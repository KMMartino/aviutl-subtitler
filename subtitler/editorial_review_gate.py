"""Skip redundant model cut review only when no footage is transformed."""
from typing import Any


def needs_editorial_review(plan: dict[str, Any]) -> bool:
    sections = plan.get('sections')
    return not (isinstance(sections, list) and bool(sections)
                and all(isinstance(row, dict) and row.get('treatment') == 'keep' for row in sections)
                and plan.get('continuation_status') == 'sufficient_context'
                and not plan.get('missing_context'))
