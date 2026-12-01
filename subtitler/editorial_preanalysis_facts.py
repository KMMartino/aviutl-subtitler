"""Reuse source classifications without promoting editorial proposals into facts."""
from copy import deepcopy
from typing import Any

from .editorial_episode_roles import ROLES

VERSION = 1
POLICY = ('Reuse supplied episode roles and encounter_form unless source evidence conflicts. '
          'treatment_route is editorial advice, not a source fact. Unresolved establishes no absence.')
ENCOUNTERS = ('ordinary','wave_retries','boss_retries','boss_battle')


def source_facts(packet: dict[str, Any]) -> dict[str, Any]:
    sid = packet['source_id']
    if packet.get('prepass_analysis',{}).get('source_id',sid) != sid:
        raise ValueError('Pre-analysis classifications cross sources')
    a,b = packet['scope_ms']
    refs = {r['id'] for r in packet['evidence']}
    roles = packet.get('episode_roles',[])
    cursor = a
    valid_roles = bool(roles)
    for row in roles:
        lo,hi = row.get('start_ms'),row.get('end_ms')
        if (row.get('source_id',sid)!=sid or row.get('role') not in ROLES or lo!=cursor
                or not isinstance(hi,(int,float)) or not lo<hi<=b
                or not row.get('evidence_ids') or set(row['evidence_ids'])-refs):
            valid_roles = False
            break
        cursor = hi
    valid_roles = valid_roles and cursor==b
    units = sorted((u for u in packet.get('shared_story',{}).get('units',[])
                    if u.get('start_ms',b)<b and u.get('end_ms',a)>a),key=lambda u:u['start_ms'])
    cursor = a
    kinds = set()
    valid_units = bool(units)
    for unit in units:
        if unit.get('kind') not in ENCOUNTERS or max(a,unit['start_ms'])!=cursor:
            valid_units = False
            break
        cursor = min(b,unit['end_ms'])
        kinds.add(unit['kind'])
    encounter = next(iter(kinds)) if valid_units and cursor==b and len(kinds)==1 else None
    dialogues = packet.get('protected_game_dialogue',[])+packet.get('optional_game_dialogue',[])
    for row in dialogues:
        if row.get('source_id',sid)!=sid:
            raise ValueError('Dialogue classification crosses sources')
    unresolved_dialogue = [r.get('id') for r in dialogues if r.get('relevance') not in
                          ('story_dialogue','generic_combat_bark')]
    return dict(version=VERSION,source_id=sid,scope_ms=[a,b],
        episode_role=dict(status='reused' if valid_roles else 'unresolved',
                          rows=deepcopy(roles) if valid_roles else []),
        encounter_form=dict(status='reused' if encounter else 'unresolved',value=encounter,
                            unit_ids=[u['id'] for u in units] if encounter else []),
        dialogue_relevance=dict(status='reused' if dialogues and not unresolved_dialogue else 'unavailable' if not dialogues else 'unresolved',
                                unresolved_ids=unresolved_dialogue),
        event_links=dict(status='reused' if isinstance(packet.get('event_context'),dict) else 'unavailable'),
        timing=dict(status='reused_measured_intervals'))


def missing_questions(facts: dict[str, Any]) -> list[dict[str, Any]]:
    questions = []
    if facts['episode_role']['status']=='unresolved':
        questions.append(dict(type='choice',name='episode_role',instructions=
            'Classify this complete source scope by its actual purpose. Equipment browsing within an ongoing '
            'run is active_run, not pre-run setup. Use source observations and surrounding speech; no keep/remove '
            'recommendation establishes a source role. Choose mixed_or_uncertain if one label cannot cover the scope.',
            choices=[dict(value=k,description=k) for k in (*ROLES,'mixed_or_uncertain')]))
    if facts['encounter_form']['status']=='unresolved':
        questions.append(dict(type='choice',name='encounter_form',instructions=
            'Does the supplied source scope establish ordinary activity, repeated enemy-wave attempts, or repeated '
            'attempts at one boss, or a single boss battle? Similar fighting, multiple reinforcements and silence do not prove retries. '
            'Use mixed_or_uncertain when the source evidence does not establish one classification.',
            choices=[dict(value=k,description=k) for k in (*ENCOUNTERS,'mixed_or_uncertain')]))
    return questions


def apply_missing_answers(facts: dict[str, Any], response: dict[str, Any],
                          frame_ids: list[str]) -> dict[str, Any]:
    expected = missing_questions(facts)
    if [a['name'] for a in response['answers']] != [q['name'] for q in expected]:
        raise ValueError('Missing classification answer ownership mismatch')
    out = deepcopy(facts)
    a,b = facts['scope_ms']
    for question,answer in zip(expected,response['answers'],strict=True):
        value = answer.get('choice')
        allowed = [o['value'] for o in question['choices'] if o['value']!='mixed_or_uncertain']
        if value not in allowed or answer.get('confidence',0)<.9:
            continue
        if answer['name']=='episode_role':
            out['episode_role'] = dict(status='decider',rows=[dict(start_ms=a,end_ms=b,role=value,
                evidence_ids=frame_ids,basis='decider_source_classification')])
        else:
            out['encounter_form'] = dict(status='decider',value=value,evidence_ids=frame_ids)
    return out


def fact_view(packet: dict[str, Any], base_view: dict[str, Any], facts: dict[str, Any]) -> dict[str, Any]:
    if facts['source_id']!=packet['source_id'] or facts['scope_ms']!=packet['scope_ms']:
        raise ValueError('Source fact view crosses ownership')
    view = deepcopy(base_view)
    if facts['episode_role']['status'] in ('reused','decider'):
        # Keep the classification and its source proof once, not a second argument
        # for deriving the same role. Full rationales remain in the audit/packet.
        view['episode_roles'] = [{k:r[k] for k in ['start_ms','end_ms','role','evidence_ids']}
                                 for r in facts['episode_role']['rows']]
    if facts['encounter_form']['status'] in ('reused','decider'):
        view.setdefault('shared_story',{})['encounter_form'] = facts['encounter_form']['value']
    for key in ['protected_game_dialogue','optional_game_dialogue']:
        for row in view.get(key,[]):
            if row.get('relevance') in ('story_dialogue','generic_combat_bark'):
                row.pop('relevance_reason',None)
    components = view.setdefault('prepass_analysis',{}).setdefault('components',{})
    # Reuse/missing provenance belongs in the audit, not another duplicate list
    # of classifications for the editor to reconcile.
    components['editor_source_facts'] = dict(policy=POLICY)
    return view

