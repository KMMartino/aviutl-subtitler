import math
import shutil
import struct
import tempfile
import unittest
import wave
from pathlib import Path

from subtitler.editorial_timing import audible_utterances, inspect_timing, occupied_ranges, quiet_cores


class EditorialTimingTests(unittest.TestCase):
    @unittest.skipUnless(shutil.which('ffmpeg'), 'FFmpeg unavailable')
    def test_ffmpeg_detects_known_quiet_with_seek_stable_source_offsets(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory)/'voice.wav'
            samples = [int(12000*math.sin(i*2*math.pi*440/16000)) if i < 16000 or i >= 48000 else 0
                       for i in range(64000)]
            with wave.open(str(path), 'wb') as stream:
                stream.setparams((1, 2, 16000, 0, 'NONE', 'not compressed'))
                stream.writeframes(struct.pack('<'+'h'*len(samples), *samples))
            full = inspect_timing(path, 0, 4000)['quiet_cores']
            cropped = inspect_timing(path, 500, 3500)['quiet_cores']
            self.assertEqual(len(full), 1)
            self.assertAlmostEqual(full[0][0], 1150, delta=2)
            self.assertAlmostEqual(full[0][1], 2850, delta=2)
            self.assertEqual(full, cropped)

    def test_quiet_handles_have_absolute_time_and_sound_margins(self):
        log = 'silence_start: 1.0\nsilence_end: 3.0\nsilence_start: 4.0\nsilence_end: 4.5'
        self.assertEqual(quiet_cores(log, 10000, 15000), [(11150, 12850)])
        self.assertEqual(occupied_ranges(10000, 15000, [(11150, 12850)]),
                         [(10000, 11150), (12850, 15000)])

    def test_incomplete_final_quiet_and_overlapping_ranges(self):
        self.assertEqual(quiet_cores('silence_start: 3', 10000, 15000), [(13150, 15000)])
        self.assertEqual(occupied_ranges(0, 10000, [(1000, 4000), (3000, 5000)]),
                         [(0, 1000), (5000, 10000)])
        self.assertEqual(occupied_ranges(0, 10000, []), [(0, 10000)])

    def test_marker_refinement_does_not_mutate_semantic_utterance(self):
        speech = [{'id': 's1', 'start_ms': 0, 'end_ms': 10000, 'text': 'Meaning-sized thought'}]
        timing = {'protected_sound': [(4000, 5500), (7000, 9000)]}
        refined = audible_utterances(speech, timing)
        self.assertEqual((refined[0]['start_ms'], refined[0]['end_ms']), (4000, 9000))
        self.assertEqual(refined[0]['semantic_start_ms'], 0)
        self.assertEqual(speech[0]['start_ms'], 0)
        self.assertEqual(refined[0]['text'], speech[0]['text'])
        self.assertEqual(audible_utterances(speech, {'protected_sound': []}), [])


if __name__ == '__main__':
    unittest.main()
