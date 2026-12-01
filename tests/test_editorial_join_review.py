import unittest

from subtitler.editorial_join_review import apply_review, review_packet
from subtitler.errors import SubtitlerError


class JoinReviewTests(unittest.TestCase):
    def setUp(self):
        self.evidence = {'units': [{'unit_id': f'u{i}', 'start_ms': i*5000, 'end_ms': (i+1)*5000}
                                   for i in range(8)]}
        self.plan = {'sections': [{'decision': 'keep', 'reason': 'Opening', 'narration': []},
                                 {'decision': 'condense', 'reason': 'Summary', 'narration': [{'text': 'Brief'}]},
                                 {'decision': 'keep', 'reason': 'Return', 'narration': []}]}
        self.clips = [{'decision': 'keep', 'section': 1, 'start_ms': 0, 'end_ms': 15000},
                      {'decision': 'condense', 'section': 2, 'start_ms': 15000, 'end_ms': 20000},
                      {'decision': 'keep', 'section': 3, 'start_ms': 25000, 'end_ms': 40000}]

    def test_only_narration_neighbors_are_targets_and_trims_preserve_opposite_edge(self):
        targets = review_packet(self.plan, self.clips, self.evidence)['targets']
        self.assertEqual([t['clip_index'] for t in targets], [0, 2])
        edits = {'edits': [{'clip_index': 0, 'first_unit': 'u0', 'last_unit': 'u1', 'reason': 'Remove wait'},
                           {'clip_index': 2, 'first_unit': 'u6', 'last_unit': 'u7', 'reason': 'Resume at action'}]}
        result = apply_review(self.plan, self.clips, self.evidence, edits)
        self.assertEqual(result['sections'][0]['retained_ranges'], [{'first_unit': 'u0', 'last_unit': 'u1'}])
        self.assertEqual(result['sections'][2]['retained_ranges'], [{'first_unit': 'u6', 'last_unit': 'u7'}])
        self.assertEqual(self.clips[0]['end_ms'], 15000)

    def test_rejects_non_target_wrong_edge_and_excessive_trim(self):
        for index, first, last in [(1, 'u3', 'u3'), (0, 'u1', 'u2'), (0, 'u0', 'u0'), (2, 'u5', 'u6')]:
            with self.assertRaises(SubtitlerError):
                apply_review(self.plan, self.clips, self.evidence,
                             {'edits': [{'clip_index': index, 'first_unit': first, 'last_unit': last, 'reason': 'Test'}]})

    def test_empty_review_preserves_existing_selection(self):
        result = apply_review(self.plan, self.clips, self.evidence, {'edits': []})
        self.assertEqual(result['sections'][0]['retained_ranges'], [{'first_unit': 'u0', 'last_unit': 'u2'}])
        self.assertEqual(result['sections'][2]['retained_ranges'], [{'first_unit': 'u5', 'last_unit': 'u7'}])


if __name__ == '__main__':
    unittest.main()
