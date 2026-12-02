import configparser
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import tomllib
import unittest
from unittest.mock import patch

from PIL import Image

from subtitler.auto_edit import bridge, review_media, run_full
from subtitler.auto_edit.collect_features import vocal_budget_cap
from subtitler.auto_edit.verify_review import verify
from subtitler.editorial_native_transition import add_scene_change
from subtitler.editorial_project import load_editorial_checkpoint, write_editorial_checkpoint
from subtitler.editorial_project_cli import build_parser
from subtitler.exo import write_exo
from subtitler.game_dialogue_evidence import read_native_dialogue_crop
from subtitler.ktm import exo_to_ktm
from subtitler.media_layout import WideRecordingLayout


WIDE = WideRecordingLayout(3360, 1440, 2560, 2560, 720)


class AutoEditWideLayoutTests(unittest.TestCase):
    def test_layout_overrides_are_persisted_and_bound(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        recording = root / "wide.mkv"
        recording.write_bytes(b"wide source")
        spec = dict(mode="single", visualPath=str(recording), audioPath=str(recording))
        parser = build_parser()
        cli = ["start", "--checkpoint", "unused.json", "--source", str(recording)]
        self.assertEqual(parser.parse_args(cli).layout, "auto")
        cases = (
            ("auto", WIDE, WIDE),
            ("auto", None, None),
            ("standard", WIDE, None),
            ("wide", None, WIDE),
            ("wide", WideRecordingLayout(3360, 1440, 2560, 2560, 650),
             WideRecordingLayout(3360, 1440, 2560, 2560, 650)),
        )
        with patch.object(bridge, "_probe", return_value=dict(width=3360, height=1440, duration_ms=3000)):
            for index, (choice, detected, expected) in enumerate(cases):
                with self.subTest(choice=choice, detected=detected):
                    args = parser.parse_args([*cli, "--layout", choice])
                    with patch.object(bridge, "analyze_wide_recording", return_value=detected) as analyze:
                        project = bridge._new_project(spec, "Wide", layout=args.layout)
                    self.assertEqual(analyze.call_count, 0 if choice == "standard" else 1)
                    checkpoint = root / f"checkpoint-{index}.json"
                    write_editorial_checkpoint(checkpoint, project)
                    source = load_editorial_checkpoint(checkpoint)["sources"][0]
                    expected_dict = expected.to_dict() if expected else None
                    self.assertEqual(source["wide_layout"], expected_dict)
                    workspace = root / f"workspace-{index}"
                    config, state = bridge._prepare(workspace, source, "Wide")
                    source_record = json.loads((workspace / "source.json").read_text(encoding="utf-8"))
                    config_record = json.loads((workspace / "configuration.json").read_text(encoding="utf-8"))
                    self.assertEqual(source_record["wide_layout"], expected_dict)
                    self.assertEqual(source_record["stages"]["source_probe"]["output"]["wide_layout"], expected_dict)
                    self.assertEqual(config_record["wide_layout"], expected_dict)
                    run_full.bind(workspace, config, state)
                    self.assertEqual(run_full.WIDE_LAYOUT, expected)
                    self.assertEqual(run_full.has_facecam(), expected is not None)
                    self.assertEqual(run_full.game_crop_filter(), "crop=2560:1440:0:0" if expected else "")
                    self.assertEqual(
                        run_full.face_crop_filter(), f"crop=800:{expected.facecam_bottom}:2560:0" if expected else "",
                    )

    def test_vocal_budget_cap_scales_with_duration(self):
        self.assertEqual(vocal_budget_cap(10 * 60_000), 2.0)
        self.assertEqual(vocal_budget_cap(30 * 60_000), 2.0)
        self.assertAlmostEqual(vocal_budget_cap(212 * 60_000), 14.1333333333)


@unittest.skipUnless(shutil.which("ffmpeg") and shutil.which("ffprobe"), "FFmpeg is required for wide media tests")
class AutoEditWideMediaTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.recording = self.root / "wide.mkv"
        self.enterContext(patch.dict(os.environ, {
            "FFMPEG_PATH": shutil.which("ffmpeg") or "ffmpeg",
            "FFPROBE_PATH": shutil.which("ffprobe") or "ffprobe",
        }))
        subprocess.run([
            "ffmpeg", "-v", "error", "-f", "lavfi", "-i",
            "color=black:s=3360x1440:r=60,drawbox=0:0:2560:1440:blue:t=fill,"
            "drawbox=2560:0:800:720:red:t=fill",
            "-f", "lavfi", "-i", "anullsrc=r=16000:cl=mono",
            "-t", "0.2", "-c:v", "ffv1", "-threads:v", "2", "-c:a", "pcm_s16le", str(self.recording),
        ], check=True, capture_output=True, timeout=30)
        spec = dict(mode="single", visualPath=str(self.recording), audioPath=str(self.recording))
        self.source = bridge._new_project(spec, "Wide")["sources"][0]
        self.layout = WideRecordingLayout(**self.source["wide_layout"])
        # Edge detection samples at reduced resolution, so allow one sample row.
        self.assertLessEqual(abs(self.layout.facecam_bottom - WIDE.facecam_bottom), 4)
        self.assertEqual((self.layout.source_width, self.layout.source_height), (3360, 1440))
        self.assertEqual((self.layout.gameplay_width, self.layout.facecam_left), (2560, 2560))

    def test_frames_and_native_dialogue_sample_the_gameplay_and_facecam_regions(self):
        config, state = bridge._prepare(self.root, self.source, "Wide")
        run_full.bind(self.root, config, state)
        game = run_full.frame(0)
        face = run_full.frame(0, role="face")
        facecam = run_full.frame(0, role="facecam")
        for item, expected_size, channel in (
            (game, (960, 540), 2), (face, (960, 864), 0), (facecam, (960, 864), 0),
        ):
            with Image.open(item["path"]) as image:
                self.assertEqual(image.width, expected_size[0])
                self.assertLessEqual(abs(image.height - expected_size[1]), 5 if channel == 0 else 0)
                self.assertGreater(image.getpixel((image.width - 10, image.height - 10))[channel], 230)
        region = (0.75, 0.0, 1.0, 0.25)
        crops = read_native_dialogue_crop(self.recording, region, 0, 0, 60, frame_bounds=(0, 0, 2560, 1440))
        self.assertEqual(len(crops), 1)
        self.assertEqual(crops[0].size, (640, 360))
        self.assertLess(abs(crops[0].getpixel((0, 0)) - crops[0].getpixel((639, 0))), 2)
        full_crop = read_native_dialogue_crop(self.recording, region, 0, 0, 60)[0]
        self.assertEqual(full_crop.size, (840, 360))
        self.assertGreater(full_crop.getpixel((839, 0)) - full_crop.getpixel((0, 0)), 30)

    def test_review_preserves_four_media_layers_through_crossfade_and_ktm_export(self):
        path = review_media.review(self.root, self.source, "wide", [(0, 50, "before"), (100, 150, "after")])
        text = add_scene_change(
            path.read_text(encoding="cp932"),
            review_media.CROSSFADE.read_text(encoding="cp932"),
            incoming_frame=4, duration_frames=2, media_layers=4,
        )
        write_exo(path, text)
        integrity = verify(path, paired=True)
        self.assertEqual((integrity["paired_segments"], integrity["media_references"]), (2, 1))
        exo = configparser.RawConfigParser()
        exo.read_string(text)
        self.assertEqual((exo["exedit"]["width"], exo["exedit"]["height"]), ("2560", "1440"))
        result = tomllib.loads(exo_to_ktm(text))
        gameplay, facecam = sorted(result["video"].values(), key=lambda row: row["layer"])[::2]
        self.assertEqual(gameplay["effects"][1]["tracks"], {"上": 0, "下": 0, "左": 0, "右": 800})
        self.assertEqual(
            facecam["effects"][1]["tracks"], {"上": 0, "下": 1440 - self.layout.facecam_bottom, "左": 2560, "右": 0},
        )
        draw = facecam["effects"][2]["tracks"]
        scale = draw["拡大率"] / 100
        self.assertAlmostEqual(self.layout.facecam_bottom * scale, 489.6, delta=0.1)
        self.assertAlmostEqual(draw["x"] + 400 * scale, 1280, delta=0.1)
        self.assertAlmostEqual(draw["y"] - self.layout.facecam_bottom * scale / 2, -720, delta=0.1)
        audio_by_layer = {row["layer"]: row["effects"][1] for row in result["audio"].values()}
        self.assertEqual(audio_by_layer[2], {"type": "playback"})
        self.assertEqual(audio_by_layer[4]["tracks"]["音量"], 0.0)
        transition, = result["シーンチェンジ"].values()
        self.assertEqual((transition["layer"], transition["start"], transition["duration"]), (5, "1/20s", "1/30s"))
        self.assertTrue(all(row["layer"] >= 6 for row in result["text"].values()))

        output = self.root / "wide-edit.exo"
        bridge._publish(self.root, dict(whole=dict(artifact=str(path), integrity=integrity), focused=[]), output,
                        paired=True)
        self.assertEqual(output.read_bytes(), path.read_bytes())
        self.assertEqual(tomllib.loads(output.with_suffix(".ktm").read_text(encoding="utf-8")), result)
