import copy
import unittest

from subtitler.editorial_join_pass import subdivide_join_units
from subtitler.editorial_join_review import apply_review, review_packet
from subtitler.editorial_selection import timeline, validate_plan
from subtitler.editorial_timing import quiet_cores
from tests.test_editorial_selection import section


class JoinPassTests(unittest.TestCase):
    def test_new_handles_preserve_edit_coverage_shots_and_dependency_references(self):
        evidence = {'units': [{'unit_id': f'u{i}', 'start_ms': i*20000, 'end_ms': (i+1)*20000,
                              'evidence_ids': ['v']} for i in range(3)],
                    'visual': [{'id': 'v'}], 'speech': [], 'protected_speech': []}
        sections = [section(f'u{i}', f'u{i}', 'condense' if i == 1 else 'keep') for i in range(3)]
        for s in sections:
            s['evidence_ids'] = ['v']
        sections[1]['narration'] = [{'text': 'Summary.', 'evidence_ids': ['v']}]
        sections[1]['shots'] = [{'unit_id': 'u1', 'offset_ms': 1000, 'duration_ms': 4000}]
        sections[2]['dependencies'] = [{'unit_id': 'u0', 'preservation': 'original', 'evidence_ids': ['v'], 'reason': 'Setup'}]
        plan = validate_plan({'sections': sections}, evidence)
        before = timeline(plan, evidence)
        original = copy.deepcopy(plan)
        updated, refined = subdivide_join_units(plan, evidence, before, [1000, 10000, 18000, 22000, 43000, 58000])
        checked = validate_plan(updated, refined)
        self.assertEqual(timeline(checked, refined), before)
        self.assertEqual(plan, original)
        self.assertNotIn(22000, [u['start_ms'] for u in refined['units']])
        self.assertNotIn(1000, [u['start_ms'] for u in refined['units']])
        self.assertNotIn(58000, [u['start_ms'] for u in refined['units']])
        self.assertEqual(len(checked['sections'][2]['dependencies']), 3)

    def test_short_return_can_drop_hesitation_without_deleting_meaningful_remainder(self):
        evidence = {'fine_join_handles': True, 'units': [
            {'unit_id': 'a', 'start_ms': 10000, 'end_ms': 14000},
            {'unit_id': 'b', 'start_ms': 14000, 'end_ms': 16500}],
            'speech': [{'start_ms': 11000, 'end_ms': 12000, 'text': 'Um'},
                       {'start_ms': 14500, 'end_ms': 16000, 'text': 'Begin.'}]}
        plan = {'sections': [{'decision': 'condense', 'narration': [{'text': 'Ready.'}]},
                             {'decision': 'keep', 'reason': 'Return', 'narration': []}]}
        clips = [{'section': 1, 'decision': 'condense', 'start_ms': 0, 'end_ms': 5000},
                 {'section': 2, 'decision': 'keep', 'start_ms': 10000, 'end_ms': 16500}]
        target = review_packet(plan, clips, evidence)['targets'][0]
        self.assertEqual(target['allowed_first_units'], ['a', 'b'])
        self.assertEqual(target['max_total_trim_ms'], 5500)
        self.assertEqual(target['retained_speech'][1]['text'], 'Begin.')
        updated = apply_review(plan, clips, evidence, {'edits': [
            {'clip_index': 1, 'first_unit': 'b', 'last_unit': 'b', 'reason': 'Remove hesitation'}]})
        self.assertEqual(updated['sections'][1]['retained_ranges'], [{'first_unit': 'b', 'last_unit': 'b'}])

    def test_shorter_quiet_handle_still_keeps_150ms_margins(self):
        log = 'silence_start: 1.0\nsilence_end: 1.6'
        self.assertEqual(quiet_cores(log, 0, 3000), [])
        self.assertEqual(quiet_cores(log, 0, 3000, minimum_core_ms=200), [(1150, 1450)])


if __name__ == '__main__':
    unittest.main()
