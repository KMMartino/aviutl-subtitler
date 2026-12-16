import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from PIL import Image, ImageDraw

from subtitler import subtitle_consolidation as subtitles
from subtitler.auto_edit import collect_features
from subtitler.model_request_budget import ModelRequestBudget
from subtitler.perplexity_decisions import request_body


class SubtitleConsolidationTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.budget = ModelRequestBudget(8, weighted_luna=True)
        self.enterContext(patch.object(collect_features.run, "ROOT", self.root, create=True))
        self.enterContext(patch.object(collect_features.run, "BUDGET", self.budget, create=True))
        self.enterContext(patch.dict(os.environ, {"PERPLEXITY_API_KEY": "test-only"}))
        self.codex = self.enterContext(patch.object(collect_features.run, "inspect", side_effect=AssertionError))
        self.enterContext(patch("subtitler.analysis_decisions.load_env_file", side_effect=AssertionError))
        self.frames = {}
        for i in range(10):
            path = self.root / f"{i}.jpg"
            Image.new("L", (32, 32), 200 + i).save(path)
            self.frames[str(i)] = dict(id=str(i), source_ms=i * 500, path=str(path))
        self.guards = [dict(id="speech", evidence_frame_ids=list(self.frames))]

    def test_decider_packs_shared_images_and_reuses_verified_answers(self):
        def answer(payload, key):
            self.assertEqual(key, "test-only")
            body = request_body(payload)
            self.assertEqual(body["model"], "pplx-decider-v1.3")
            self.assertTrue(all(q["type"] == "noul" for q in body["questions"].values()))
            return dict(usage=dict(input_tokens=10), answers=[
                dict(name=q["name"], type="predicate", probability=.89 if q["name"].endswith("007") else .9)
                for q in payload["questions"]
            ])

        with patch("subtitler.perplexity_decisions.inspect", side_effect=answer) as provider:
            groups = collect_features.subtitle_groups(self.guards, self.frames)
            # Relevance reuses the finished grouping without regenerating crops.
            with patch.object(collect_features, "subtitle_frames", side_effect=AssertionError):
                self.assertEqual(collect_features.subtitle_groups(self.guards, self.frames), groups)
        self.assertEqual(provider.call_count, 2)
        self.assertEqual(sorted(len(call.args[0]["questions"]) for call in provider.call_args_list), [2, 7])
        self.assertEqual([g["evidence_frame_ids"] for g in groups], [list("01234567"), list("89")])
        self.assertEqual([g["representative_frame_id"] for g in groups], ["7", "9"])
        self.assertEqual([key for batch in subtitles.expand(subtitles.batches(groups))
                          for row in batch for key in row["evidence_frame_ids"]], list(self.frames))
        self.assertGreater(self.budget.snapshot()["group_peak"]["decider"], 0)
        self.codex.assert_not_called()

    def test_independent_pairs_count_both_images_against_limit(self):
        guards = [dict(id=str(i), evidence_frame_ids=[str(i), str(i+1)]) for i in range(0, 10, 2)]
        pairs = subtitles.pairs(guards, self.frames)
        packed = subtitles.comparison_batches(pairs)
        self.assertEqual([len(batch) for batch in packed], [4, 1])
        self.assertEqual([row for batch in packed for row in batch], pairs)

    def test_no_requests_for_isolated_frames(self):
        guards = [dict(id="one", evidence_frame_ids=["0", "2"])]
        with patch("subtitler.perplexity_decisions.inspect", side_effect=AssertionError):
            groups = collect_features.subtitle_groups(guards, self.frames)
        self.assertEqual([g["evidence_frame_ids"] for g in groups], [["0"], ["2"]])

    def test_provider_failure_propagates_without_fallback(self):
        with patch("subtitler.perplexity_decisions.inspect", side_effect=RuntimeError("unavailable")):
            with self.assertRaisesRegex(RuntimeError, "unavailable"):
                collect_features.subtitle_groups(self.guards, self.frames)
        self.codex.assert_not_called()
        self.assertFalse(list(self.root.rglob("groups.json")))

    def draw_line(self, key, text, x=100):
        path = self.root / f"{key}.png"
        image = Image.new("L", (400, 50), 25)
        ImageDraw.Draw(image).text((x, 10), text, fill=240, font_size=18)
        image.save(path)
        self.frames[key]["path"] = str(path)
        return subtitles.subtitle_strokes(str(path))

    def test_changed_word_speaker_and_weak_evidence_need_review(self):
        line = self.draw_line("0", "A: Wait at gate 3.")
        self.assertTrue(subtitles.obvious_repeat(line, line))
        for text in ("B: Wait at gate 3.", "A: Wait at gate 8.", "A: Wait at gate 3. Go"):
            self.assertFalse(subtitles.obvious_repeat(line, self.draw_line("1", text)))
        for text in ("", "FPS 60"):
            weak = self.draw_line("2", text, x=0)
            self.assertFalse(subtitles.obvious_repeat(weak, weak))
        self.assertFalse(subtitles.obvious_repeat(line, line[:-1]))

    def test_mixed_local_and_remote_retain_source_order(self):
        for key in "0123":
            self.draw_line(key, "A: Wait at gate 3." if key in "01" else "B: Wait at gate 8.")
        guards = [dict(id="speech", evidence_frame_ids=list("0123"))]

        def classify(folder, frames, questions, *args, **kwargs):
            self.assertEqual([f["id"] for f in frames], ["1", "2"])
            return dict(answers=[dict(name=q["name"], type="predicate", probability=.01) for q in questions])

        with patch.object(subtitles, "classify", side_effect=classify) as provider:
            result = subtitles.consolidate(guards, self.frames, self.frames, self.root,
                                           budget=self.budget, cropped=True)
        provider.assert_called_once()
        self.assertEqual([r["evidence_frame_ids"] for r in result], [list("01"), list("23")])

    def test_subtle_change_concentrated_in_one_glyph_needs_review(self):
        line = self.draw_line("0", "Please wait at gate 3")
        altered = line.copy()
        altered[16:18, 120] = 0.35 if line[16:18, 120].mean() < 0.5 else 0.65
        self.assertFalse(subtitles.obvious_repeat(line, altered))

    def test_shortcut_only_applies_to_crops(self):
        for key in "01":
            self.draw_line(key, "The same line")
        guards = [dict(id="speech", evidence_frame_ids=list("01"))]
        with patch.object(subtitles, "classify", side_effect=RuntimeError("needs review")):
            result = subtitles.consolidate(guards, self.frames, self.frames, self.root,
                                           budget=self.budget, cropped=True)
            self.assertEqual(len(result), 1)
            with self.assertRaisesRegex(RuntimeError, "needs review"):
                subtitles.consolidate(guards, self.frames, self.frames, self.root,
                                      budget=self.budget, cropped=False)

    def test_same_ids_with_changed_pixels_region_or_ownership_recompute(self):
        guards = [dict(id="one", evidence_frame_ids=["0"])]
        with patch.object(collect_features, "subtitle_frames", wraps=collect_features.subtitle_frames) as crop:
            collect_features.subtitle_groups(guards, self.frames)
            Image.new("L", (32, 32), 12).save(self.frames["0"]["path"])
            collect_features.subtitle_groups(guards, self.frames)
            guards[0]["id"] = "two"
            collect_features.subtitle_groups(guards, self.frames)
            collect_features.run.save(self.root / "features/subtitle-crop-region.json",
                                      dict(region=[0,.5,1,1], content_region=[0,.25,1,1]))
            collect_features.subtitle_groups(guards, self.frames)
            self.assertEqual(crop.call_count, 4)
            self.assertEqual(crop.call_args.args[1], [0,.25,1,1])

    def test_changed_text_cannot_use_alternate_stroke_path(self):
        def evidence(key, text):
            self.draw_line(key, text)
            with Image.open(self.frames[key]["path"]) as im:
                return subtitles.CropEvidence(im.convert("L"))

        a = evidence("0", "A: Wait at gate 3.")
        self.assertTrue(a.matches(a))
        for text in ("B: Wait at gate 3.", "A: Wait at gate 8.", "A: Wait at gate 3. Go", ""):
            self.assertFalse(a.matches(evidence("1", text)))

    def test_moving_bright_edge_outside_text_can_match(self):
        def frame(edge, text):
            image = Image.new("L", (640, 70), 20)
            draw = ImageDraw.Draw(image)
            draw.rectangle((edge, 0, 640, 70), fill=240)
            draw.text((180, 16), text, font_size=22, fill=240)
            return subtitles.CropEvidence(image)

        line = frame(590, "There is a change ahead.")
        moved = frame(560, "There is a change ahead.")
        self.assertFalse(subtitles.obvious_repeat(line.strokes, moved.strokes))
        self.assertTrue(line.matches(moved))
        self.assertFalse(line.matches(frame(560, "There is a danger ahead.")))
        self.assertFalse(frame(590, "").matches(frame(560, "")))
