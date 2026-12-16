from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from subtitler.auto_edit import collect_features as features
from subtitler.model_request_budget import ModelRequestBudget


class DialogueDetectionTests(unittest.TestCase):
    def setUp(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.frames = [dict(id=f"game-frame-{t}", source_ms=t, path=f"screen-{t}.jpg") for t in range(0, 4500, 500)]
        self.combined = dict(
            frames=[self.frames[3]],
            observations=[dict(frame_id=self.frames[3]["id"], dialogue_role="character_subtitle")],
        )
        self.enterContext(
            patch.multiple(
                features.run,
                ROOT=root,
                SID="test",
                DURATION=4500,
                STATE=dict(game_fingerprint=dict(digest="a" * 64)),
                BUDGET=ModelRequestBudget(8, weighted_luna=True),
                create=True,
            )
        )
        self.enterContext(patch.object(features.run, "frame", side_effect=lambda t, prefix: self.frames[t // 500]))
        self.enterContext(patch.object(features, "query", side_effect=AssertionError))

    def test_only_ambiguous_crops_get_a_paired_review_and_edges_use_decider(self):
        def scan(folder, images, questions, context, **options):
            self.assertEqual(options["model"], "pplx-decider-v1.3")
            self.assertLessEqual(len(images), 8)
            self.assertEqual([q["name"] for q in questions], [f["id"] for f in images])
            if folder.name.startswith("edge-check"):
                self.assertEqual([f["source_ms"] for f in images], [500, 1500, 2500])
                self.assertTrue(all(f["path"].startswith("screen-") for f in images))
                return dict(answers=[dict(name=f["id"], type="predicate", probability=0.01) for f in images])
            return dict(
                answers=[
                    dict(name=f["id"], type="predicate", probability=0.75 if f["source_ms"] in (1000, 2000) else 0.01)
                    for f in images
                ]
            )

        def review(folder, images, questions, context, **options):
            self.assertEqual(options["model"], "gpt-6-luna")
            self.assertEqual(
                [f["path"] for f in images], ["crop-1000.jpg", "screen-1000.jpg", "crop-2000.jpg", "screen-2000.jpg"]
            )
            self.assertEqual([q["name"] for q in questions], ["game-frame-1000", "game-frame-2000"])
            return dict(answers=[dict(name=q["name"], type="predicate", probability=0.99) for q in questions])

        def crops(frames, region):
            return [dict(f, path=f"crop-{f['source_ms']}.jpg") for f in frames]

        with (
            patch.object(features, "subtitle_region", return_value=(0, 0.8, 1, 1)),
            patch.object(features, "subtitle_frames", side_effect=crops),
            patch.object(features, "classify_decider", side_effect=scan) as decider,
            patch.object(features, "classify", side_effect=review) as luna,
        ):
            guards, frames = features.dialogue_evidence(self.combined)
            self.assertEqual(features.dialogue_evidence(self.combined), (guards, frames))
        self.assertEqual(decider.call_count, 3)
        luna.assert_called_once()
        self.assertEqual([g["evidence_frame_ids"] for g in guards], [["game-frame-1000"], ["game-frame-2000"]])

    def test_loading_tip_is_not_resubmitted_at_the_first_real_dialogue_edge(self):
        def scan(folder, images, questions, context, **options):
            self.assertEqual([f["source_ms"] for f in images], [4000])
            return dict(answers=[dict(name=images[0]["id"], type="predicate", probability=0.99)])

        def matches(images, templates):
            return {f["id"] for f in images if f["source_ms"] < 4000}

        with (
            patch.object(features, "subtitle_region", return_value=(0, 0.8, 1, 1)),
            patch.object(features, "subtitle_frames", side_effect=lambda frames, region: frames),
            patch.object(features.loading_screens, "repeated_tips", side_effect=matches),
            patch.object(features, "classify_decider", side_effect=scan) as decider,
            patch.object(features, "classify", side_effect=AssertionError),
        ):
            guards, frames = features.dialogue_evidence(self.combined)
        self.assertEqual(decider.call_count, 1)
        self.assertEqual(len(frames), len(self.frames))
        self.assertEqual(guards[0]["evidence_frame_ids"], ["game-frame-4000"])

    def test_no_crop_uses_single_frame_evidence_without_duplicate_review(self):
        def scan(folder, images, questions, context, **options):
            return dict(answers=[dict(name=f["id"], type="predicate", probability=0.99) for f in images])

        with (
            patch.object(features, "subtitle_region", return_value=None),
            patch.object(features, "classify_decider", side_effect=scan) as decider,
            patch.object(features, "classify", side_effect=AssertionError),
        ):
            guards, _ = features.dialogue_evidence(self.combined)
        self.assertEqual(decider.call_count, 2)
        self.assertEqual(guards[0]["evidence_frame_ids"], [f["id"] for f in self.frames])
