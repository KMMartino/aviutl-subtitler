import copy
import re
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from subtitler.editorial_selection import packet, plan_with_repair, protected_speech, timeline, validate_plan
from subtitler.editorial_selection_exo import speech_review_markers, write_selection_exos
from subtitler.errors import SubtitlerError


def evidence():
    return {'units': [{'unit_id': 'u000', 'start_ms': 0, 'end_ms': 20000, 'evidence_ids': ['v0000', 's0000']},
                      {'unit_id': 'u001', 'start_ms': 20000, 'end_ms': 40000, 'evidence_ids': ['v0000']}],
            'visual': [{'id': 'v0000'}], 'speech': [{'id': 's0000'}], 'protected_speech': []}


def section(first='u000', last='u001', decision='keep'):
    return {'first_unit': first, 'last_unit': last, 'decision': decision, 'reason': 'Reason',
            'uncertainty': '', 'needs_source_review': False, 'evidence_limitations': '',
            'evidence_ids': ['v0000'], 'dependencies': [], 'narration': [], 'shots': []}


class EditorialSelectionTests(unittest.TestCase):
    def test_utterance_review_maps_retained_speech_without_gap_or_narration_noise(self):
        speech = [{'id': 's1', 'start_ms': 1000, 'end_ms': 4000, 'text': 'Original speech'},
                  {'id': 's2', 'start_ms': 6000, 'end_ms': 9000, 'text': 'Next speech'}]
        piece = {'start_ms': 2000, 'end_ms': 10000, 'decision': 'keep'}
        markers = speech_review_markers(piece, speech, 20, 28, False)
        self.assertEqual([(m.start_time, m.end_time) for m in markers], [(20, 22), (24, 27)])
        self.assertIn('PARTIAL', markers[0].text)
        self.assertTrue(all('GAP?' not in m.text and '未検証' not in m.text for m in markers))
        piece['decision'] = 'condense'
        self.assertEqual(speech_review_markers(piece, speech, 20, 28, False), [])
        self.assertEqual(speech_review_markers(piece, speech, 20, 28, True), [])

    def test_narration_bridge_words_count_toward_playback_budget(self):
        row = section(decision='condense')
        row['narration'] = [{'text': '方針。', 'evidence_ids': ['s0000']}]
        row['shots'] = [{'unit_id': 'u000', 'offset_ms': 0, 'duration_ms': 10000}]
        row['narration_handoff'] = 'あ'*60
        plan = validate_plan({'sections': [row]}, evidence())
        self.assertEqual(plan['sections'][0]['decision'], 'keep')
        self.assertEqual(plan['sections'][0]['narration_handoff'], '')

    def test_keep_can_trim_original_audio_and_dependencies_still_protect_omitted_units(self):
        row = section()
        row['retained_ranges'] = [{'first_unit': 'u001', 'last_unit': 'u001'}]
        plan = validate_plan({'sections': [row]}, evidence())
        self.assertEqual([(c['start_ms'], c['end_ms'], c['decision']) for c in timeline(plan, evidence())],
                         [(20000, 40000, 'keep')])
        row['dependencies'] = [{'unit_id': 'u000', 'preservation': 'original', 'evidence_ids': [], 'reason': 'Setup'}]
        plan = validate_plan({'sections': [row]}, evidence())
        self.assertEqual([(c['start_ms'], c['end_ms']) for c in timeline(plan, evidence())], [(0, 40000)])
        self.assertIn('safety_override', plan['sections'][0])

    def test_trim_rejects_duplicate_or_outside_ranges_and_respects_uncertainty(self):
        row = section(last='u000')
        row['retained_ranges'] = [{'first_unit': 'u001', 'last_unit': 'u001'}]
        with self.assertRaises(SubtitlerError):
            validate_plan({'sections': [row, section(first='u001')]}, evidence())
        row = section()
        row['retained_ranges'] = [{'first_unit': 'u000', 'last_unit': 'u000'}]*2
        with self.assertRaises(SubtitlerError):
            validate_plan({'sections': [row]}, evidence())
        row['retained_ranges'] = row['retained_ranges'][:1]
        row.update(needs_source_review=True, uncertainty='Outcome unclear')
        plan = validate_plan({'sections': [row]}, evidence())
        self.assertEqual(timeline(plan, evidence())[0]['end_ms'], 40000)

    def test_bounded_repair_resolves_dependency_without_repeating_valid_judgments(self):
        first = section(last='u000')
        first['dependencies'] = [{'unit_id': 'u001', 'preservation': 'original', 'evidence_ids': [], 'reason': 'Outcome'}]
        conflicting = {'sections': [first, section(first='u001', decision='remove')]}
        repaired = {'sections': [section()]}
        generate = Mock(side_effect=[conflicting, repaired])
        value = plan_with_repair('Instructions', evidence(), generate)
        self.assertEqual(generate.call_count, 2)
        self.assertEqual(value['planning_audit']['replans'], 1)
        generate = Mock(return_value={'sections': [section(decision='remove')]})
        plan_with_repair('Instructions', evidence(), generate)
        self.assertEqual(generate.call_count, 1)

    def test_repair_is_bounded_even_when_second_proposal_still_conflicts(self):
        first = section(last='u000')
        first['dependencies'] = [{'unit_id': 'u001', 'preservation': 'original', 'evidence_ids': [], 'reason': 'Outcome'}]
        generate = Mock(side_effect=lambda _: {'sections': [first, section(first='u001', decision='remove')]})
        result = validate_plan(plan_with_repair('Instructions', evidence(), generate), evidence())
        self.assertEqual(generate.call_count, 2)
        self.assertEqual(result['sections'][1]['decision'], 'keep')

    def test_semantic_and_speech_handles_split_long_visual_state(self):
        source = {'duration_ms': 60000, 'result': {'utterance_groups': []}, 'stages': {
            'visual_learning': {'output': {'segments': [{'start_ms': 0, 'end_ms': 60000}]}},
            'semantic_spans': {'output': {'activity_episodes': [], 'semantic_spans': [
                {'start_ms': 30000, 'end_ms': 60000}]}}}}
        result = packet(source, {'name': 'test', 'start_ms': 0, 'end_ms': 60000}, [(5000, 10000), (28000, 32000)])
        edges = [u['start_ms'] for u in result['units']]
        self.assertIn(5000, edges)
        self.assertIn(10000, edges)
        self.assertIn(28000, edges)
        self.assertNotIn(30000, edges)

    def test_adjacent_thoughts_do_not_form_a_padding_cascade(self):
        source = {'duration_ms': 30000, 'result': {'utterance_groups': [
            {'start_ms': 0, 'end_ms': 10000}, {'start_ms': 10000, 'end_ms': 20000},
            {'start_ms': 20000, 'end_ms': 30000}]},
            'stages': {'transcription': {'output': {'transcript_path': 'unused.json'}}}}
        with patch('subtitler.editorial_selection.load_transcript_document', return_value=Mock(aligned_tokens=lambda: [])):
            self.assertEqual(protected_speech(source), [(0, 10000), (10000, 20000), (20000, 30000)])

    def test_rejects_gap_overlap_and_unknown_evidence(self):
        for rows in ([section('u001')], [section(), section()], [section(last='u000')]):
            with self.assertRaises(SubtitlerError):
                validate_plan({'sections': rows}, evidence())
        row = section()
        row['evidence_ids'] = ['invented']
        with self.assertRaises(SubtitlerError):
            validate_plan({'sections': [row]}, evidence())

    def test_uncertainty_restores_only_affected_section(self):
        row = section(last='u000', decision='remove')
        row['uncertainty'] = 'Unclear outcome'
        row['needs_source_review'] = True
        result = validate_plan({'sections': [row, section(first='u001', decision='remove')]}, evidence())
        self.assertEqual([s['decision'] for s in result['sections']], ['keep', 'remove'])
        self.assertEqual([(c['start_ms'], c['end_ms']) for c in timeline(result, evidence())], [(0, 20000)])

    def test_dependency_restores_required_original_and_records_why(self):
        row = section(last='u000')
        row['dependencies'] = [{'unit_id': 'u001', 'preservation': 'original', 'evidence_ids': [], 'reason': 'Outcome'}]
        result = validate_plan({'sections': [row, section(first='u001', decision='remove')]}, evidence())
        restored = result['sections'][1]
        self.assertEqual(restored['decision'], 'keep')
        self.assertEqual(restored['rejected_proposal']['decision'], 'remove')
        self.assertIn('u001', restored['safety_override'])

    def test_information_dependency_accepts_narration_but_original_experience_does_not(self):
        condensed = section(last='u000', decision='condense')
        condensed['narration'] = [{'text': '戦士を選びました。', 'evidence_ids': ['s0000']}]
        condensed['shots'] = [{'unit_id': 'u000', 'offset_ms': 0, 'duration_ms': 10000}]
        follow = section(first='u001')
        follow['dependencies'] = [{'unit_id': 'u000', 'preservation': 'information', 'evidence_ids': ['s0000'], 'reason': 'Setup'}]
        plan = validate_plan({'sections': [condensed, follow]}, evidence())
        self.assertEqual(plan['sections'][0]['decision'], 'condense')
        follow['dependencies'][0]['preservation'] = 'original'
        plan = validate_plan({'sections': [condensed, follow]}, evidence())
        self.assertEqual(plan['sections'][0]['decision'], 'keep')

    def test_condense_requires_grounded_readable_shorter_replacement(self):
        row = section(decision='condense')
        with self.assertRaises(SubtitlerError):
            validate_plan({'sections': [row]}, evidence())
        row['narration'] = [{'text': '戦士を選びました。', 'evidence_ids': ['s0000']}]
        row['shots'] = [{'unit_id': 'u000', 'offset_ms': 1000, 'duration_ms': 10000}]
        result = validate_plan({'sections': [row]}, evidence())
        self.assertEqual(timeline(result, evidence())[0]['start_ms'], 1000)
        for mutation in ('shot', 'claim', 'too_long', 'too_fast'):
            bad = copy.deepcopy(row)
            if mutation == 'shot':
                bad['shots'][0]['offset_ms'] = 15000
            elif mutation == 'claim':
                bad['narration'][0]['evidence_ids'] = ['invented']
            elif mutation == 'too_fast':
                bad['narration'][0]['text'] = 'あ'*100
            else:
                bad['shots'] = [{'unit_id': u, 'offset_ms': 0, 'duration_ms': 20000} for u in ('u000', 'u001')]
            if mutation in ('too_long', 'too_fast'):
                safe = validate_plan({'sections': [bad]}, evidence())['sections'][0]
                self.assertEqual(safe['decision'], 'keep')
                self.assertEqual(safe['rejected_proposal']['narration'], bad['narration'])
            else:
                with self.assertRaises(SubtitlerError):
                    validate_plan({'sections': [bad]}, evidence())

    def test_resolved_name_uncertainty_does_not_block_supported_condensation(self):
        row = section(decision='condense')
        row['evidence_limitations'] = 'Uncertain name is omitted from script'
        row['narration'] = [{'text': '戦士を選びました。', 'evidence_ids': ['s0000']}]
        row['shots'] = [{'unit_id': 'u000', 'offset_ms': 0, 'duration_ms': 10000}]
        self.assertEqual(validate_plan({'sections': [row]}, evidence())['sections'][0]['decision'], 'condense')

    def test_visual_boundary_does_not_split_speech(self):
        source = {'duration_ms': 20000, 'result': {'utterance_groups': []}, 'stages': {
            'visual_learning': {'output': {'segments': [{'start_ms': 0, 'end_ms': 10000},
                                                       {'start_ms': 10000, 'end_ms': 20000}]}},
            'semantic_spans': {'output': {'activity_episodes': [], 'semantic_spans': []}}}}
        result = packet(source, {'name': 'test', 'start_ms': 0, 'end_ms': 20000}, [(9500, 12000)])
        self.assertEqual(result['units'][0]['end_ms'], 9500)
        result = packet(source, {'name': 'test', 'start_ms': 10000, 'end_ms': 18000}, [(9500, 12000)])
        self.assertEqual(result['start_ms'], 9500)

    def test_export_preserves_paired_timing_and_mutes_only_replacement_commentary(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            game, face = root/'game.mkv', root/'face.mkv'
            game.touch()
            face.touch()
            source = {'source_id': 's', 'visual_path': str(game), 'audio_path': str(face),
                      'width': 2560, 'height': 1440, 'audio_width': 800, 'audio_height': 720,
                      'frame_rate': 60, 'media_mode': 'paired'}
            row = section(decision='condense')
            row['narration'] = [{'text': '戦士を選びました。', 'evidence_ids': ['s0000']}]
            row['shots'] = [{'unit_id': 'u000', 'offset_ms': 1000, 'duration_ms': 10000}]
            plan = validate_plan({'sections': [row]}, evidence())
            review_evidence = evidence()
            review_evidence['speech'][0].update(start_ms=0, end_ms=20000, text='Original thought',
                speech_spans=[{'start_ms': 1000, 'end_ms': 3000}, {'start_ms': 7000, 'end_ms': 10000}])
            outputs = write_selection_exos(root/'test', source, review_evidence, plan, timeline(plan, evidence()))
            edited = Path(outputs['edited_exo']).read_text(encoding='shift_jis')
            original = Path(outputs['source_exo']).read_text(encoding='shift_jis')
            self.assertIn('音量=0.0', edited)
            self.assertNotIn('音量=0.0', original)
            self.assertEqual(re.findall(r'(?m)^layer=([1-4])$', edited), ['1', '2', '3', '4'])
            self.assertEqual(re.findall(r'(?m)^end=(\d+)$', edited)[:4], ['600']*4)
            self.assertIn('length=600\n', edited)
            self.assertIn('【ナレーション要点・要収録】', bytes.fromhex(re.search(r'(?m)^text=(.+)$', edited)[1]).decode('utf-16le'))
            self.assertGreaterEqual(edited.count('_name=アニメーション効果'), 2)
            self.assertNotIn('layer=7\n', edited)
            self.assertNotIn('layer=8\n', edited)
            texts = [bytes.fromhex(t).decode('utf-16le') for t in re.findall(r'(?m)^text=(.+)$', edited)]
            self.assertTrue(all('GAP?' not in t and '未検証' not in t for t in texts))
            self.assertTrue(all('MUTED' not in t and 'Original thought' not in t for t in texts))


if __name__ == '__main__':
    unittest.main()
