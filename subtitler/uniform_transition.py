"""Release measured blank holds while retaining their surrounding transition."""
from typing import Any


def uniform_holds(metrics: list[dict[str, Any]], *, fps: float) -> list[tuple[float, float]]:
    if fps <= 0:
        raise ValueError('Native frame rate must be positive')
    step = 1000/fps
    if any(abs(b['source_ms']-a['source_ms']-step) > .01 for a,b in zip(metrics,metrics[1:])):
        raise ValueError('Uniform holds require consecutive native frames')
    spans = []
    i = 0
    while i < len(metrics):
        first = i
        level = metrics[i]['mean']
        while (i < len(metrics) and metrics[i]['maximum']-metrics[i]['minimum'] <= 4
               and abs(metrics[i]['mean']-level) <= 1):
            i += 1
        if i-first >= round(fps/2):
            # Leave one native frame either side of the independently measured hold.
            spans.append((metrics[first+1]['source_ms'],metrics[i-1]['source_ms']))
        i = max(i,first+1)
    return spans


def release_uniform_holds(guards: list[dict[str, Any]], spans: list[tuple[float, float]]) -> list[dict[str, Any]]:
    result = [dict(g) for g in guards]
    for lo,hi in spans:
        revised = []
        for guard in result:
            a,b = guard['start_ms'],guard['end_ms']
            if hi <= a or lo >= b:
                revised.append(guard)
                continue
            if a < lo:
                revised.append(dict(guard,end_ms=lo,open_end=False,timing_basis='transition_before_native_uniform_hold'))
            if hi < b:
                revised.append(dict(guard,start_ms=hi,open_start=False,timing_basis='transition_after_native_uniform_hold'))
        result = revised
    return result
