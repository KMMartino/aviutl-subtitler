import copy
import unittest
from pathlib import Path
from unittest.mock import patch

from subtitler.editorial_selection_exo import speech_review_markers
from subtitler.editorial_speech import restore_speech_timing
from subtitler.editorial_timing import audible_utterances
from subtitler.errors import SubtitlerError
from subtitler.evidence import TranscriptEvidence, load_aligned_transcript_evidence
from subtitler.transcript_document import TranscriptDocument
from subtitler.transcription_backend import (
    BackendTranscriptResult, RawVadSpeechInterval, TranscriptSegment, TranscriptToken,
)


def document(tokens, activity):
    return TranscriptDocument('revision', 'voice.wav', {}, 0, 0, 30, {}, BackendTranscriptResult(
        backend_name='test', segments=[TranscriptSegment(0, ''.join(t.text for t in tokens), 0, 30,
                                                       tokens=tokens, timing_kind='char')],
        raw_vad_speech_intervals=[RawVadSpeechInterval(a, b) for a, b in activity]))


class EditorialSpeechTests(unittest.TestCase):
    def test_editorial_loader_uses_alignment_before_sound_overlap(self):
        doc = document([TranscriptToken('前。', 1, 4), TranscriptToken('次。', 4, 10)],
                       [(1.5, 2.2), (8, 8.5)])
        display = [TranscriptEvidence(1000, 2200, '前。'), TranscriptEvidence(2200, 2400, '次。')]
        with patch('subtitler.evidence.load_transcript_evidence', return_value=display), patch(
                'subtitler.transcript_document.load_transcript_document', return_value=doc):
            result = load_aligned_transcript_evidence(Path('display.json'), Path('aligned.json'))
        self.assertEqual(result, [TranscriptEvidence(1500, 2200, '前。'), TranscriptEvidence(8000, 8500, '次。')])

    def test_wrong_display_interval_recovers_later_words_not_previous_sound(self):
        rows = [{'id': 'a', 'text': '前。', 'start_ms': 1000, 'end_ms': 2200},
                {'id': 'b', 'text': '次。', 'start_ms': 2200, 'end_ms': 2400},
                {'id': 'c', 'text': '後。', 'start_ms': 8500, 'end_ms': 14500}]
        original = copy.deepcopy(rows)
        doc = document([TranscriptToken('前', 1, 4), TranscriptToken('。', 4, 4),
                        TranscriptToken('次', 4, 10), TranscriptToken('。', 10, 10),
                        TranscriptToken('後', 10, 15), TranscriptToken('。', 15, 15)],
                       [(1.5, 2.2), (8, 8.5), (14, 15)])
        result = restore_speech_timing(rows, doc)
        self.assertEqual([(r['start_ms'], r['end_ms']) for r in result],
                         [(1500, 2200), (8000, 8500), (14000, 15000)])
        self.assertEqual(rows, original)
        # Unrelated sound near the obsolete display interval must not move it back.
        self.assertEqual(audible_utterances(result, {'protected_sound': [(2000, 2500)]}), result)

    def test_repeated_text_is_matched_by_full_order_not_nearest_bad_timestamp(self):
        doc = document([TranscriptToken('はい', 1, 2), TranscriptToken('はい', 10, 11)], [])
        rows = [{'text': 'はい', 'start_ms': 9000, 'end_ms': 9500},
                {'text': 'はい', 'start_ms': 9500, 'end_ms': 9700}]
        self.assertEqual([r['start_ms'] for r in restore_speech_timing(rows, doc)], [1000, 10000])

    def test_internal_pause_is_not_rendered_as_speech_and_narration_has_no_markers(self):
        doc = document([TranscriptToken('一、', 1, 2), TranscriptToken('二。', 6, 8)],
                       [(1.2, 1.8), (6.2, 7.8)])
        rows = restore_speech_timing([{'id': 's1', 'text': '一、 二。', 'start_ms': 0, 'end_ms': 9000}], doc)
        piece = {'start_ms': 0, 'end_ms': 10000, 'decision': 'keep'}
        markers = speech_review_markers(piece, rows, 0, 10, False)
        self.assertEqual([(m.start_time, m.end_time) for m in markers], [(1.2, 1.8), (6.2, 7.8)])
        self.assertEqual(speech_review_markers({**piece, 'decision': 'condense'}, rows, 0, 10, False), [])

    def test_changed_or_missing_text_is_rejected_instead_of_guessed(self):
        doc = document([TranscriptToken('original', 1, 2)], [])
        with self.assertRaisesRegex(SubtitlerError, 'exactly match'):
            restore_speech_timing([{'text': 'different', 'start_ms': 0, 'end_ms': 3}], doc)

    def test_fallback_alignment_is_not_promoted_to_speech_timing(self):
        doc = document([TranscriptToken('word', 1, 2)], [])
        doc.backend.segments[0].fallback_timing = True
        with self.assertRaisesRegex(SubtitlerError, 'complete token alignment'):
            restore_speech_timing([{'text': 'word'}], doc)

    def test_missing_vad_keeps_lexical_alignment_without_inventing_activity(self):
        doc = document([TranscriptToken('word', 1, 2)], [(10, 11)])
        row = restore_speech_timing([{'text': 'word'}], doc)[0]
        self.assertEqual((row['start_ms'], row['end_ms'], row['timing_basis']), (1000, 2000, 'aligned_text'))


if __name__ == '__main__':
    unittest.main()
