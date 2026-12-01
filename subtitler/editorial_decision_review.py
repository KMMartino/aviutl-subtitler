"""Bounded source-owned review packets; never infer acceptance from missing coverage."""
from __future__ import annotations

from typing import Any
from .editorial_completion import VIEWER_COMPLETION_POLICY

REVIEW_POLICY_VERSION = 4
CHECKS = {
    'dangling_meaning': 'Does the incoming retained commentary depend on a specific fact, action or statement absent from the viewer material? '
        'Also check whether outgoing retained speech stops before completing its actual thought. Generic acknowledgements need no specific antecedent. '
        'Judge the supplied transcript as connected meaning, not ASR punctuation. Do not flag ordinary topic changes.',
    'unfinished_event': 'Does retained material introduce a meaningful action, objective, discovery or encounter whose necessary outcome is omitted? '
        'Ordinary walking, ladders and incidental movement need not be completed. A removed episode needs no payoff if its setup was also removed. '
        'A changed attempt is allowed when the remaining lead-in/outcome is intelligible. Flag consequential missing payoff, not mere visual difference. '
        + VIEWER_COMPLETION_POLICY,
    'idle_time': 'Is retained microphone-quiet time around this edit clearly noncontributing waiting/menu/recovery footage, rather than meaningful '
        'action, anticipation, a scripted interaction or intentional reaction? Quiet alone is not a defect. Use actual observed events and supplied quiet intervals.',
    'treatment': 'Is this edit materially inconsistent with actual source events: narrating a trivial no-change inspection without needed context, '
        'repeating the narrated episode immediately in original footage, or removing meaningful combat/purchases while claiming nothing happened? '
        'Narration may consolidate original voice inserts. Do not flag a valid alternative solely because another edit is preferable.',
    'transition': 'Does this join have a materially jarring or misleading transition given the supplied visual findings and source sequence? '
        'A tiny same-scene skip must justify its disruption. Coherent large omissions and mid-movement cuts can be valid; a motion match requires a hard cut. '
        'Crossfade can soften visual mismatch but cannot fix missing meaning. Ordinary scene differences alone are not defects.',
}


def _overlap(row: dict[str, Any], a: float, b: float) -> bool:
    return row.get('start_ms', b) < b and row.get('end_ms', a) > a


def review_cases(plan: dict[str, Any], packet: dict[str, Any], context: dict[str, Any]) -> list[dict[str, Any]]:
    retained = [s for s in plan['sections'] if s['treatment'] != 'remove']
    cases = []
    source = packet.get('connected_episode_observations', [])
    frame_times = {f['id']: f['source_ms'] for f in packet['frames']}
    edges = context.get('edge_frames', [])
    for index, (left, right) in enumerate(zip(retained, retained[1:])):
        if left['end_ms'] == right['start_ms'] and left['treatment'] == right['treatment'] == 'keep':
            continue
        a, b = left['end_ms'], right['start_ms']
        # The native timeline and removed source content are distinct from viewer context.
        viewer = []
        for side, section in [('outgoing', left), ('incoming', right)]:
            lo, hi = (max(section['start_ms'], section['end_ms']-30000), section['end_ms']) if side == 'outgoing' else (
                section['start_ms'], min(section['end_ms'], section['start_ms']+30000))
            speech = [s for s in packet['semantic_speech'] if _overlap(s, lo, hi) and section['treatment'] == 'keep']
            observations = [o for o in source if lo <= frame_times.get(o['frame_id'], -1) < hi]
            viewer.append(dict(side=side, start_ms=section['start_ms'], end_ms=section['end_ms'],
                treatment=section['treatment'], narration=section.get('narration_purpose', ''),
                facts=section.get('facts', []), original_speech=speech, observations=observations))
        scope = (max(packet['scope_ms'][0], a-30000), min(packet['scope_ms'][1], b+30000))
        source_speech = [s for s in packet['semantic_speech'] if _overlap(s, *scope)]
        observations = [o for o in source if scope[0] <= frame_times.get(o['frame_id'], -1) < scope[1]]
        images = []
        for point in [a, b]:
            available = sorted([f for f in edges if abs(f['source_ms']-point) <= 3500], key=lambda f: f['source_ms'])
            images.extend(available)
        images = list({f['id']: f for f in images}.values())
        material = dict(source_id=packet['source_id'], source_scope_ms=scope, viewer=viewer,
            proposed_omission_claims=[dict(start_ms=s['start_ms'],end_ms=s['end_ms'],reason=s.get('reason',''))
                for s in plan['sections'] if s['treatment']=='remove' and _overlap(s,a,b)],
            omitted_source=dict(start_ms=a, end_ms=b, speech=[s for s in source_speech if _overlap(s, a, b)],
                observations=[o for o in observations if a <= frame_times.get(o['frame_id'], -1) < b]),
            source_context=dict(speech=source_speech, observations=observations),
            transition=dict(kind=right['transition'], duration_frames=right['duration_frames'], relation=right['relation']),
            quiet_intervals=[r for r in context.get('outgoing_mic_quiet', []) if _overlap(r, *scope)],
            localized_visual_findings=[r for r in context.get('localized_join_findings', [])
                if any(abs(float(r.get(k, -100000))-point) < 1000 for k in ['out_ms','in_ms'] for point in [a,b])])
        # Each source observation appears once; explicit selection status separates
        # visible viewer evidence from omitted context and planner claims.
        timeline=[]
        for observation in observations:
            t=frame_times[observation['frame_id']]
            if left['start_ms']<=t<left['end_ms']:
                status='outgoing'
            elif right['start_ms']<=t<right['end_ms']:
                status='incoming'
            elif any(s['start_ms']<=t<s['end_ms'] for s in retained):
                status='other_retained'
            else:
                status='omitted'
            timeline.append(dict(observation,source_ms=t,selection_status=status))
        material['source_context']['observations']=timeline
        material['omitted_source'].pop('observations')
        for side in material['viewer']:
            side.pop('observations')
        # Long gaps, absent native images, and missing observations cannot be silently accepted.
        eligible = b-a <= 120000 and bool(observations) and bool(images) and all(
            v['original_speech'] or any(o['selection_status']==v['side'] for o in timeline) or v['narration'] for v in viewer)
        cases.append(dict(id=f'join-{index:03}', material=material, frames=images, eligible=eligible))
    return cases


def review_questions() -> list[dict[str, Any]]:
    return [dict(type='predicate', name=name, instructions=instruction +
        ' True means a material defect needing review. Evaluate only this proposed edit. '
        'If crucial evidence is missing, do not confidently certify that no defect exists.') for name,instruction in CHECKS.items()]


def disposition(result: dict[str, Any]) -> str:
    answers = result['answers']
    if [a.get('name') for a in answers] != list(CHECKS):
        raise ValueError('Planning Decisions review coverage mismatch')
    if any(a['type'] != 'predicate' for a in answers):
        return 'sol_review'
    return 'accepted' if all(a['probability'] <= .1 for a in answers) else 'sol_review'
