"""Source-grounded narration outlines, independent of audio-return decisions."""
import json
from typing import Any

VERSION = 3


def facts_for(sections: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    return {f'fact-{i}-{j}': dict(fact, source_start_ms=s['start_ms'], source_end_ms=s['end_ms'])
            for i, s in enumerate(sections) for j, fact in enumerate(s.get('facts', []))}


def frame_time(identity: str, frame_times: dict[str, int] | None = None) -> int | None:
    if frame_times is not None:
        return frame_times.get(identity)
    if 'frame-' in identity:
        try:
            return int(identity.rsplit('-', 1)[1])
        except ValueError:
            return None
    return None


def _fact_times(fact: dict[str, Any], frame_times: dict[str, int] | None = None) -> list[int]:
    ids = list(fact.get('evidence_ids', []))
    anchor = fact.get('anchor_frame_id')
    if anchor and anchor not in ids:
        ids.append(anchor)
    return [t for fid in ids if (t := frame_time(fid, frame_times)) is not None]


def build_outline_request(run: Any, sections: list[dict[str, Any]], speech: dict[str, Any],
                          thoughts: Any, *, frame_times: dict[str, int] | None = None) -> tuple[dict[str, Any], dict[str, int]]:
    from .editorial_consolidation_context import bounded_context
    facts = facts_for(sections)
    times = {s[key] for s in sections for key in ('start_ms', 'end_ms')}
    times.update(t for f in facts.values() for t in _fact_times(f, frame_times))
    lookup = {f'point-{i}': t for i, t in enumerate(sorted(times))}
    reverse = {t: k for k, t in lookup.items()}

    def obj(fields: dict[str, Any]) -> dict[str, Any]:
        return dict(type='object', properties=fields, required=list(fields), additionalProperties=False)

    edge = dict(type='string', enum=list(lookup))
    support = obj(dict(start_id=edge, end_id=edge,
                       fact_ids=dict(type='array', minItems=1, items=dict(type='string', enum=list(facts)))))
    point = obj(dict(text_ja=dict(type='string'), supports=dict(type='array', minItems=1, items=support)))
    narrated = [s for s in sections if s['treatment'] == 'narrate']
    parent = obj(dict(start_id=dict(type='string', enum=[reverse[s['start_ms']] for s in narrated]),
                      end_id=dict(type='string', enum=[reverse[s['end_ms']] for s in narrated]),
                      title_ja=dict(type='string'), end_reason_ja=dict(type='string'), points=dict(type='array', minItems=1, items=point)))
    schema = obj(dict(sequence_contract_version=dict(type='integer', enum=[VERSION]),
                      passages=dict(type='array', items=parent)))
    context = bounded_context(sections, thoughts, speech['semantic_speech'])
    context['facts_by_id'] = facts
    context['boundaries'] = [dict(id=k, source_ms=v) for k, v in lookup.items()]
    policy = ('Create continuous narration outlines in Japanese. Group the same ongoing objective into one sequence; '
              'One ongoing narrated story remains one sequence through choices, corrections and intervening original commentary. '
              'Inherited narrate/keep sections are source-selection tasks, not successive narration episodes. '
              'A separate sequence starts a genuinely separate objective after intervening normal gameplay; another '
              'step of the same preparation is NOT a new sequence. Explain the actual objective conclusion in end_reason_ja, '
              'not a forced handoff to commentary. Cover each inherited narrate section exactly once, beginning and ending '
              'on narrated section edges. '
              'Write an ordered bullet outline, not a script or a summary paragraph. Each point states something '
              'worth telling the audience, with one or more supporting footage ranges and their supplied fact IDs. '
              'Combine related details; avoid reciting every stat or rationale. Preserve meaningful choices, effects '
              'and corrections without claiming outcomes absent from the facts. Keep each point concise. '
              'The outer sequence is continuous source footage for the editor, including the lead-in and tail in its '
              'narrated sections. Never span a narration sequence across a locked cutscene. '
              'Within it, choose recommended keeps that show the supporting action or visual result. '
              'Use frame times and section context to bracket each usable select. Each range must contain a cited '
              'evidence frame. Selects are recommendations within the continuous footage. They do not split the media '
              'or prescribe audio. Points may reference multiple disjoint ranges or overlap where '
              'the same footage supports distinct points. Do not design returns, narration pauses, audio mixes or handoffs.\n')
    return dict(operation='all-narration-consolidation', model='gpt-6.1-terra', reasoning_effort='low',
                images=[], schema=schema, prompt=policy+json.dumps(run.editorial_payload(context), ensure_ascii=False)), lookup


def resolve_outline(value: dict[str, Any], sections: list[dict[str, Any]],
                    lookup: dict[str, int], *, frame_times: dict[str, int] | None = None,
                    locked_cutscenes: list[tuple[int, int]] | None = None) -> list[dict[str, Any]]:
    facts = facts_for(sections)
    parents = []
    covered: set[tuple[int, int]] = set()
    cursor = 0
    for parent in value['passages']:
        a, b = lookup[parent['start_id']], lookup[parent['end_id']]
        children = [s for s in sections if a <= s['start_ms'] and s['end_ms'] <= b]
        if not cursor <= a < b or not children or children[0]['start_ms'] != a or children[-1]['end_ms'] != b or any(
                children[i]['treatment'] != 'narrate' for i in (0, -1)):
            raise ValueError('Outline must use ordered narrated child edges')
        if locked_cutscenes and any(lo < b and hi > a for lo, hi in locked_cutscenes):
            raise ValueError('Narration sequence cannot absorb a locked cutscene')
        if not parent['title_ja'].strip() or not parent['end_reason_ja'].strip() or not parent['points']:
            raise ValueError('Outline needs a title and points')
        for point in parent['points']:
            if not point['text_ja'].strip() or not point['supports']:
                raise ValueError('Narration point needs text and supporting footage')
            for support in point['supports']:
                lo, hi = lookup[support['start_id']], lookup[support['end_id']]
                if not a <= lo < hi <= b or not support['fact_ids']:
                    raise ValueError('Supporting footage outside narration sequence')
                for identity in support['fact_ids']:
                    fact = facts[identity]
                    if not a <= fact['source_start_ms'] < fact['source_end_ms'] <= b or not any(
                            lo <= t < hi for t in _fact_times(fact, frame_times)):
                        raise ValueError('Supporting range does not contain cited source evidence')
                support.update(start_ms=lo, end_ms=hi)
        parent.update(start_ms=a, end_ms=b, sequence_contract_version=VERSION,
                      purpose_ja=parent['title_ja']+'\n'+'\n'.join('・'+p['text_ja'] for p in parent['points']),
                      original_clips=[], handoff_hint_ja='')
        covered.update((s['start_ms'], s['end_ms']) for s in children if s['treatment'] == 'narrate')
        cursor = b
        parents.append(parent)
    if covered != {(s['start_ms'], s['end_ms']) for s in sections if s['treatment'] == 'narrate'}:
        raise ValueError('Outline omitted a narrated child')
    return parents
