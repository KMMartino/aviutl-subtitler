"""Source-bound pre-analysis that substitutes compact verified facts for redundant imagery."""
from copy import deepcopy
from typing import Any

from .editorial_evidence_handoff import THRESHOLD, questions, report

VERSION = 2
MODEL = 'pplx-decider-v1.2'
POLICY = ('These source-timed findings were checked against original images before planning. '
          'They replace redundant visual input, not speech or cut timing. Sampled absence does not '
          'prove nothing happened between frames. Findings impose no keep/remove obligation. '
          'Original evidence IDs remain valid; request missing context for unresolved consequential facts.')


def preanalysis_questions(window: dict[str, Any]) -> list[dict[str, Any]]:
    return questions(window) + [dict(type='choice',name='screen_kind',instructions=
        'Classify the visible state shared by ALL target images, from the original images. '
        'Do not infer execution from a menu preview. Choose mixed_or_uncertain for changing kinds or insufficient evidence.',
        choices=[dict(value=k,description=v) for k,v in [
            ('pause_settings','Pause, system settings or general game options menu.'),
            ('equipment_upgrade','Equipment selection or equipment upgrade menu.'),
            ('skills','Skill points, abilities or skill tree menu.'),
            ('other_menu','Another stable menu or tutorial display.'),
            ('mixed_or_uncertain','Changing screens, gameplay, or insufficient evidence.')]])]


def preanalysis_report(window: dict[str, Any], response: dict[str, Any]) -> dict[str, Any]:
    expected = preanalysis_questions(window)
    if [a['name'] for a in response['answers']] != [q['name'] for q in expected]:
        raise ValueError('Pre-analysis answer ownership mismatch')
    base_count = len(questions(window))
    output = report(window,dict(answers=response['answers'][:base_count]))
    screen = response['answers'][base_count]
    output.update(preanalysis_version=VERSION,model=MODEL,
                  screen_kind=dict(result=screen.get('choice','mixed_or_uncertain'),confidence=screen.get('confidence',0)))
    return output


def preanalysis_view(packet: dict[str, Any], base_view: dict[str, Any],
                     records: list[dict[str, Any]]) -> dict[str, Any]:
    # Reuse the existing complete source/image ownership validator.
    from .editorial_evidence_handoff import planner_view
    planner_view(packet,records,images=True,criteria=False)
    view = deepcopy(base_view)
    supplied = {f['id'] for f in view['frames']}
    protected_times = {c['source_ms'] for c in packet.get('gameplay_audio_cues',{}).get('candidates',[])}
    first_last = {view['frames'][0]['id'],view['frames'][-1]['id']} if view['frames'] else set()
    preserve = first_last | {f['id'] for f in view['frames'] if f['source_ms'] in protected_times}
    cards = []
    replaced = set()
    for record in records:
        original = set(record['source_frame_ids'])
        selected = set(record['selected_frame_ids'])
        current = supplied & original
        kind=record.get('screen_kind',{})
        change=record['criteria']['state_change']
        if (kind.get('confidence',0)<THRESHOLD or kind.get('result') not in
                ['pause_settings','equipment_upgrade','skills','other_menu'] or record['protected'] or selected == original
                or record['representation']['result']!='single' or record['representation']['confidence']<THRESHOLD
                or record.get('representative_supported_probability',0)<THRESHOLD
                or change['result']!='not_observed' or change['status']!='supported_classification'
                or not current):
            continue
        # A supported static state can be represented by its compact finding.
        # Keep global anchors and audio cue frames, rather than another menu image.
        retained = preserve & original
        if len(retained) >= len(current):
            continue
        cards.append(dict(scope_ms=record['scope_ms'],screen_kind=kind['result'],
                          source_frame_ids=record['source_frame_ids'],state_change='not_observed_in_samples'))
        supplied.difference_update(original)
        supplied.update(retained)
        replaced.update(original)
    if not cards:
        return view
    view['frames'] = [f for f in packet['frames'] if f['id'] in supplied]
    view['connected_episode_observations'] = [r for r in view.get('connected_episode_observations',[])
                                             if r['frame_id'] not in replaced]
    view['visual_preanalysis'] = dict(version=VERSION,model=MODEL,policy=POLICY,findings=cards)
    return view
