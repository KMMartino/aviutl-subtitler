from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from PIL import Image, ImageDraw

from subtitler.auto_edit import collect_features as features
from subtitler.auto_edit.subtitle_crop import combined_region, consensus_layout, content_region


class SubtitleLayoutTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.path = self.root / "sample.png"
        self.examples = [dict(id=str(i), source_ms=i * 500, path=str(self.path)) for i in range(5)]
        self.rows = [
            dict(frame_id=f["id"], has_subtitle=True, left=0.1, right=0.9, top=0.7, bottom=0.8) for f in self.examples
        ]
        self.rows[-1].update(top=0.88, bottom=0.95)

    def paint(self, lines):
        im = Image.new("L", (400, 200), 20)
        for y in lines:
            ImageDraw.Draw(im).text((80, y), "Dialogue example", fill=240, font_size=14)
        im.save(self.path)

    def selected(self, n=5):
        return consensus_layout(dict(frames=self.rows[:n]), self.examples[:n])["frames"]

    def test_four_boxes_can_correct_an_empty_outlier_with_visible_alternative(self):
        self.paint([140])
        self.assertEqual(self.selected(), self.rows[:4])
        self.assertAlmostEqual(combined_region(dict(frames=self.selected()))[3], 0.82)
        self.rows[0]["has_subtitle"] = False
        self.assertEqual(self.selected(), self.rows)

    def test_keep_different_layout_or_unclear_frame(self):
        for lines in ([140, 176], [176], []):
            self.paint(lines)
            self.assertEqual(self.selected(), self.rows)
        self.paint([140])
        self.rows[-1]["top"] = 0.75
        self.assertEqual(self.selected(), self.rows)
        self.rows[3]["bottom"] = 0.96
        self.assertEqual(self.selected(4), self.rows[:4])

    def test_five_distinct_time_ordered_samples_in_one_request(self):
        frames = [dict(id=str(i), source_ms=i * 500, path=str(self.path)) for i in range(9)]
        samples = frames[::2]
        layout = dict(frames=[dict(self.rows[0], frame_id=f["id"]) for f in samples])
        with (
            patch.object(features.run, "ROOT", self.root, create=True),
            patch.object(features, "query", return_value=layout) as query,
        ):
            region = features.subtitle_region([*reversed(frames), frames[0]])
        query.assert_called_once()
        self.assertEqual(query.call_args.args[-1], samples)
        self.assertAlmostEqual(region[1], 0.68)
        self.assertAlmostEqual(region[3], 0.82)

    def test_mismatched_ids_rejected(self):
        self.rows[0]["frame_id"] = "unrelated"
        with self.assertRaisesRegex(ValueError, "ownership"):
            self.selected()

    def test_recurring_second_row_expands_content_only(self):
        region = (0, .7, 1, .81)
        self.paint([120, 140])
        hints = {"0": "first／row", "1": "another\nline"}
        self.assertEqual(content_region(region, self.examples[:1], hints), region)
        self.assertEqual(content_region(region, self.examples, {"0": "first／row", "1": "first／row"}), region)
        expanded = content_region(region, self.examples, hints)
        self.assertLess(expanded[1], .65)
        self.assertEqual(expanded[3], region[3])
        self.paint([140])
        self.assertEqual(content_region(region, self.examples, hints), region)
