"""Advisory activity treatments from source evidence, never executable cuts."""
from copy import deepcopy
from typing import Any

from .decisions_inspection import validate_answers

VERSION = 2
MODEL = 'pplx-decider-v1.2'
POLICY = ('Activity assessments precompare complete activity, outcome alone, and whole omission. '
          'Supported means a coherent treatment is available, not that it is the best edit. Choose among treatments; override when source evidence or neighboring '
          'retained scenes justify it. Unknown treatments remain unresolved. Unsupported means the supplied evidence did not support that treatment, not a prohibition. Labels are hypotheses, '
          'not verified events; no assessment prescribes a cut or mandatory retention. If omitting an activity, '
          'omit its dependent setup/conclusion too; if retaining it, supply sufficient context and resolution. '
          'Choose exact timing from the existing evidence and protected boundaries.')


def task(packet: dict[str, Any]) -> dict[str, Any]:
    a, b = packet['scope_ms']
    frames = sorted(packet['frames'], key=lambda f: f['source_ms'])
    if any(not a <= f['source_ms'] < b for f in frames):
        raise ValueError('Activity images cross source ownership')
    # Uniform samples bound the request; all textual observations remain available.
    selected = [frames[round(i*(len(frames)-1)/7)] for i in range(8)] if len(frames) > 8 else frames
    return dict(source_id=packet['source_id'], scope_ms=[a, b], frames=selected,
                activities=[dict(id=f'activity-{i}', label=row['purpose_ja']) for i, row in
                            enumerate(packet.get('treatment_route', {}).get('subepisodes', []))],
                observations=packet.get('connected_episode_observations', []),
                speech=packet.get('semantic_speech', []),
                neighboring_speech=packet.get('nearby_semantic_context', []),
                story=packet.get('shared_story', {}))


def questions(value: dict[str, Any]) -> list[dict[str, Any]]:
    alternatives = dict(
        complete='Does supplied evidence establish a meaningful activity with enough setup and resolution to make a coherent retained sequence, after trimming idle time?',
        outcome='Does supplied evidence establish a concrete result or reaction that can stand as an understandable scene with minimal context, without retaining the preceding process? A menu alone does not establish an acquisition or unlock.',
        omit='Can this activity be omitted together with its introduction and dependent conclusion, while neighboring independently worthwhile scenes remain understandable? Do not retain another scene solely because it was originally adjacent.')
    return [dict(type='predicate', name=a['id']+'-'+kind, instructions=
                 f'For proposed activity {a["label"]}: {question} '
                 'Evaluate coherence/availability, not whether this is the single best edit. '
                 'Different treatments may all be viable. Labels are unverified upstream hypotheses; '
                 'use source speech, observations and images rather than accepting their claims. '
                 'Require positive evidence; missing coverage cannot prove an independent outcome or '
                 'safe omission. Outside-owner context is not local editing authority.')
            for a in value['activities'] for kind,question in alternatives.items()]


def report(value: dict[str, Any], response: dict[str, Any]) -> dict[str, Any]:
    validate_answers(response, questions(value))
    answers={a['name']:a for a in response['answers']}
    rows=[]
    for activity in value['activities']:
        treatments={}
        for kind in ('complete','outcome','omit'):
            answer=answers[activity['id']+'-'+kind]
            probability=answer.get('probability')
            treatments[kind]=('supported' if probability is not None and probability >= .9 else
                              'unsupported' if probability is not None and probability <= .1 else 'unknown')
        rows.append(dict(activity,treatments=treatments))
    return dict(version=VERSION,source_id=value['source_id'],scope_ms=value['scope_ms'],
                activities=rows,raw_answers=response['answers'])


def assessed_view(packet: dict[str, Any], base: dict[str, Any], result: dict[str, Any]) -> dict[str, Any]:
    value = task(packet)
    if (base['source_id'] != value['source_id'] or base['scope_ms'] != value['scope_ms']
            or result['source_id'] != value['source_id'] or result['scope_ms'] != value['scope_ms']
            or [(r['id'], r['label']) for r in result['activities']] !=
            [(r['id'], r['label']) for r in value['activities']]):
        raise ValueError('Activity assessment crosses source ownership')
    view = deepcopy(base)
    if any(v != 'unknown' for r in result['activities'] for v in r['treatments'].values()):
        event = view.setdefault('event_context', dict(events=[], links=[]))
        event['activity_choices'] = [{k: r[k] for k in ('id', 'label', 'treatments')}
                                    for r in result['activities']]
    return view
