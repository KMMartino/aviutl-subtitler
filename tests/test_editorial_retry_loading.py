"""Retry loading uses source-owned native darkness and independently classified UI."""

from copy import deepcopy
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from subtitler.auto_edit import collect_features
from subtitler.auto_edit.black_boundary_refinement import measure_retry
from subtitler.editorial_black_boundary import refine_plan, retry_black_plateaus
from subtitler.editorial_feature_handoff import FEATURES, compose_feature_packet


def frame(t, **kwargs):
    return dict(id=f"game-frame-{t}", source_ms=t, path=f"{t}.jpg")


def metric(n, dark=False):
    return dict(source_frame=n, rgb_mean=2 if dark else 25, rgb_p99=4 if dark else 90)


class RetryLoadingTests(unittest.TestCase):
    def setUp(self):
        self.run = SimpleNamespace(
            SID="source", STATE={"game_fingerprint": {"digest": "a" * 64}},
            DURATION=10000, RAW_FRAME_RATE=60, BUDGET=SimpleNamespace(luna_limit=1),
            ROOT=Path("unused"), frame=frame, save=Mock(),
        )
        stamps = [500, 4000, 7500]
        self.combined = dict(
            frames=[frame(t) for t in stamps],
            observations=[
                dict(frame_id=frame(t)["id"], transition_state="stable", screen_text_ja=label)
                for t, label in zip(stamps, ("YOU ARE DEAD", "YOU ARE DEAD", ""))
            ],
        )

    def collect(self, result):
        with (
            patch.object(collect_features, "run", self.run),
            patch.object(collect_features, "measure_retry", return_value=[(5800, 6316.666666666667)]) as native,
            patch.object(collect_features, "query", return_value=result) as inspect,
        ):
            collected = collect_features.transitions(self.combined)
        return collected, native, inspect

    def test_stable_death_to_gameplay_scan_supplies_first_black_as_editable_departure(self):
        collected, native, inspect = self.collect(dict(
            loading_frame_id="game-frame-6317", resumed_frame_id="game-frame-7442",
        ))
        native.assert_called_once_with(self.run, 4000, 7500, 60)
        inspect.assert_called_once()
        departure = collected["black_choices"][0]
        self.assertEqual(departure["candidate_ms"], 5800)
        self.assertEqual(departure["removable_loading_ms"], [6316.666666666667, 7442])
        self.assertEqual(collected["guards"][0]["end_ms"], 5800)
        packet = compose_feature_packet(
            dict(source_id="source", scope_ms=[0, 9000], boundaries=[]),
            dict(
                source_id="source", game_digest="a" * 64, mic_digest="b" * 64,
                status=dict.fromkeys(FEATURES, "complete"), prepass={}, vocal_observations=[],
                protected_game_dialogue=[], protected_visual_transitions=collected["guards"],
                visual_cut_choices=collected["black_choices"],
            ),
        )
        self.assertEqual(packet["boundaries"], [dict(id="black-handoff-5800", source_ms=5800)])
        plan = dict(sections=[
            dict(treatment="keep", start_ms=0, end_ms=7150, end_placement="exact"),
            dict(treatment="remove", start_ms=7150, end_ms=9000),
        ])
        measure = Mock()
        _, placed, reports = refine_plan(packet, plan, measure, lambda p, _: p)
        measure.assert_not_called()
        self.assertEqual(placed["sections"][0]["end_id"], "black-handoff-5800")
        self.assertEqual(placed["sections"][0]["end_ms"], 5800)
        self.assertEqual(placed["sections"][1]["start_ms"], 5800)
        self.assertEqual(placed["sections"][1]["end_ms"], 9000)
        self.assertEqual(reports[0]["status"], "adjusted")
        self.assertEqual(plan["sections"][0]["end_ms"], 7150)
        for lane in ("voice_cut_envelopes", "protected_game_dialogue", "optional_game_dialogue",
                     "protected_visual_transitions"):
            with self.subTest(lane=lane):
                protected = deepcopy(packet)
                protected.setdefault(lane, []).append(dict(start_ms=6000, end_ms=6200))
                _, unchanged, rows = refine_plan(protected, plan, measure, lambda p, _: p)
                self.assertEqual(unchanged, plan)
                self.assertEqual(rows[0]["status"], "unresolved")
        outside = deepcopy(plan)
        outside["sections"][0]["end_ms"] = outside["sections"][1]["start_ms"] = 7500
        self.assertEqual(refine_plan(packet, outside, measure, lambda p, _: p)[2], [])

    def test_retry_checkpoint_observation_also_opens_a_bounded_scan(self):
        self.combined["observations"][1]["screen_text_ja"] = "チェックポイントから再開"
        self.combined["observations"][0]["screen_text_ja"] = ""
        _, native, _ = self.collect(dict(loading_frame_id="", resumed_frame_id=""))
        native.assert_called_once_with(self.run, 4000, 7500, 60)

    def test_uncertain_loading_or_missing_resume_never_creates_a_departure(self):
        for result in (
            dict(loading_frame_id="", resumed_frame_id="game-frame-7442"),
            dict(loading_frame_id="game-frame-6317", resumed_frame_id=""),
            dict(loading_frame_id="game-frame-6692", resumed_frame_id="game-frame-7442"),
        ):
            with self.subTest(result=result):
                self.assertEqual(self.collect(result)[0], dict(guards=[], black_choices=[]))

    def test_ordinary_stable_menu_is_not_scanned(self):
        for row in self.combined["observations"]:
            row["screen_text_ja"] = "Inventory"
        collected, native, inspect = self.collect({})
        native.assert_not_called()
        inspect.assert_not_called()
        self.assertEqual(collected, dict(guards=[], black_choices=[]))

    def test_native_scan_uses_consecutive_frames_and_rejects_unbracketed_darkness(self):
        metrics = [metric(i, i in {60, 61, 63, 65, 66, 67, 70, 71, 72}) for i in range(60, 73)]
        with patch("subtitler.auto_edit.black_boundary_refinement._decode_central_metrics", return_value=metrics) as read:
            self.assertEqual(measure_retry(self.run, 1000, 1200, 60), [(65 * 1000 / 60, 68 * 1000 / 60)])
        read.assert_called_once_with(self.run, 60, 13, 60)
        with self.assertRaisesRegex(ValueError, "consecutive"):
            retry_black_plateaus(metrics[1:4] + metrics[5:], 60)

    def test_retry_window_bridges_sampled_loading_frame_to_resumed_gameplay(self):
        self.combined["frames"] = [
            dict(id="f0", source_ms=4000),
            dict(id="f1", source_ms=6500),
            dict(id="f2", source_ms=9500),
        ]
        self.combined["observations"] = [
            dict(frame_id="f0", transition_state="stable", screen_text_ja="YOU ARE DEAD", ongoing_state_ja="", instant_event_ja=""),
            dict(frame_id="f1", transition_state="stable", screen_text_ja="Loading...", ongoing_state_ja="", instant_event_ja=""),
            dict(frame_id="f2", transition_state="stable", screen_text_ja="", ongoing_state_ja="探索再開", instant_event_ja=""),
        ]
        _, native, _ = self.collect(dict(loading_frame_id="", resumed_frame_id=""))
        native.assert_called_once_with(self.run, 4000, 9500, 60)
