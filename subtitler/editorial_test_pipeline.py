"""Mandatory stage contract for the canonical experimental full runner."""
from collections.abc import Callable
from typing import Any

STAGES=(
    'source_evidence','integrated_collection','source_thoughts','shared_structure',
    'macro_culling','local_planning','requested_context','performance_context','semantic_handoffs',
    'narration_consolidation','global_integrity','export',
)


def completed_prefix(records: dict[str, Any]) -> dict[str, Any]:
    prefix = {}
    for name in STAGES:
        record = records.get(name, {})
        if record.get('status') != 'complete':
            break
        prefix[name] = record
    return prefix


def execute_stages(handlers: dict[str, Callable[[], Any]], observer: Callable[[str,str,Any], None],
                   completed: dict[str, Any] | None = None) -> dict[str, Any]:
    if set(handlers)!=set(STAGES):
        raise ValueError('Canonical pipeline must supply every enabled stage exactly once')
    outcomes=dict(completed or {})
    if set(outcomes) != set(STAGES[:len(outcomes)]):
        raise ValueError('Completed stages must form a contiguous prefix')
    for name in STAGES:
        if name in outcomes:
            observer(name,'reused',outcomes[name])
            continue
        observer(name,'running',None)
        try:
            result=handlers[name]()
        except Exception as error:
            observer(name,'blocked',str(error))
            raise
        outcomes[name]=result
        observer(name,'complete',result)
    return outcomes
