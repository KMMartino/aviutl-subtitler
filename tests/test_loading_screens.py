from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

import numpy as np
from PIL import Image

from subtitler.auto_edit import loading_screens as loading
from subtitler.auto_edit.collect_features import dialogue_windows
from subtitler.editorial_deferred_context import deferred_view
from subtitler.editorial_instruction_selection import selected_policy


class LoadingScreenTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.run = SimpleNamespace(
            ROOT=self.root, SID="test", STATE={"game_fingerprint": {"digest": "a" * 64}}, save=Mock()
        )
        self.combined = dict(frames=[], observations=[])

    def add(self, ms, text="", role="ui", activity="scripted_sequence", transition="stable", pixels=None):
        key = f"game-frame-{ms}"
        path = self.root / f"{ms}.png"
        if pixels is not None:
            Image.fromarray(pixels).save(path)
        self.combined["frames"].append(dict(id=key, source_ms=ms, path=str(path)))
        self.combined["observations"].append(
            dict(
                frame_id=key,
                ongoing_state_ja=text,
                dialogue_role=role,
                activity=activity,
                transition_state=transition,
                screen_text_ja="sample",
            )
        )
        return key

    def collect(self, choices):
        answers = [dict(name=k, choice=v) for k, v in choices.items()]
        with patch.object(loading, "inspect", return_value=answers):
            return loading.collect(self.run, self.combined, windows=[(0, 10000)])

    def test_stable_play_requires_no_requests(self):
        self.add(0, "通常の会話", role="character_subtitle")
        self.add(500, "リロード中", activity="combat")
        with patch.object(loading, "classify", side_effect=AssertionError):
            result = loading.collect(self.run, self.combined, windows=[(0, 1000)])
        self.assertEqual(result["observations"], self.combined["observations"])

    def test_no_dialogue_or_distant_loading_needs_no_model(self):
        self.add(0, "ロード画面")
        self.assertEqual(dialogue_windows(self.combined, 60000), [])
        with patch.object(loading, "classify", side_effect=AssertionError):
            self.assertEqual(loading.inspect(self.run, self.combined, []), [])
            self.add(20000, "ロード画面", activity="menu")
            self.add(21000, "dialogue", role="character_subtitle")
            windows = dialogue_windows(self.combined, 60000)
            self.assertEqual(windows, [(17500, 24500)])
            self.assertEqual(loading.inspect(self.run, self.combined, windows), [])

    def test_independent_consumers_reuse_original_packet_identity(self):
        self.add(0, "ロード画面")
        self.add(3000)
        self.add(19000)
        self.add(22000, "ロード画面")
        self.add(25000, "dialogue", role="character_subtitle")
        batches = list(loading.packets(self.combined))
        first = list(loading.requested_packets(self.combined, [(0, 1000)]))
        second = list(loading.requested_packets(self.combined, [(25000, 26000)]))
        self.assertEqual(first, [(0, batches[0])])
        self.assertEqual(second, [(1, batches[1])])
        self.assertEqual(list(loading.requested_packets(self.combined, [(25000, 26000)] * 2)), second)
        self.assertEqual(list(loading.requested_packets(self.combined, [(16000, 18000)])), [])

    def test_local_loading_hint_survives_sparse_view_only_when_present(self):
        self.add(0)
        packet = dict(frames=self.combined["frames"], connected_episode_observations=self.combined["observations"])
        with patch(
            "subtitler.editorial_instruction_selection.select_instructions",
            return_value=dict(omitted=[], archetypes=[]),
        ):
            normal = selected_policy(deferred_view(packet))
            packet["connected_episode_observations"][0]["loading_state"] = "transition"
            self.assertEqual(selected_policy(deferred_view(packet)), normal)
            packet["connected_episode_observations"][0]["loading_state"] = "loading"
            self.assertIn("meaningful commentary", selected_policy(deferred_view(packet))[len(normal) :])

    def test_packets_preserve_target_identity_and_image_limit(self):
        keys = [self.add(t, "ロード画面") for t in range(0, 10500, 500)]
        self.combined["frames"].append(dict(id="facecam-1", source_ms=1))
        batches = list(loading.packets(self.combined))
        self.assertEqual([f["id"] for frames, targets in batches for f in frames if f["id"] in targets], keys)
        self.assertTrue(all(len(frames) <= 8 for frames, _ in batches))

    def test_mismatched_dialogue_requires_repeated_still_and_preserves_fade(self):
        art = np.tile(np.arange(128, dtype=np.uint8), (72, 1))
        a = self.add(0, "ロード画面", pixels=art)
        b = self.add(3000, "dialogue", role="character_subtitle", pixels=art, transition="in_progress")
        c = self.add(3500, role="character_subtitle", pixels=255 - art)
        d = self.add(4000, role="character_subtitle")
        e = self.add(9000, role="character_subtitle", pixels=art)
        result = self.collect({a: "loading", b: "loading", c: "loading", d: "transition", e: "loading"})
        self.assertEqual(result["loading_detection"]["loading_ids"], [a, b])
        self.assertEqual(result["loading_detection"]["transition_ids"], [d])
        self.assertEqual(result["observations"][1]["transition_state"], "in_progress")
        self.assertEqual(result["observations"][1]["dialogue_role"], "ui")
        self.assertEqual(result["observations"][1]["screen_text_ja"], "")
        self.assertEqual(self.combined["observations"][1]["dialogue_role"], "character_subtitle")
        self.assertTrue(all(row["dialogue_role"] == "character_subtitle" for row in result["observations"][2:]))

    def test_icon_menu_and_darkness_are_insufficient(self):
        keys = [
            self.add(0, "ロード画面", activity="menu"),
            self.add(500, "読み込み表示", activity="traversal"),
            self.add(1000, "black", role="none", transition="black"),
        ]
        result = self.collect({k: "loading" for k in keys})
        self.assertEqual(result["loading_detection"]["loading_ids"], [])

    def test_faded_text_matches_but_new_line_and_blank_do_not(self):
        ref = np.zeros((48, 128), dtype=np.float32)
        ref[8:16, 4:100:2] = 80
        faded = ref * 0.45
        self.assertTrue(loading.same_tip(ref, faded))
        faded[25:35, 5:100:3] = 60
        self.assertFalse(loading.same_tip(ref, faded))
        self.assertFalse(loading.same_tip(ref, np.zeros_like(ref)))
        self.assertFalse(loading.same_tip(np.zeros_like(ref), ref))
