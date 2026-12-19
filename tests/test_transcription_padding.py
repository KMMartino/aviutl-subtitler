"""Main-path regression coverage for forced-alignment blank padding."""
from types import SimpleNamespace
from unittest import TestCase

from subtitler.backends.existing_pipeline import aligned_chunks_to_segments
from subtitler.ctc_padding import apply_ctc_timing, match_metadata
from subtitler.models import AlignedChunk, AlignedToken, AudioChunk
from subtitler.transcript_normalizer import backend_result_to_aligned_chunks
from subtitler.transcription_backend import BackendTranscriptResult, RawVadSpeechInterval


class TranscriptionPaddingTests(TestCase):
    def project(self, tokens, intervals, *, fallback=False):
        chunk = AlignedChunk(AudioChunk(0, 0, 35, []), "".join(t.text for t in tokens), tokens, fallback=fallback)
        segments = aligned_chunks_to_segments([chunk], "ja")
        apply_ctc_timing([chunk], segments, intervals)
        result = BackendTranscriptResult(
            backend_name="existing-pipeline", segments=segments,
            raw_vad_speech_intervals=[RawVadSpeechInterval(a, b) for a, b in intervals],
        )
        normalized, = backend_result_to_aligned_chunks(result)
        self.assertEqual(normalized.text, chunk.text)
        self.assertEqual([t.text for t in normalized.tokens], [t.text for t in tokens])
        return normalized.tokens

    def test_sentence_pause_does_not_belong_to_either_character(self):
        def part(label, start, end):
            return SimpleNamespace(label=label, start=start, end=end)
        first = [part("i", 12, 12), part("_", 13, 850)]
        last = [part("_", 850, 1699), part("e", 1700, 1700), part("_", 1701, 1750)]
        support = match_metadata(["<star>", "い", "。", "え", "<star>"], ["<star>", "i", "", "e", "<star>"],
                                 [[], first, first, last, []], "_", 20, 0)
        raw = [AlignedToken(text, a, b, "char", info) for (text, a, b), info in zip(
            [("い", .2, 17), ("。", 17, 17), ("え", 17, 35)], support, strict=True)]
        actual = self.project(raw, [(0, .4), (33.5, 34.5)])
        self.assertEqual([(t.start, t.end) for t in actual], [(.2, .4), (.4, .4), (33.5, 34.5)])
        self.assertEqual(actual[0].metadata["ctc_padded_seconds"], [.2, 17])
        self.assertEqual(raw[0].end, 17)

    def test_only_supported_exterior_padding_is_shortened(self):
        for support, intervals, fallback in [
            ({}, [(0, .2)], False),
            ({"ctc_match": (.1, .2)}, [], False),
            ({"ctc_match": (.1, .2)}, [(0, .2)], True),
            ({"ctc_match": (.1, .2)}, [(0, 5)], False),
            ({"ctc_match": (.1, 5)}, [(0, .2), (4.9, 5)], False),
        ]:
            with self.subTest(support=support, intervals=intervals, fallback=fallback):
                token, = self.project([AlignedToken("あ", 0, 5, "char", support)], intervals, fallback=fallback)
                self.assertEqual((token.start, token.end), (0, 5))

    def test_single_matched_frame_keeps_its_duration(self):
        token, = self.project([AlignedToken("う", 1, 1, "char", {"ctc_match": (1, 1.02)})], [(1, 1.1)])
        self.assertEqual((token.start, token.end), (1, 1.02))
