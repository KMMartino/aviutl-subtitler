"""Source-bound Decisions observations and reversible planner-only image reduction."""
from copy import deepcopy
from typing import Any

VERSION = 3
WINDOW_MS = 10500
MAX_IMAGES = 8  # Per short window, never a file-wide evidence limit.
THRESHOLD = .9
POLICY = """The evidence_handoff contains upstream source observations, not keep/remove instructions.
Their confidence describes that classification, not the edit's quality. 'not_observed' means no
change demonstrated in supplied samples, never proof nothing happened between them. Recurrence
in SOURCE is not proof the VIEWER has already seen a phase. Representative images summarize
only the supplied range; original images remain available through bounded missing_context
requests. Resolve unclear facts from original evidence. Keep/remove/narrate remains your decision.
Use supported classifications as supplied findings rather than re-answering their narrow
questions from scratch. Revisit them when conflicting evidence or broader context requires it.
Do not manufacture preservation obligations from these observations. Exact speech, connected
thoughts, dialogue and transition guards retain their existing authority.
An observed upgrade does not require retention: minor changes may be omitted when they add
little viewing value and no retained explanation depends on them.
An ongoing action sequence can be valuable without a discrete state change. Silence and
not_observed are not reasons by themselves to delete combat or anticipation.
"""


def windows(packet: dict[str, Any], *, window_ms: int = WINDOW_MS) -> list[dict[str, Any]]:
    if window_ms <= 0:
        raise ValueError('Evidence window must be positive')
    frames = sorted(packet['frames'], key=lambda f: (f['source_ms'], f['id']))
    if len({f['id'] for f in frames}) != len(frames):
        raise ValueError('Evidence handoff has duplicate frame ownership')
    a, b = packet['scope_ms']
    if any(not a <= f['source_ms'] < b for f in frames):
        raise ValueError('Evidence handoff has frames outside its owner')
    groups: list[list[dict[str, Any]]] = []
    for frame in frames:
        if not groups or len(groups[-1]) >= MAX_IMAGES or frame['source_ms']-groups[-1][0]['source_ms'] >= window_ms:
            groups.append([])
        groups[-1].append(frame)
    observations = {o['frame_id']: o for o in packet.get('connected_episode_observations', [])}
    result = []
    for i, group in enumerate(groups):
        lo = group[0]['source_ms']
        hi = groups[i+1][0]['source_ms'] if i+1 < len(groups) else b
        selected = [dict(observations[f['id']], source_ms=f['source_ms']) for f in group if f['id'] in observations]
        # Past source references establish only sampled recurrence, not an attempt
        # boundary, completed success or what a final viewer has seen.
        earlier = [f for f in frames if f['source_ms'] < lo-30000
                   and observations.get(f['id'], {}).get('activity') == 'combat']
        references = earlier[:1] + earlier[-1:] if earlier else []
        references = list({f['id']: f for f in references}.values())
        context = dict(source_id=packet['source_id'], scope_ms=[lo, hi],
            target_frame_ids=[f['id'] for f in group], observations=selected,
            source_speech=[r for r in packet.get('semantic_speech', []) if r['start_ms'] < hi and r['end_ms'] > lo],
            earlier_source_reference=[dict(f, observation=observations.get(f['id'], {})) for f in references],
            authority='sampled_source_only_not_viewer_knowledge_or_exact_speech')
        hazardous = len(selected) != len(group) or any(
            o.get('activity') in ['combat', 'scripted_sequence', 'uncertain']
            or o.get('dialogue_role') in ['character_subtitle', 'uncertain']
            or o.get('transition_state') != 'stable' for o in selected)
        result.append(dict(id=f'window-{i:04}', scope_ms=[lo, hi], frames=group,
                           references=references, context=context, protected=hazardous))
    return result


def questions(window: dict[str, Any]) -> list[dict[str, Any]]:
    def choice(name: str, instructions: str, choices: list[tuple[str, str]]) -> dict[str, Any]:
        return dict(type='choice', name=name, instructions=instructions,
                    choices=[dict(value=v, description=d) for v, d in choices])
    return [
        choice('representation', 'Considering ONLY target_frame_ids in chronological order, what is the minimum image '
            'representation that preserves their editing-relevant visual information? Similar appearance alone is insufficient. '
            'Preserve action, discovery, outcome, text changes and transitions. Unknown gaps are not proof of inactivity.', [
                ('single', 'One representative target image preserves the sampled information.'),
                ('endpoints', 'First and last target images preserve a change; intermediate target images add nothing material.'),
                ('sequence', 'Intermediate images convey material events, actions or changes.'),
                ('unknown', 'Cannot establish a sufficient reduced representation.')]),
        dict(type='predicate', name='representative_supported', instructions=
            f'Can target image {window["frames"][len(window["frames"])//2]["id"]} alone represent the editing-relevant '
            'visual information in ALL target samples? Evaluate this specific image, not which equally good image is best. '
            'True requires no loss of material event, outcome, discovery or readable text changes. Cosmetic particles, '
            'cursor blink and small idle animation need not be represented. This is a planning reference, not a reconstruction of motion.'),
        choice('state_change', 'Do target samples directly demonstrate a consequential change in item possession, upgrade, '
            'progression, revealed enemy/phase, completed interaction, failure or success? Mere cursor movement or reading '
            'a description is not execution. Judge actual images before trusting observation text.', [
                ('observed', 'A consequential change is demonstrated.'),
                ('not_observed', 'No consequential change is demonstrated in these samples.'),
                ('unknown', 'Evidence does not resolve the change.')]),
        choice('phase_recurrence', 'Do current target combat images show the same enemy-wave/phase as supplied '
            'earlier_source_reference? Same player, location or combat alone is insufficient. This is source recurrence, '
            'not viewer familiarity, repeated-attempt detection or proof an earlier phase succeeded. Without a combat '
            'comparison choose not_applicable or unknown.', [
                ('same_phase', 'Matching enemy group/phase is visibly evidenced in current and earlier source images.'),
                ('different_phase', 'Current enemy group/phase is visibly different from the earlier reference.'),
                ('not_applicable', 'No current combat phase to compare.'),
                ('unknown', 'No sufficient earlier reference or uncertain matching.')]),
        choice('setup_outcome', 'Within target samples ONLY, does a consequential introduced action have a visibly '
            'demonstrated outcome? Ordinary walking and browsing are not consequential setup. Do not invent a completion '
            'or call an outcome missing because this short window ends.', [
                ('demonstrated', 'A consequential setup and its result are both demonstrated here.'),
                ('setup_only', 'Consequential setup is shown but its result is not demonstrated here.'),
                ('not_applicable', 'No consequential setup/result pair is established.'),
                ('unknown', 'Cannot determine the action and outcome.')]),
    ]


def report(window: dict[str, Any], response: dict[str, Any]) -> dict[str, Any]:
    answers = response['answers']
    if [a.get('name') for a in answers] != [q['name'] for q in questions(window)]:
        raise ValueError('Evidence handoff question ownership mismatch')
    fields = {a['name']: dict(result=a.get('choice', 'unknown'), confidence=a.get('confidence', 0),
                            probabilities=a.get('probabilities', [])) for a in answers}
    representation = fields['representation']
    representative = next(a for a in answers if a['name']=='representative_supported')
    original_ids = [f['id'] for f in window['frames']]
    selected_ids = original_ids
    can_reduce = (not window['protected'] and len(original_ids) > 1
                  and representation['confidence'] >= THRESHOLD
                  and fields['state_change']['confidence'] >= THRESHOLD
                  and fields['state_change']['result'] == 'not_observed')
    if can_reduce and representation['result'] == 'single' and representative.get('probability', 0) >= THRESHOLD:
        selected_ids = [original_ids[len(original_ids)//2]]
    elif can_reduce and representation['result'] == 'endpoints':
        selected_ids = list(dict.fromkeys([original_ids[0], original_ids[-1]]))
    criteria = {key: value for key, value in fields.items() if key not in ['representation', 'representative_supported']}
    for key, value in criteria.items():
        value['status'] = 'supported_classification' if value['confidence'] >= THRESHOLD and value['result'] != 'unknown' else 'unresolved'
        # A narrow sampled absence is not a usable premise for dynamic menus.
        # Require independently sufficient unchanged imagery before promoting it.
        if key=='state_change' and value['result']=='not_observed' and not (
            not window['protected'] and representation['result']=='single'
            and representation['confidence']>=THRESHOLD and representative.get('probability',0)>=THRESHOLD):
            value['status']='unresolved'
    return dict(version=VERSION, source_id=window['context']['source_id'], id=window['id'],
        scope_ms=window['scope_ms'], source_frame_ids=original_ids, selected_frame_ids=selected_ids,
        earlier_reference_ids=[f['id'] for f in window['references']],
        criteria=criteria, protected=window['protected'], representation=representation,
        representative_supported_probability=representative.get('probability',0),
        authority='source_observations_not_editorial_instructions')


def planner_view(packet: dict[str, Any], records: list[dict[str, Any]], *, images: bool, criteria: bool) -> dict[str, Any]:
    view = deepcopy(packet)
    source_ids = {f['id'] for f in packet['frames']}
    seen: set[str] = set()
    for record in records:
        ids = set(record['source_frame_ids'])
        if record['source_id'] != packet['source_id'] or ids-source_ids or ids & seen:
            raise ValueError('Evidence handoff crosses source ownership or duplicates coverage')
        if not set(record['selected_frame_ids']) <= ids or not record['selected_frame_ids']:
            raise ValueError('Evidence handoff selected foreign or empty image coverage')
        seen.update(ids)
    if seen != source_ids:
        raise ValueError('Evidence handoff does not cover the supplied image sequence')
    if not criteria and (not images or sum(len(r['selected_frame_ids']) for r in records)==len(source_ids)):
        return view  # No difference means no additional prompt scaffolding.
    cards = []
    if images:
        selected = {identity for r in records for identity in r['selected_frame_ids']}
        view['frames'] = [f for f in packet['frames'] if f['id'] in selected]
        # Preserve observation text in this first experiment: isolate image reduction
        # from lossy text compression, and retain independently collected events.
    if criteria:
        for r in records:
            established = {key: dict(result=v['result'], confidence=v['confidence'])
                           for key, v in r['criteria'].items() if v['status'] == 'supported_classification'
                           and v['result'] != 'not_applicable'}
            if established:
                cards.append(dict(scope_ms=r['scope_ms'], criteria=established,
                    source_frame_ids=r['source_frame_ids'], earlier_reference_ids=r['earlier_reference_ids']))
    view['evidence_handoff'] = dict(version=VERSION, policy=POLICY, criteria=cards,
        original_image_count=len(packet['frames']), supplied_image_count=len(view['frames']),
        uncertain_windows=sum(any(v['status']=='unresolved' for v in r['criteria'].values()) for r in records))
    return view


def image_candidate(window: dict[str, Any]) -> bool:
    """Start with static menu candidates; avoid new calls on protected action."""
    rows=window['context']['observations']
    return (not window['protected'] and len(window['frames'])>1 and bool(rows)
            and all(r.get('activity')=='menu' for r in rows)
            and len({r.get('screen_text_ja','') for r in rows})==1)


def passthrough(window: dict[str, Any]) -> dict[str, Any]:
    ids=[f['id'] for f in window['frames']]
    return dict(version=VERSION,source_id=window['context']['source_id'],id=window['id'],scope_ms=window['scope_ms'],
        source_frame_ids=ids,selected_frame_ids=ids,earlier_reference_ids=[],
        criteria={key:dict(result='unknown',confidence=0,status='unresolved',probabilities=[])
                  for key in ['state_change','phase_recurrence','setup_outcome']},
        protected=window['protected'],representation=dict(result='sequence',confidence=0),
        authority='deterministic_passthrough_no_model_classification')
