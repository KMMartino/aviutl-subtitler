"""Context checks for proposed omissions; no advance permission to select cuts."""
from typing import Any

from .decisions_inspection import validate_answers
from .editorial_decision_review import CHECKS, review_cases

VERSION = 4
MODEL = 'pplx-decider-v1.2'
SELECTION_POLICY = ('Choose activities and moments for their viewer value before selecting omissions. '
    'Compare a worthwhile activity with enough setup and outcome, a worthwhile outcome alone, and whole '
    'omission of a low-value activity. Consider the developing action and reaction together rather than '
    'assuming the first visible impact or end of a shout exhausts the highlight. An understandable join '
    'does not justify losing worthwhile material. Trim routine traversal and waiting when they add little; '
    'omit dependent introductions and conclusions with an omitted activity. Choose source-safe endpoints. '
    'Explain consequential selection choices in existing reasons and episode_choices.')
REVIEW_POLICY = ('These checks concern only context defects in the proposed edit. A negative result '
    'does not establish that omitted footage lacks value or justify its removal. Independently review '
    'selection value. Unknown is unresolved, not a defect or approval. Assess flagged defects from source '
    'evidence in this existing review; repair only material problems. Do not infer unseen mechanics.')


def questions() -> list[dict[str, Any]]:
    return [dict(type='predicate', name=kind, instructions=CHECKS[kind] +
        ' Check only the supplied proposed omission and the explicitly retained viewer material. '
        'True means a material context defect. This is not an assessment of whether the omitted activity '
        'is entertaining or worth keeping. Do not recommend omission because neighboring scenes remain '
        'understandable. Missing evidence is uncertainty; do not infer unseen actions or mechanics.')
        for kind in ('dangling_meaning', 'unfinished_event')]


def cases(plan: dict[str, Any], packet: dict[str, Any], context: dict[str, Any]) -> list[dict[str, Any]]:
    if plan['source_id'] != packet['source_id'] or any(
            not packet['scope_ms'][0] <= s['start_ms'] < s['end_ms'] <= packet['scope_ms'][1]
            for s in plan['sections']):
        raise ValueError('Omission review plan crosses source ownership')
    result=[]
    for case in review_cases(plan,packet,context):
        gap=case['material']['omitted_source']
        if gap['end_ms'] <= gap['start_ms']:
            continue
        # At most eight images: both sides of the actual splice, plus samples
        # inside the omitted interval. Never turn omitted evidence into viewer context.
        selected=[]
        for point in (gap['start_ms'],gap['end_ms']):
            edge=sorted(case['frames'],key=lambda f:abs(f['source_ms']-point))[:2]
            selected.extend(edge)
        interior=sorted((f for f in packet['frames'] if gap['start_ms'] <= f['source_ms'] < gap['end_ms']),
                        key=lambda f:f['source_ms'])
        if interior:
            selected.extend(interior[round(i*(len(interior)-1)/3)] for i in range(4))
        case['frames']=list({f['id']:f for f in selected}.values())
        case['material']['source_id']=packet['source_id']
        if any(not packet['scope_ms'][0] <= f['source_ms'] < packet['scope_ms'][1] for f in case['frames']):
            raise ValueError('Omission review images cross source ownership')
        result.append(case)
    return result


def finding(case: dict[str, Any], response: dict[str, Any] | None) -> dict[str, Any]:
    if response is not None:
        validate_answers(response,questions())
    results={}
    for index,kind in enumerate(('dangling_meaning','unfinished_event')):
        answer=response['answers'][index] if response is not None else {}
        probability=answer.get('probability')
        results[kind]=('possible_defect' if probability is not None and probability >= .9 else
                       'no_defect_detected' if probability is not None and probability <= .15 else 'unknown')
    gap=case['material']['omitted_source']
    return dict(out_ms=gap['start_ms'],in_ms=gap['end_ms'],context_checks=results)
