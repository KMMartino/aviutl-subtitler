"""Bounded speech referents established before editing; no mandatory retention."""
from copy import deepcopy
from typing import Any

from .decisions_inspection import validate_answers

VERSION = 2
MODEL = 'pplx-decider-v1.2'
THRESHOLD = .9
POLICY = ('Speech links identify supported referents, not mandatory dependencies or causal proof. '
          'Judge whether the selected scene supplies enough context, or omit the dependent remark with its activity. '
          'Visual anchors are sampled moments, not event extents or cut points. Outside-owner speech is context only. '
          'Unlisted links remain unresolved; do not infer independence. Original speech and timing stay authoritative.')


def tasks(packet: dict[str, Any]) -> list[dict[str, Any]]:
    a, b = packet['scope_ms']
    sid = packet['source_id']
    speech = packet.get('semantic_speech', [])
    context = {s['id']: s for s in packet.get('nearby_semantic_context', [])}
    context.update({s['id']: s for s in speech})
    if len({s['id'] for s in speech}) != len(speech) or any(
            s.get('source_id', sid) != sid or not a <= s['start_ms'] < s['end_ms'] <= b for s in speech):
        raise ValueError('Speech-link targets cross source ownership')
    if any(s.get('source_id', sid) != sid for s in context.values()):
        raise ValueError('Speech-link context crosses source ownership')
    frames = {f['id']: f for f in packet.get('frames', [])}
    refs = {e['id'] for e in packet.get('evidence', [])}
    if any(f['id'] not in refs or not a <= f['source_ms'] < b for f in frames.values()):
        raise ValueError('Speech-link frame crosses evidence ownership')
    observations = {o['frame_id']: o for o in packet.get('connected_episode_observations', [])}
    result = []
    for s in speech:
        # Candidate generation is mechanical. Proximity proposes alternatives;
        # only the model may establish an actual referent.
        nearby = sorted((f for f in frames.values()
                         if s['start_ms']-10000 <= f['source_ms'] <= s['end_ms']+3500),
                        key=lambda f: (abs(f['source_ms']-s['start_ms']), f['source_ms']))[:4]
        nearby.sort(key=lambda f: f['source_ms'])
        candidates = [dict(id=f['id'], kind='visual_sample', scope_ms=[f['source_ms'], f['source_ms']+1],
                           observation={k: v for k, v in observations.get(f['id'], {}).items() if k != 'frame_id'})
                      for f in nearby]
        prior = sorted((p for p in context.values() if s['start_ms']-90000 <= p['end_ms'] <= s['start_ms']
                        and p['id'] != s['id']), key=lambda p: p['end_ms'], reverse=True)[:3]
        candidates += [dict(id=p['id'], kind='speech', scope_ms=[p['start_ms'], p['end_ms']], text=p['text'],
                            context_only=not (a <= p['start_ms'] < p['end_ms'] <= b)) for p in prior]
        if not candidates:
            continue
        neighbors = sorted(context.values(), key=lambda p: abs(p['start_ms']-s['start_ms']))[:6]
        result.append(dict(source_id=sid, scope_ms=[a, b], speech=dict(
            id=s['id'], scope_ms=[s['start_ms'], s['end_ms']], text=s['text']),
            candidates=candidates, frames=nearby,
            nearby_speech=[dict(id=p['id'], text=p['text'], scope_ms=[p['start_ms'], p['end_ms']]) for p in neighbors]))
    return result


def questions(task: dict[str, Any]) -> list[dict[str, Any]]:
    return [dict(type='predicate', name=c['id'], instructions=
                 f'Does target utterance {task["speech"]["id"]} specifically refer to the object/action '
                 f'depicted by candidate {c["id"]}, or respond to/explain the content of that candidate speech? '
                 'Judge this candidate independently; multiple samples may depict the same referent. Require '
                 'matching specific content, not proximity or merely shared broad activity. A later visual '
                 'sample does not establish an earlier trigger. Fragmentary words, missing referents and '
                 'unclear visual actions are insufficient. Do not infer unseen causes, completion, value or '
                 'required retention.') for c in task['candidates']]


def report(task: dict[str, Any], response: dict[str, Any]) -> dict[str, Any]:
    validate_answers(response, questions(task))
    supported = [(c, answer['probability']) for c, answer in zip(task['candidates'], response['answers'], strict=True)
                 if answer['type'] == 'predicate' and answer['probability'] >= THRESHOLD
                 and c['scope_ms'][0] <= task['speech']['scope_ms'][1]]
    # Retain the strongest supported anchor. Other positives remain in the
    # audit rather than expanding editor context with several near duplicates.
    supported.sort(key=lambda pair: pair[1], reverse=True)
    selected, probability = supported[0] if supported else (None, None)
    return dict(version=VERSION, source_id=task['source_id'], scope_ms=task['scope_ms'],
                speech_id=task['speech']['id'], speech_scope_ms=task['speech']['scope_ms'],
                status='supported' if selected else 'unresolved', referent=selected,
                reference_probability=probability,
                candidate_probabilities={r['name']: r.get('probability') for r in response['answers']})


def linked_view(packet: dict[str, Any], base_view: dict[str, Any], reports: list[dict[str, Any]]) -> dict[str, Any]:
    if base_view['source_id'] != packet['source_id'] or base_view['scope_ms'] != packet['scope_ms']:
        raise ValueError('Speech-link view crosses source ownership')
    owned = {t['speech']['id']: t for t in tasks(packet)}
    seen = set()
    links = []
    for row in reports:
        identity = row['speech_id']
        if (identity not in owned or identity in seen or row['source_id'] != packet['source_id']
                or row['scope_ms'] != packet['scope_ms'] or row['speech_scope_ms'] != owned[identity]['speech']['scope_ms']):
            raise ValueError('Speech-link report crosses source ownership')
        seen.add(identity)
        if row['status'] != 'supported':
            continue
        referent = row['referent']
        if referent not in owned[identity]['candidates']:
            raise ValueError('Speech-link referent is not a supplied source candidate')
        # Text descriptions and confidence remain in audit; the editor gets
        # compact references to its existing source records, not duplicate prose.
        links.append(dict(speech_id=identity, refers_to=referent['id'], kind=referent['kind'],
                          referent_scope_ms=referent['scope_ms'], context_only=referent.get('context_only', False)))
    view = deepcopy(base_view)
    if links:
        event = view.setdefault('event_context', dict(events=[], links=[]))
        event['speech_links'] = links
        event['speech_link_policy'] = POLICY
        # Sparse views may have reduced these observations to activity labels.
        # Restore only referenced source observations in their existing field,
        # so an ID actually resolves to the object/action the prepass verified.
        selected_frames = {link['refers_to'] for link in links if link['kind'] == 'visual_sample'}
        source_observations = {o['frame_id']: o for o in packet.get('connected_episode_observations', [])}
        view['connected_episode_observations'] = [deepcopy(source_observations[o['frame_id']])
            if o['frame_id'] in selected_frames and o['frame_id'] in source_observations else o
            for o in view.get('connected_episode_observations', [])]
    return view
