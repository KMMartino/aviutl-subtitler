import hashlib
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

import numpy as np

import subtitler.auto_edit.inspect_requested_audio  # noqa: F401
from subtitler.auto_edit.voice_tail_placement import apply
from subtitler.editorial_segment_router import route_policy
from subtitler.editorial_voice_cut_margin import assert_voice_cut_margin, voice_cut_envelopes
from subtitler.transcript_voice_recovery import recover_transcribed_activity, transcribed_voice_activities
from subtitler.vocal_observation import VocalAudio, project_vocal_observations


RATE = 1000


def microphone(*bursts):
    pcm = np.full(3000, .001)
    for start, end in bursts:
        pcm[start:end] = .06
    return pcm


def observation(kind, start=700, end=2000):
    return dict(kind=kind, audio_role="mic", source_interval_ms=[start, end])


class IncidentalVoiceRecoveryTests(unittest.TestCase):
    def test_stretched_token_needs_independent_local_evidence_for_isolated_rise(self):
        pcm = microphone((300, 600), (1500, 1710))
        owned = [dict(start_ms=250, end_ms=650)]
        tokens = [dict(start_ms=700, end_ms=2100, text="な")]
        for observations in [(), (observation("laugh", 1700, 2000),), (observation("laugh", 0, 2500),)]:
            with self.subTest(observations=observations):
                voices, audit = recover_transcribed_activity(
                    owned, tokens, pcm=pcm, sample_rate=RATE, vocal_observations=observations,
                )
                self.assertEqual(voices, owned)
                self.assertEqual(audit["unresolved_tokens"][0]["reason"],
                                 "stretched_alignment_without_local_vocal_evidence")
        voices, audit = recover_transcribed_activity(
            owned, tokens, pcm=pcm, sample_rate=RATE, vocal_observations=(observation("laugh"),),
        )
        self.assertEqual(voices[0], owned[0])
        self.assertEqual(voices[1], audit["recovered_intervals"][0])
        self.assertAlmostEqual(voices[1]["start_ms"], 1500 - 1000 / 60)

    def test_stretched_alignment_can_extend_a_vad_supported_acoustic_episode(self):
        pcm = microphone((300, 600), (1070, 1180))
        owned = [dict(start_ms=350, end_ms=600)]
        tokens = [dict(start_ms=200, end_ms=1600, text="な")]
        voices, audit = recover_transcribed_activity(owned, tokens, pcm=pcm, sample_rate=RATE)
        self.assertEqual(len(voices), 1)
        self.assertAlmostEqual(voices[0]["start_ms"], 300 - 1000 / 60)
        self.assertEqual(len(audit["recovered_intervals"]), 1)

    def test_subtle_incidental_classes_veto_recovery_but_preserve_native_activity(self):
        pcm = microphone((300, 600), (1500, 1710))
        owned = [dict(start_ms=250, end_ms=650)]
        with tempfile.TemporaryDirectory() as folder:
            clip = Path(folder) / "owned.wav"
            clip.write_bytes(b"owned audio fixture")
            digest = hashlib.sha256(clip.read_bytes()).hexdigest()
            audio = VocalAudio("source", "a" * 64, digest, 700, 2000)
            for kind in ("sniff", "breath", "cough", "throat_clear"):
                with self.subTest(kind=kind):
                    classification = dict(nonword_events=[kind], salience="subtle", delivery="ordinary")
                    rows = project_vocal_observations(audio, clip, dict(
                        source_id="source", source_digest="a" * 64, audio_sha256=digest,
                        audio_role="mic", source_interval_ms=[700, 2000], classification=classification,
                    ))
                    self.assertEqual(len(rows), 1)
                    self.assertEqual(rows[0]["salience"], "subtle")
                    self.assertIsNone(rows[0]["event_extent_ms"])
                    self.assertFalse(rows[0]["automatic_selection_permission"])
                    tokens = [dict(start_ms=700, end_ms=2100, text="な")]
                    voices, audit = recover_transcribed_activity(
                        owned, tokens, pcm=pcm, sample_rate=RATE, vocal_observations=tuple(rows),
                    )
                    self.assertEqual(voices, owned)
                    self.assertEqual(audit["unresolved_tokens"][0]["reason"], "classified_incidental_sound")
                    self.assertEqual(audit["incidental_vetoes"], [dict(start_ms=1500, end_ms=1710, kinds=[kind])])

    def test_localized_alignment_still_recovers_speech_missing_from_vad(self):
        pcm = microphone((1500, 1710))
        tokens = [dict(start_ms=1490, end_ms=1730, text="声")]
        voices, audit = recover_transcribed_activity([], tokens, pcm=pcm, sample_rate=RATE)
        self.assertEqual(voices, audit["recovered_intervals"])
        self.assertEqual(len(voices), 1)


class FinalSyllableTests(unittest.TestCase):
    def test_projection_finds_split_even_when_final_alignment_escapes_vad_context(self):
        result = dict(
            raw_vad_speech_intervals=[dict(start=.3, end=1.2)],
            segments=[dict(tokens=[dict(start=.6, end=.7, text="す"), dict(start=.7, end=2.4, text="る")])],
        )
        pcm = microphone((300, 890), (1100, 1160))
        voices, audit = transcribed_voice_activities(result, pcm=pcm, sample_rate=RATE, duration_ms=3000)
        self.assertEqual(len(voices), 1)
        self.assertEqual(voices[0]["tail_evidence"]["syllable_end_ms"], 890)
        self.assertEqual(voices[0]["tail_evidence"]["trailing_activity_onset_ms"], 1100)
        self.assertAlmostEqual(voices[0]["end_ms"], 1160 + 2000 / 60)
        self.assertFalse(audit["recovered_intervals"])

    def test_stretched_final_syllable_offers_cut_only_after_incidental_classification(self):
        for bursts, category, expected_cut in [
            (((300, 890), (1100, 1180)), "incidental_breath_or_sniff", 1034),
            (((300, 890), (1100, 1180)), "expressive_or_reaction", None),
            (((300, 1180),), "incidental_breath_or_sniff", None),
            (((300, 690), (1100, 1180)), "incidental_breath_or_sniff", None),
        ]:
            with self.subTest(bursts=bursts, category=category), tempfile.TemporaryDirectory() as folder:
                root = Path(folder)
                (root / "audio").mkdir()
                (root / "audio/result.json").touch()
                tokens = [dict(start=.7, end=2.78, text="る", source="ctc")]
                run = SimpleNamespace(ROOT=root, load=Mock(return_value=dict(segments=[dict(tokens=tokens)])),
                                      save=Mock())
                voice = dict(id="voice", start_ms=300, end_ms=1200)
                guard = voice_cut_envelopes([voice], rate=60, duration_ms=3000)[0]
                departure = guard["end_ms"]
                packet = dict(
                    source_id="source", protected_audio=[voice], voice_cut_envelopes=[guard],
                    semantic_speech=[dict(voice_ids=["voice"], end_ms=2780)], boundaries=[],
                )
                plan = dict(sections=[
                    dict(treatment="keep", start_ms=0, end_ms=departure, start_id="start", end_id="edge"),
                    dict(treatment="remove", start_ms=departure, end_ms=3000, start_id="edge", end_id="end"),
                ])
                pcm = microphone(*bursts)

                def validate(candidate, material):
                    assert_voice_cut_margin(candidate, material)
                    return candidate

                with (patch("subtitler.auto_edit.inspect_requested_audio.native_samples",
                            side_effect=lambda run, lo, hi, role: (pcm[lo:hi], RATE)),
                      patch("subtitler.auto_edit.inspect_requested_audio.inspect", return_value=[
                          dict(binding="owned audio", observations=dict(tail_class=category)),
                      ]) as inspect):
                    material, candidate, changes = apply(run, packet, plan, root, validate)
                if expected_cut is not None:
                    inspect.assert_called_once()
                    self.assertEqual(changes[0]["last_word_end_ms"], 890)
                    self.assertEqual(candidate["sections"][0]["end_ms"], expected_cut)
                    self.assertEqual(candidate["sections"][1]["start_ms"], expected_cut)
                    self.assertEqual(material["voice_tail_trims"], changes)
                else:
                    self.assertEqual(inspect.call_count, int(category == "expressive_or_reaction"))
                    self.assertFalse(changes)
                    self.assertEqual(candidate, plan)


class BossRetryPolicyTests(unittest.TestCase):
    def test_boss_retry_route_compares_departure_when_later_entrance_is_readable(self):
        policy = route_policy(dict(route="boss_retries"))
        self.assertIn("retained attempt already has a readable boss entrance", policy)
        self.assertIn("compare a speech-safe departure just after the last retained remark", policy)
        self.assertIn("distinct setup or makes the failure and restart understandable", policy)
        for route in ("wave_retries", "boss_battle", "ordinary"):
            self.assertNotIn("last retained remark", route_policy(dict(route=route)))
