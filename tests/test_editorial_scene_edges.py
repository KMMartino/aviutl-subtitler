"""Scan-window seam merging for continuous scripted cutscene candidates."""
import json
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from tempfile import TemporaryDirectory
import threading
from types import SimpleNamespace
import unittest
from unittest.mock import MagicMock, Mock, patch

from subtitler import editorial_scene_edges as edges
from subtitler.editorial_encounter_ownership import fixed_partition, prepare_fixed_spans
from subtitler.editorial_scene_edges import scene_candidates
from subtitler.exo import time_to_frame


class SceneEdgeSeamTests(unittest.TestCase):
    def _run_scan(self, seam_activity: str, seam_transition: str = "stable"):
        # Window 13 ends at 14 * 360000 = 5,040,000 ms; window 14 begins at 5,040,000 ms.
        # Reproduce the scene-38/39 seam where an intervening sample at 5,039,983 ms is skipped
        # by the window-13 scanner while remaining a scripted_sequence sample.
        window_ms = 360_000
        seam = 14 * window_ms  # 5,040,000 ms
        samples = [
            (seam - 7000, "scripted_sequence", "stable"),
            (seam - 3500, "scripted_sequence", "stable"),
            (seam - 17, seam_activity, seam_transition),
            (seam, "scripted_sequence", "stable"),
            (seam + 3500, "scripted_sequence", "stable"),
            (seam + 7000, "gameplay", "stable"),
        ]
        frames = [dict(id=f"game-frame-{t}", source_ms=t) for t, _, _ in samples]
        observations = [
            dict(frame_id=f"game-frame-{t}", activity=act, transition_state=tr, ongoing_state_ja="cutscene")
            for t, act, tr in samples
        ]
        packet = dict(frames=frames, connected_episode_observations=observations)

        def inspect(job, folder):
            op = job["operation"]
            if op == "scene-scan-13":
                return dict(scenes=[dict(
                    first_id=f"game-frame-{seam - 7000}",
                    last_id=f"game-frame-{seam - 3500}",
                    confidence="likely",
                    summary_ja="part 1",
                )])
            if op == "scene-scan-14":
                return dict(scenes=[dict(
                    first_id=f"game-frame-{seam}",
                    last_id=f"game-frame-{seam + 3500}",
                    confidence="likely",
                    summary_ja="part 2",
                )])
            return dict(scenes=[])

        def save(path, value):
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(json.dumps(value), encoding="utf-8")

        run = SimpleNamespace(
            SID="source",
            DURATION=seam + 10_000,
            planner_payload=lambda x: x,
            inspect=inspect,
            save=save,
            load=lambda p: json.loads(p.read_text(encoding="utf-8")),
        )
        with TemporaryDirectory() as tmp:
            return scene_candidates(run, packet, Path(tmp))

    def test_continuous_scripted_seam_merges_across_window_boundary(self):
        spans = self._run_scan("scripted_sequence", "stable")
        self.assertEqual(len(spans), 1)
        self.assertEqual(spans[0]["first_id"], "game-frame-5033000")
        self.assertEqual(spans[0]["last_id"], "game-frame-5043500")
        self.assertIn("part 1 / part 2", spans[0]["summary_ja"])

    def test_intervening_gameplay_or_loading_keeps_scenes_separate(self):
        for act, tr in (("gameplay", "stable"), ("scripted_sequence", "loading")):
            with self.subTest(activity=act, transition_state=tr):
                spans = self._run_scan(act, tr)
                self.assertEqual(len(spans), 2)


class SceneFallbackTests(unittest.TestCase):
    def test_fallback_splits_at_reliable_ui_or_loading_observations(self):
        run = SimpleNamespace(
            SID="source", DURATION=22000, planner_payload=lambda value: value,
            inspect=Mock(return_value=dict(scenes=[])), save=Mock(),
        )
        stamps = [0, 3500, 7000, 10500, 14000, 17500, 21000]
        frames = [dict(id=f"game-frame-{ms}", source_ms=ms) for ms in stamps]
        observations = [dict(frame_id=f["id"], activity="scripted_sequence",
                             dialogue_role="ui", ongoing_state_ja="演出中、画面端に小さなHUDが表示される")
                        for f in frames]
        for interruption in [
            dict(activity="menu"),
            dict(ongoing_state_ja="A modal UI pickup interrupts the presentation."),
            dict(instant_event_ja="装備のチュートリアルが表示される"),
            dict(transition_state="loading"),
            dict(ongoing_state_ja="ローディング画面が続く"),
        ]:
            with self.subTest(interruption=interruption):
                interrupted = observations.copy()
                interrupted[3] = dict(interrupted[3], **interruption)
                spans = scene_candidates(run, dict(frames=frames, connected_episode_observations=interrupted),
                                         Path("fallback"))
                self.assertEqual([(s["first_id"], s["last_id"]) for s in spans],
                                 [("game-frame-0", "game-frame-7000"), ("game-frame-14000", "game-frame-21000")])

        spans = scene_candidates(run, dict(frames=frames, connected_episode_observations=observations),
                                 Path("fallback"))
        self.assertEqual([(s["first_id"], s["last_id"]) for s in spans],
                         [("game-frame-0", "game-frame-21000")])


class SceneConfirmationTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.responses = {}
        self.run = SimpleNamespace(
            DURATION=3_200_000, SID="source", save=Mock(),
            frame=lambda ms, **_: dict(id=f"frame-{ms}", source_ms=ms, path=str(ms)),
            inspect=Mock(side_effect=lambda job, _: self.responses[job["operation"].removeprefix("confirm-scene-")]),
        )
        self.cues = self.enterContext(patch.object(edges, "cached_measured_cues", return_value=[]))

    @staticmethod
    def scene(identity, start, end):
        return dict(id=identity, kind="cutscene", start_ms=start, end_ms=end, purpose_ja="会話シーン")

    def response(self, identity, entrance, exit_, *, category="cinematic"):
        self.responses[identity] = dict(
            category=category, is_cutscene=category == "cinematic" and exit_ != "unverified",
            edges=dict(entrance_id=entrance, exit_id=exit_), reason_ja="映像で確認",
        )

    def confirm(self, *proposals, packet=None):
        return edges.confirm_cutscenes(self.run, packet or {}, list(proposals), self.root)

    def test_shared_shot_change_and_unresolved_fragments_use_outer_edges(self):
        # The two windows name the same measured source cue independently.
        def measure(_run, lo, hi, _rate, key):
            if lo <= 1_211_017 < hi:
                return [dict(id=f"{key}-cue-00", kind="sharp_image_change", ms=1_211_017)]
            return []

        self.cues.side_effect = measure
        self.response("scene-05", "frame-1172000", "exit-cue-00")
        self.response("scene-06", "entrance-cue-00", "unverified")
        self.response("scene-07", "unverified", "unverified")
        self.response("scene-08", "unverified", "frame-1431500")
        self.response("scene-05-through-scene-08", "frame-1172000", "frame-1431500")
        scene, = self.confirm(
            self.scene("scene-05", 1_172_500, 1_211_000),
            self.scene("scene-06", 1_214_500, 1_232_000),
            self.scene("scene-07", 1_232_000, 1_270_500),
            self.scene("scene-08", 1_270_500, 1_431_500),
        )
        self.assertEqual((scene["start_ms"], scene["end_ms"]), (1_172_000, 1_431_500))
        self.assertEqual(scene["fragment_ids"], ["scene-05", "scene-06", "scene-07", "scene-08"])
        self.assertEqual(scene["visual_confirmation"]["exit_status"], "verified")
        job = self.run.inspect.call_args.args[0]
        self.assertIn("1172000", job["images"])
        self.assertIn("1431500", job["images"])
        self.assertNotIn("1234000", job["images"])
        saved = self.run.save.call_args.args[1]
        self.assertEqual(len(saved["classifications"]), 5)

    def test_verified_return_to_gameplay_keeps_distinct_cinematics(self):
        self.response("a", "frame-10000", "frame-19500")
        self.response("b", "frame-20500", "frame-30000")
        scenes = self.confirm(self.scene("a", 10_000, 20_000), self.scene("b", 20_000, 30_000))
        self.assertEqual([(s["start_ms"], s["end_ms"]) for s in scenes], [(10_000, 19_500), (20_500, 30_000)])
        self.assertEqual(self.run.inspect.call_count, 2)

    def test_loading_sample_blocks_an_unresolved_merge(self):
        self.response("a", "frame-10000", "unverified")
        self.response("b", "frame-24500", "frame-30000")
        packet = dict(
            frames=[dict(id="game-frame-22000", source_ms=22_000)],
            connected_episode_observations=[dict(frame_id="game-frame-22000", transition_state="loading")],
        )
        scenes = self.confirm(self.scene("a", 10_000, 20_000), self.scene("b", 24_500, 30_000), packet=packet)
        self.assertEqual([s["id"] for s in scenes], ["a", "b"])
        self.assertEqual(scenes[0]["end_ms"], 22_000)
        self.assertEqual(self.run.inspect.call_count, 2)

    def test_dialogue_choice_without_exit_locks_verified_entrance(self):
        self.cues.side_effect = lambda _run, lo, hi, _rate, key: [
            dict(id=f"{key}-cue-00", kind="sharp_image_change", ms=2_941_600)
        ] if lo <= 2_941_600 < hi else []
        self.response("scene-29", "entrance-cue-00", "unverified")
        scene, = self.confirm(self.scene("scene-29", 2_940_000, 3_104_500))
        self.assertEqual((scene["start_ms"], scene["end_ms"]), (2_941_600, 3_109_500))
        self.assertEqual(scene["visual_confirmation"]["edges"]["exit_id"], "unverified")
        self.assertEqual(scene["visual_confirmation"]["exit_status"], "provisional")
        self.assertFalse(self.run.save.call_args.args[1]["classifications"][0]["visual_confirmation"]["is_cutscene"])
        fixed = prepare_fixed_spans([scene], [], self.run.DURATION, [])
        owners, gaps, _ = fixed_partition(fixed, [dict(id="cut-16", source_ms=2_957_500)], self.run.DURATION)
        self.assertEqual(owners[0]["kind"], "cutscene")
        self.assertEqual(owners[0]["start_ms"], 2_941_600)
        self.assertFalse(any(point["id"] == "cut-16" for gap in gaps.values() for point in gap))

    def test_unverified_entrance_and_noncinematic_do_not_lock_footage(self):
        self.response("a", "unverified", "unverified")
        self.response("b", "frame-25000", "unverified", category="npc_dialogue")
        self.assertEqual(self.confirm(self.scene("a", 10_000, 20_000), self.scene("b", 25_000, 30_000)), [])

    def test_failed_outer_review_preserves_original_protection(self):
        self.response("a", "frame-10000", "unverified")
        self.response("b", "frame-20000", "frame-30000")
        self.response("a-through-b", "unverified", "unverified", category="gameplay")
        scenes = self.confirm(self.scene("a", 10_000, 20_000), self.scene("b", 20_000, 30_000))
        self.assertEqual([s["id"] for s in scenes], ["a", "b"])
        self.assertEqual([s["visual_confirmation"]["exit_status"] for s in scenes], ["provisional", "verified"])


class NativeSceneCueCacheTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.run = SimpleNamespace(
            ROOT=self.root, GAME=self.root/"source.mkv", DURATION=12000, SID="source",
            STATE=dict(game_fingerprint=dict(digest="game")),
            IO=MagicMock(), save=Mock(),
            frame=lambda t, **_: dict(id=f"frame-{t}", source_ms=t, path=str(t)),
            inspect=Mock(return_value=dict(category="gameplay", is_cutscene=False,
                                           edges=dict(entrance_id="unverified", exit_id="unverified"),
                                           reason_ja="通常の操作画面")),
        )
        self.ffmpeg = self.enterContext(patch.object(
            edges.subprocess, "run", return_value=SimpleNamespace(stdout=bytes(4*144*256))))

    def confirm(self):
        return edges.confirm_cutscenes(self.run, {}, [
            dict(id="scene", kind="cutscene", start_ms=1000, end_ms=3500)],
            self.root/"confirm")

    def test_repeat_confirmation_reuses_measurements_without_subprocess_or_io(self):
        self.assertEqual(self.confirm(), [])
        job = self.run.inspect.call_args.args[0]
        schema_edges = job["schema"]["properties"]["edges"]["properties"]
        self.assertIn("entrance-cue-00", schema_edges["entrance_id"]["enum"])
        self.assertIn("exit-cue-00", schema_edges["exit_id"]["enum"])
        self.assertEqual(self.ffmpeg.call_count, 2)
        self.ffmpeg.reset_mock()
        self.run.IO.reset_mock()
        self.assertEqual(self.confirm(), [])
        self.assertEqual(self.run.inspect.call_args.args[0], job)
        self.ffmpeg.assert_not_called()
        self.run.IO.__enter__.assert_not_called()

    def test_empty_results_are_hits(self):
        self.ffmpeg.return_value.stdout = bytes([200]) * (4*144*256)
        for _ in range(2):
            self.assertEqual(edges.cached_measured_cues(self.run, 0, 500, 60, "entrance"), [])
        self.ffmpeg.assert_called_once()
        self.run.IO.__enter__.assert_called_once()

    def test_changes_to_exact_binding_each_miss(self):
        for lo, hi, rate, prefix in [(0, 500, 60, "entrance"), (1, 500, 60, "entrance"),
                                     (0, 501, 60, "entrance"), (0, 500, 30, "entrance"),
                                     (0, 500, 60, "exit")]:
            cues = edges.cached_measured_cues(self.run, lo, hi, rate, prefix)
            self.assertEqual(cues[0]["id"], f"{prefix}-cue-00")
        self.run.STATE["game_fingerprint"]["digest"] = "changed"
        edges.cached_measured_cues(self.run, 0, 500, 60, "entrance")
        with patch.object(edges, "CUE_ALGORITHM_VERSION", edges.CUE_ALGORITHM_VERSION+1):
            edges.cached_measured_cues(self.run, 0, 500, 60, "entrance")
        self.assertEqual(self.ffmpeg.call_count, 7)

    def test_version_one_cache_cannot_supply_the_new_witness(self):
        self.assertEqual(edges.CUE_ALGORITHM_VERSION, 2)
        with patch.object(edges, "CUE_ALGORITHM_VERSION", 1):
            edges.cached_measured_cues(self.run, 0, 500, 60, "entrance")
        self.ffmpeg.return_value.stdout = self.frame_bytes(20, 20, 0, 0, 0, 6)
        cue, = edges.cached_measured_cues(self.run, 0, 500, 60, "entrance")
        self.assertEqual(cue["first_lit_frame"], 5)
        self.assertEqual(self.ffmpeg.call_count, 2)

    @staticmethod
    def frame_bytes(*levels: int) -> bytes:
        return b"".join(bytes([level]) * (144 * 256) for level in levels)

    def test_black_entrance_uses_the_first_frame_above_threshold_and_exit_keeps_midpoint(self):
        self.ffmpeg.return_value.stdout = self.frame_bytes(20, 20, 5, 0, 5, 6)
        self.run.inspect.return_value = dict(
            category="cinematic", is_cutscene=True,
            edges=dict(entrance_id="entrance-cue-00", exit_id="frame-3500"),
            reason_ja="暗転から演出が始まり、操作画面に戻る",
        )
        scene, = self.confirm()
        cue, = edges.cached_measured_cues(self.run, 0, 6001, 60, "entrance")
        self.assertEqual((cue["start_ms"], cue["end_ms"], cue["ms"]), (33, 67, 50))
        self.assertEqual((cue["first_lit_frame"], cue["first_lit_ms"]), (5, 84))
        self.assertEqual((scene["start_ms"], scene["end_ms"]), (84, 3500))
        self.assertEqual(time_to_frame(scene["start_ms"] / 1000, 60) - 1, 5)
        self.assertEqual(time_to_frame(round(5 * 1000 / 60) / 1000, 60) - 1, 4)

        # The same measured cue denotes its midpoint when used at the exit.
        self.run.inspect.return_value["edges"] = dict(entrance_id="frame-0", exit_id="exit-cue-00")
        scene, = self.confirm()
        self.assertEqual((scene["start_ms"], scene["end_ms"]), (0, 50))

    def test_truncated_black_hold_has_only_approximate_timing(self):
        self.ffmpeg.return_value.stdout = self.frame_bytes(20, 20, 0, 0, 0)
        self.run.inspect.return_value = dict(
            category="cinematic", is_cutscene=True,
            edges=dict(entrance_id="entrance-cue-00", exit_id="frame-3500"),
            reason_ja="暗転付近から演出に切り替わる",
        )
        cue, = edges.measured_cues(self.run.GAME, 0, 83, 60, "entrance")
        self.assertNotIn("first_lit_frame", cue)
        self.assertNotIn("first_lit_ms", cue)
        scene, = self.confirm()
        self.assertEqual(scene["start_ms"], cue["ms"])

    def test_concurrent_same_key_reuses_one_measurement(self):
        start = threading.Barrier(4)

        def read(_):
            start.wait(timeout=5)
            return edges.cached_measured_cues(self.run, 0, 500, 60, "entrance")

        with ThreadPoolExecutor(max_workers=4) as pool:
            results = list(pool.map(read, range(4)))
        self.assertTrue(all(result == results[0] for result in results))
        self.ffmpeg.assert_called_once()
        self.run.IO.__enter__.assert_called_once()

    def test_corrupt_json_is_remeasured_and_replaced(self):
        expected = edges.cached_measured_cues(self.run, 0, 500, 60, "entrance")
        path, = (self.root/"native-scene-cue-cache").glob("*.json")
        path.write_bytes(b'{"binding":')
        self.assertEqual(edges.cached_measured_cues(self.run, 0, 500, 60, "entrance"), expected)
        self.assertEqual(json.loads(path.read_text(encoding="utf-8"))["cues"], expected)
        self.assertEqual(edges.cached_measured_cues(self.run, 0, 500, 60, "entrance"), expected)
        self.assertEqual(self.ffmpeg.call_count, 2)
        self.assertEqual(list(path.parent.iterdir()), [path])


if __name__ == "__main__":
    unittest.main()
