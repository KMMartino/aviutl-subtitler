"""Source-observed prop handling before editing; no retention or exact-cut authority."""
from copy import deepcopy
import math
from typing import Any

VERSION = 2
THRESHOLD = .9
MODEL = 'pplx-decider-v1.2'
POLICY = ('Object actions are sampled visual findings, not exact start/end or safe cut points. '
          'A frame already showing a held object is not its pickup onset. Resolution is unknown unless '
          'actual use/disposal was observed; disappearance alone does not prove it. These facts do not '
          'require retention: judge setup/use/outcome in the selected edit. Other relationships were not exhaustively checked.')
SUBJECT = ('the player character physically lifting, carrying, deploying or using a separate environmental '
           'prop, such as a loose board, barrel or throwable object. Exclude their ordinary equipped weapon, '
           'spell effects, background scenery, enemies, passive loot notifications and menu selection')


def scan_batches(packet: dict[str, Any]) -> list[list[dict[str, Any]]]:
    a, b = packet['scope_ms']
    frames = sorted(packet['frames'], key=lambda f:f['source_ms'])
    refs = {r['id'] for r in packet['evidence']}
    if len({f['id'] for f in frames}) != len(frames) or any(
            f['id'] not in refs or not a <= f['source_ms'] < b for f in frames):
        raise ValueError('Object-action scan has foreign or duplicate frame ownership')
    return [frames[i:i+8] for i in range(0, len(frames), 8)]


def scan_questions(frames: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [dict(type='predicate', name=f['id'], instructions=
                 f'In image {i+1} ({f["id"]}) specifically, is there clear visible evidence of {SUBJECT}? '
                 'A nearby object or interaction prompt alone is not physical handling. Do not infer it from other images.')
            for i, f in enumerate(frames)]


def scan_rows(frames: list[dict[str, Any]], response: dict[str, Any]) -> list[dict[str, Any]]:
    from .decisions_inspection import validate_answers
    validate_answers(response, scan_questions(frames))
    return [dict(frame_id=f['id'], source_ms=f['source_ms'],
                 status='observed' if a.get('probability',0) >= THRESHOLD and a['type']=='predicate' else 'unresolved',
                 probability=a.get('probability'))
            for f, a in zip(frames, response['answers'], strict=True)]


def action_candidates(rows: list[dict[str, Any]]) -> list[list[dict[str, Any]]]:
    groups: list[list[dict[str, Any]]] = []
    for row in sorted(rows, key=lambda r:r['source_ms']):
        if row['status'] != 'observed':
            continue
        if not groups or row['source_ms']-groups[-1][-1]['source_ms'] > 7000 or row['source_ms']-groups[-1][0]['source_ms'] > 14000:
            groups.append([])
        groups[-1].append(row)
    return groups


def detail_times(candidate: list[dict[str, Any]], scope: list[float], rate: float = 60) -> list[int]:
    a, b = scope
    lo = max(math.ceil(a*rate/1000), math.floor((candidate[0]['source_ms']-3500)*rate/1000))
    hi = min(math.ceil(b*rate/1000)-1, math.ceil((candidate[-1]['source_ms']+3500)*rate/1000))
    if hi < lo:
        raise ValueError('No native object-action samples inside source scope')
    return sorted({t for i in range(8) if a <= (t := round(round(lo+(hi-lo)*i/7)*1000/rate)) < b})


def detail_questions(frames: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return scan_questions(frames) + [dict(type='predicate',name='use-'+f['id'],instructions=
                 f'In image {i+1} ({f["id"]}) specifically, does the player visibly operate, throw, strike with '
                 'or deliberately release a separately handled environmental prop? Merely holding it is not '
                 'enough. Exclude an ordinary equipped weapon attack. Neighboring images identify the prop '
                 'but cannot establish an unseen action.') for i,f in enumerate(frames)] + [dict(type='predicate',name='visible_resolution',instructions=
                'Does this ordered sequence visibly show the SAME handled environmental prop being used or '
                'deliberately discarded after it was held/lifted? Require an actual observed use/release action. '
                'A later empty hand, vanished prop or item notification alone does not establish this.')]


def action_report(packet: dict[str, Any], candidate: list[dict[str, Any]],
                  frames: list[dict[str, Any]], response: dict[str, Any]) -> dict[str, Any]:
    from .decisions_inspection import validate_answers
    validate_answers(response, detail_questions(frames))
    refs = {r['id'] for r in packet['evidence']}
    if not candidate or any(r['frame_id'] not in refs for r in candidate):
        raise ValueError('Object-action anchor is not source-owned')
    a,b = packet['scope_ms']
    if not frames or len(frames)>8 or any(not a<=f['source_ms']<b for f in frames):
        raise ValueError('Object-action detail crosses source scope')
    count=len(frames)
    handling_answers=response['answers'][:count]
    use_answers=response['answers'][count:count*2]
    holding=[f['source_ms'] for f,r in zip(frames,handling_answers,strict=True)
             if r['type']=='predicate' and r['probability']>=THRESHOLD]
    use=[f['source_ms'] for f,r in zip(frames,use_answers,strict=True)
         if r['type']=='predicate' and r['probability']>=THRESHOLD]
    first=min([r['source_ms'] for r in candidate]+holding+use)
    preceding=[f['source_ms'] for f,r in zip(frames,handling_answers,strict=True)
               if r['type']=='predicate' and r['probability']<=1-THRESHOLD and f['source_ms']<first]
    resolution = response['answers'][-1]
    resolved = bool(use) and resolution.get('probability',0)>=THRESHOLD and resolution['type']=='predicate'
    return dict(version=VERSION,source_id=packet['source_id'],scope_ms=packet['scope_ms'],
                evidence_ids=[r['frame_id'] for r in candidate],
                first_handling_observed_ms=first,
                sampled_onset_bracket_ms=[max(preceding),first] if preceding else None,
                handling_samples_ms=sorted(set(holding+[r['source_ms'] for r in candidate])),use_samples_ms=use,
                resolution='observed_use_or_disposal' if resolved else 'unresolved',
                inspection_scope_ms=[frames[0]['source_ms'],frames[-1]['source_ms']],
                exact_cut_authority=False)


def action_view(packet: dict[str, Any], base_view: dict[str, Any], reports: list[dict[str, Any]]) -> dict[str, Any]:
    view = deepcopy(base_view)
    if view['source_id']!=packet['source_id'] or view['scope_ms']!=packet['scope_ms']:
        raise ValueError('Object-action view crosses ownership')
    refs = {r['id'] for r in packet['evidence']}
    for report in reports:
        if (report['source_id']!=packet['source_id'] or report['scope_ms']!=packet['scope_ms']
                or set(report['evidence_ids'])-refs or report['exact_cut_authority']):
            raise ValueError('Object-action report has foreign evidence or timing authority')
    if reports:
        context = view.setdefault('event_context',dict(events=[],links=[]))
        context['object_action_policy'] = POLICY
        context['object_actions'] = [{k:v for k,v in r.items() if k not in
                                     ('version','source_id','scope_ms','exact_cut_authority')} for r in reports]
    return view
