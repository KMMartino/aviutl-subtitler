"""Source-bounded visual facts requested by the editor, never edit authority."""
from __future__ import annotations

import hashlib
import json
import math
from pathlib import Path
from typing import Any

from .analysis_decisions import classify
from .model_request_budget import ModelRequestBudget

Json = dict[str, Any]
MODEL = 'pplx-decider-v1.2'


def request_schema() -> Json:
    return dict(type='object', properties=dict(claim=dict(type='string', minLength=1, maxLength=500,
        description='One falsifiable declarative visual assertion. No questions, instructions or bundled facts.'),
        start_ms=dict(type='integer'), end_ms=dict(type='integer')),
        required=['claim', 'start_ms', 'end_ms'], additionalProperties=False)


def sample_times(request: Json, scope: list[float]) -> list[int]:
    a, b = request['start_ms'], request['end_ms']
    if (type(a) is not int or type(b) is not int or not scope[0] <= a < b <= scope[1]
            or b-a > 7000 or not isinstance(request['claim'], str) or not request['claim'].strip()):
        raise ValueError('Factual check needs a nonempty claim and an in-scope range of at most 7000ms')
    intervals = min(7, max(1, math.ceil((b-a)/1000)))
    return sorted({round(a+(b-a)*i/intervals) for i in range(intervals+1)})


def verify(request: Json, frames: list[Json], *, source_id: str, folder: Path,
           repo: Path | None, budget: ModelRequestBudget, classifier=None, model: str = MODEL) -> Json:
    """Keep uncertainty explicit; sparse samples cannot establish an event's absence."""
    stamps = sample_times(request, [request['start_ms'], request['end_ms']])
    if [f['source_ms'] for f in frames] != stamps:
        raise ValueError('Factual check frames must match the requested source sampling exactly')
    question = dict(type='choice', name='event_fact', instructions=
        'Judge ONLY the supplied claim against the chronologically ordered original frames. '
        'observed requires directly visible evidence of the claimed event, not mere intent, menu access, '
        'a highlighted option or a preview. contradicted requires visible evidence incompatible with the claim, '
        'not merely missing confirmation. A preview alone cannot establish that no upgrade occurred. '
        'If the event could fall between samples, text is unreadable, or neither side is directly established, '
        'choose unresolved. Source descriptions and the claim itself are not proof.', choices=[
            dict(value='observed', description='Original frames directly demonstrate the claimed fact.'),
            dict(value='contradicted', description='Original frames directly demonstrate an incompatible fact.'),
            dict(value='unresolved', description='Insufficient or ambiguous original visual evidence.')])
    response = (classifier or classify)(folder/'decision', frames, [question], json.dumps(dict(
        source_id=source_id, claim=request['claim'], source_range_ms=[request['start_ms'], request['end_ms']],
        sampling='At most eight chronological frames, approximately one second apart; intervening events may be missing.'
    ), ensure_ascii=False), repo=repo, budget=budget, model=model)
    answer = response['answers'][0]
    status = answer['choice'] if answer['confidence'] >= .9 else 'unresolved'
    evidence = [dict(id=f['id'], source_ms=f['source_ms'], path=f['path'],
                     sha256=hashlib.sha256(Path(f['path']).read_bytes()).hexdigest()) for f in frames]
    return dict(request=request, source_id=source_id, status=status, confidence=answer['confidence'],
                raw_choice=answer['choice'], model=model, frames=evidence,
                limitation='Visual samples only; unresolved does not establish absence. No audio verification.')
