from pathlib import Path
import tempfile
import tomllib
import unittest

from subtitler.exo import encode_text_for_exo, generate_exo_audio_object, generate_exo_video_object
from subtitler.ktm import MAX_OBJECTS, convert_exo_file_to_ktm, convert_exo_file_to_kup, exo_to_ktm, exo_to_kup
from subtitler.models import ExoMediaSegment


class KtmTests(unittest.TestCase):
    def test_single_mode_media_preserves_group_and_defaults(self):
        segment = ExoMediaSegment(1, 120, 241, 7)
        path = r"H:\Game Clips\RE9\footage.mkv"
        name = 'Chapter 1 "開幕"\nTake 2'
        exo = "\n".join((
            "[exedit]",
            generate_exo_video_object(0, segment, path),
            generate_exo_audio_object(1, segment, path),
        ))

        result = tomllib.loads(exo_to_ktm(exo, name=name))

        self.assertEqual(set(result), {"format", "name", "video", "audio"})
        self.assertEqual(result["format"], "ktm/1")
        self.assertEqual(result["name"], name)
        self.assertEqual(result["video"]["o0001"], {
            "layer": 1, "start": "0s", "duration": "2s", "group": "g7",
            "effects": [
                {
                    "type": "video",
                    "file": path,
                    "tracks": {"再生位置": 241},
                    "settings": {"frames": 360, "rate": 60, "scale": 1},
                },
                {"type": "draw"},
            ],
        })
        self.assertEqual(result["audio"]["o0002"], {
            "layer": 2, "start": "0s", "duration": "2s", "group": "g7",
            "effects": [
                {"type": "audio", "file": path, "tracks": {"再生位置": 0.0}, "checks": {"動画ファイルと連携": 1}},
                {"type": "playback"},
            ],
        })
        self.assertIs(type(result["audio"]["o0002"]["effects"][0]["tracks"]["再生位置"]), float)

    def test_paired_mode_preserves_crop_draw_speed_and_unlinked_audio(self):
        segment = ExoMediaSegment(31, 60, 171, 2)
        game = r"C:\Game\main.mkv"
        camera = r"C:\Game\facecam.mkv"
        overlay = generate_exo_video_object(
            2, segment, camera, layer=3, scale_percent=45.5, x_position=625.5, y_position=-200.0,
            crop=(2, 4, 32, 64),
        ).replace("再生速度=100.0", "再生速度=125.0").replace("Z=0.0", "Z=3.5").replace("透明度=0.0", "透明度=12.5")
        exo = "\n".join((
            "[exedit]\nrate=60\nscale=1",
            generate_exo_video_object(0, segment, game),
            generate_exo_audio_object(1, segment, game, volume=0.0),
            overlay,
            generate_exo_audio_object(3, segment, camera, layer=4, volume=76.5, source_start_seconds=2.75),
        ))

        result = tomllib.loads(exo_to_ktm(exo))
        objects = {**result["video"], **result["audio"]}
        self.assertEqual(len(objects), 4)
        self.assertEqual([objects[key]["layer"] for key in sorted(objects)], [1, 2, 3, 4])
        for obj in objects.values():
            self.assertEqual((obj["start"], obj["duration"], obj["group"]), ("1/2s", "1/2s", "g2"))
        self.assertEqual(result["video"]["o0003"]["effects"], [
            {
                "type": "video",
                "file": camera,
                "tracks": {"再生位置": 171, "再生速度": 125.0},
                "settings": {"frames": 208, "rate": 60, "scale": 1},
            },
            {
                "type": "クリッピング",
                "tracks": {"上": 2, "下": 4, "左": 32, "右": 64},
                "checks": {"中心の位置を変更": 1},
            },
            {"type": "draw", "tracks": {
                "x": 625.5, "y": -200.0, "z": 3.5, "拡大率": 45.5, "透明度": 12.5,
            }},
        ])
        self.assertEqual(result["audio"]["o0002"]["effects"][0], {
            "type": "audio",
            "file": game,
            "tracks": {"再生位置": 0.0},
            "checks": {"動画ファイルと連携": 1},
        })
        self.assertEqual(result["audio"]["o0002"]["effects"][1], {"type": "playback", "tracks": {"音量": 0.0}})
        self.assertEqual(result["audio"]["o0004"]["effects"], [
            {"type": "audio", "file": camera, "tracks": {"再生位置": 2.75}, "checks": {"動画ファイルと連携": 0}},
            {"type": "playback", "tracks": {"音量": 76.5}},
        ])

    def test_text_decodes_utf16le_and_preserves_font_color_and_draw(self):
        content = '日本語の字幕 🎮\r\n引用" と \\'
        exo = f"""[exedit]
[7]
start=11
end=11
layer=100
group=7
[7.11]
_name=標準描画
X=-2.5
Y=0.0
透明度=20
[7.0]
_name=テキスト
サイズ=48
font=ＭＳ ゴシック
color=12aBcF
text={encode_text_for_exo(content)}
[7.1]
_name=縁取り
"""
        result = tomllib.loads(exo_to_ktm(exo))
        self.assertEqual(result["text"]["o0001"], {
            "layer": 100, "start": "1/6s", "duration": "1/60s",
            "effects": [
                {"type": "text", "content": content, "tracks": {"サイズ": 48},
                 "settings": {"font": "ＭＳ ゴシック", "color": "#12aBcF"}},
                {"type": "draw", "tracks": {"x": -2.5, "透明度": 20.0}},
            ],
        })

    def test_scene_change_preserves_explicit_zero_and_supplies_defaults(self):
        exo = """[exedit]
[2]
start=31
end=34
layer=3
[2.0]
_name=シーンチェンジ
type=1
調整=0.00
[3]
start=61
end=64
layer=3
[3.0]
_name=シーンチェンジ
"""
        ktm = exo_to_ktm(exo)
        self.assertIn('["シーンチェンジ".o0001]', ktm)
        transitions = tomllib.loads(ktm)["シーンチェンジ"]
        self.assertEqual(transitions, {
            "o0001": {
                "layer": 3, "start": "1/2s", "duration": "1/15s",
                "effects": [{"type": "シーンチェンジ", "settings": {"type": 1}, "tracks": {"調整": 0.0}}],
            },
            "o0002": {
                "layer": 3, "start": "1s", "duration": "1/15s",
                "effects": [{"type": "シーンチェンジ", "settings": {"type": 0}, "tracks": {"調整": 28.0}}],
            },
        })

    def test_timing_uses_inclusive_frames_and_exact_exo_rate_and_scale(self):
        for header, start, end, expected in (
            ("rate=60\nscale=1", 1, 96854, ("0s", "48427/30s")),
            ("rate=30000\nscale=1001", 31, 90, ("1001/1000s", "1001/500s")),
        ):
            with self.subTest(header=header):
                source = generate_exo_video_object(0, ExoMediaSegment(start, end, 1, 0), "source.mkv")
                obj = tomllib.loads(exo_to_ktm(f"[exedit]\n{header}\n{source}"))["video"]["o0001"]
                self.assertEqual((obj["start"], obj["duration"]), expected)
                self.assertNotIn("group", obj)

    def test_file_output_uses_utf8_lf_and_escapes_windows_paths(self):
        path = r"\\server\share\日本語\100%=take;2.mkv"
        source = generate_exo_video_object(0, ExoMediaSegment(1, 1, 1, 0), path)
        with tempfile.TemporaryDirectory() as directory:
            exo = Path(directory) / "source.exo"
            exo.write_bytes(("[exedit]\r\n" + source).encode("cp932"))
            ktm = convert_exo_file_to_ktm(exo)
            self.assertEqual(ktm, exo.with_suffix(".ktm"))
            explicit = Path(directory) / "export" / "custom.ktm"
            self.assertEqual(convert_exo_file_to_ktm(exo, explicit, name="日本語"), explicit)
            self.assertEqual(tomllib.loads(explicit.read_text(encoding="utf-8"))["name"], "日本語")
            data = ktm.read_bytes()
        self.assertFalse(data.startswith(b"\xef\xbb\xbf"))
        self.assertNotIn(b"\r", data)
        text = data.decode("utf-8")
        self.assertIn('file = "' + path.replace("\\", "\\\\") + '"', text)
        self.assertEqual(tomllib.loads(text)["video"]["o0001"]["effects"][0]["file"], path)

    def test_object_count_limit(self):
        transition = "[{0}]\nstart=1\nend=1\nlayer=1\n[{0}.0]\n_name=シーンチェンジ\n"
        maximum = "[exedit]\n" + "".join(transition.format(index) for index in range(MAX_OBJECTS))
        self.assertEqual(len(tomllib.loads(exo_to_ktm(maximum))["シーンチェンジ"]), MAX_OBJECTS)
        with self.assertRaisesRegex(ValueError, "15000 objects"):
            exo_to_ktm(maximum + transition.format(MAX_OBJECTS))
        with self.assertRaisesRegex(ValueError, "between 1 and 15000 objects"):
            exo_to_ktm("[exedit]")

    def test_output_effect_stack_is_bounded_by_supported_effects(self):
        video = generate_exo_video_object(0, ExoMediaSegment(1, 1, 1, 0), "source.mkv", crop=(1, 0, 0, 0))
        extra_filters = "".join(f"\n[0.{index}]\n_name=縁取り" for index in range(3, 15))
        obj = tomllib.loads(exo_to_ktm("[exedit]\n" + video + extra_filters))["video"]["o0001"]
        self.assertEqual([effect["type"] for effect in obj["effects"]], ["video", "クリッピング", "draw"])

    def test_rejects_invalid_layers_durations_rates_and_primary_effects(self):
        source = generate_exo_video_object(0, ExoMediaSegment(1, 1, 1, 0), "source.mkv")
        for exo, message in (
            (source.replace("layer=1", "layer=0"), "layer must be in"),
            (source.replace("layer=1", "layer=101"), "layer must be in"),
            (source.replace("end=1", "end=0"), "duration must be positive"),
            (source.replace("start=1", "start=0"), "start must be at least 1"),
            ("rate=0\n" + source, "rate and scale must be positive"),
            ("scale=-1\n" + source, "rate and scale must be positive"),
            (source.replace("動画ファイル", "画像ファイル"), "Unsupported EXO object type"),
        ):
            with self.subTest(message=message), self.assertRaisesRegex(ValueError, message):
                exo_to_ktm("[exedit]\n" + exo)

    def test_invalid_conversion_leaves_existing_destination_intact(self):
        with tempfile.TemporaryDirectory() as directory:
            exo = Path(directory) / "source.exo"
            exo.write_bytes(b"[exedit]")
            ktm = exo.with_suffix(".ktm")
            ktm.write_bytes(b"existing export")
            with self.assertRaises(ValueError):
                convert_exo_file_to_ktm(exo)
            self.assertEqual(ktm.read_bytes(), b"existing export")


class KupTests(unittest.TestCase):
    header = "[exedit]\nwidth=2560\nheight=1440\nrate=30000\nscale=1001\naudio_rate=48000\n"

    def test_project_metadata_and_wide_layout_effects(self):
        segment = ExoMediaSegment(31, 60, 171, 2)
        path = r"H:\Game Clips\日本語\wide.mkv"
        transition = """[4]
start=61
end=64
layer=5
[4.0]
_name=シーンチェンジ
type=0
調整=0.00
"""
        exo = "\n".join((
            self.header,
            generate_exo_video_object(0, segment, path, crop=(0, 0, 0, 1920)),
            generate_exo_audio_object(1, segment, path),
            generate_exo_video_object(2, segment, path, layer=3, crop=(0, 743, 2560, 0),
                                      scale_percent=70.24, x_position=999, y_position=-475.2),
            generate_exo_audio_object(3, segment, path, layer=4, volume=0.0, source_start_seconds=2.75),
            transition,
        ))
        name = 'Wide "日本語"\ncut'
        document = tomllib.loads(exo_to_kup(exo, name=name))
        self.assertEqual(document["format"], "kup/1")
        self.assertEqual(document["project"], {
            "size": [2560, 1440], "fps": [30000, 1001], "audio_rate": 48000, "name": name,
        })
        media = {**document["video"], **document["audio"]}
        self.assertEqual([media[key]["layer"] for key in sorted(media)], [1, 2, 3, 4])
        for obj in media.values():
            self.assertEqual((obj["start"], obj["duration"], obj["group"]), (30, 30, "g2"))
        self.assertEqual(media["o0003"]["effects"], [
            {
                "type": "video",
                "file": path,
                "tracks": {"再生位置": 171},
                "settings": {"frames": 200, "rate": 30000, "scale": 1001},
            },
            {
                "type": "クリッピング",
                "tracks": {"上": 0, "下": 743, "左": 2560, "右": 0},
                "checks": {"中心の位置を変更": 1},
            },
            {"type": "draw", "tracks": {"x": 999.0, "y": -475.2, "z": 0.0, "拡大率": 70.24, "透明度": 0.0}},
        ])
        self.assertEqual(media["o0001"]["effects"][1]["tracks"]["右"], 1920)
        self.assertEqual(media["o0002"]["effects"][0], {
            "type": "audio",
            "file": path,
            "tracks": {"再生位置": 0.0},
            "checks": {"動画ファイルと連携": 1},
        })
        self.assertEqual(media["o0004"]["effects"], [
            {"type": "audio", "file": path, "tracks": {"再生位置": 2.75}, "checks": {"動画ファイルと連携": 0}},
            {"type": "playback", "tracks": {"音量": 0.0}},
        ])
        self.assertEqual(document["シーンチェンジ"]["o0005"], {
            "start": 60,
            "duration": 4,
            "layer": 5,
            "effects": [{"type": "シーンチェンジ", "settings": {"type": 0}, "tracks": {"調整": 0.0}}],
        })

    def test_file_output_preserves_unicode_and_validates_before_replacement(self):
        path = r"\\server\share\日本語\100%=take;2.mkv"
        media = generate_exo_video_object(0, ExoMediaSegment(1, 1, 1, 0), path)
        content = '日本語 🎮\r\n引用"'
        subtitle = f"""[1]
start=1
end=1
layer=100
[1.0]
_name=テキスト
サイズ=48
font=ＭＳ ゴシック
text={encode_text_for_exo(content)}
"""
        with tempfile.TemporaryDirectory() as directory:
            exo = Path(directory) / "source.exo"
            exo.write_bytes((self.header + media + "\n" + subtitle).replace("\n", "\r\n").encode("cp932"))
            kup = convert_exo_file_to_kup(exo)
            self.assertEqual(kup, exo.with_suffix(".kup"))
            explicit = Path(directory) / "export" / "custom.kup"
            self.assertEqual(convert_exo_file_to_kup(exo, explicit, name="日本語"), explicit)
            self.assertEqual(tomllib.loads(explicit.read_text(encoding="utf-8"))["project"]["name"], "日本語")
            data = kup.read_bytes()
            self.assertTrue(data.startswith(b'format = "kup/1"\n'))
            self.assertNotIn(b"\r", data)
            result = tomllib.loads(data.decode("utf-8"))
            self.assertNotIn("name", result["project"])
            self.assertEqual(result["video"]["o0001"]["effects"][0]["file"], path)
            text = result["text"]["o0002"]
            self.assertEqual((text["start"], text["duration"], text["layer"]), (0, 1, 100))
            self.assertEqual(text["effects"][0]["content"], content)
            exo.write_bytes(self.header.replace("audio_rate=48000", "audio_rate=44100").encode("cp932"))
            with self.assertRaisesRegex(ValueError, "audio_rate must be 48000"):
                convert_exo_file_to_kup(exo)
            self.assertEqual(kup.read_bytes(), data)

    def test_accepts_empty_project_and_last_frame(self):
        self.assertEqual(set(tomllib.loads(exo_to_kup(self.header))), {"format", "project"})
        source = generate_exo_video_object(0, ExoMediaSegment(10_368_000, 10_368_000, 1, 0), "source.mkv")
        video = tomllib.loads(exo_to_kup(self.header + source))["video"]["o0001"]
        self.assertEqual((video["start"], video["duration"]), (10_367_999, 1))

    def test_rejects_invalid_project_settings_and_frame_bounds(self):
        source = generate_exo_video_object(0, ExoMediaSegment(1, 1, 1, 0), "source.mkv")
        valid = self.header + source
        for original, replacement, message in (
            ("width=2560", "width=0", "project size"),
            ("height=1440", "height=32768", "project size"),
            ("rate=30000", "rate=240241", "project fps"),
            ("scale=1001", "scale=10001", "project fps"),
            ("rate=30000", "rate=1000", "project fps"),
            ("rate=30000", "rate=300000", "project fps"),
            ("audio_rate=48000\n", "", "requires integer EXO"),
            ("end=1", "end=10368001", "frame range"),
            ("end=1", "end=0", "duration must be positive"),
            ("start=1", "start=0", "start must be at least 1"),
            ("layer=1", "layer=101", "layer must be in"),
        ):
            with self.subTest(replacement=replacement), self.assertRaisesRegex(ValueError, message):
                exo_to_kup(valid.replace(original, replacement, 1))

    def test_rejects_more_than_15000_objects(self):
        transition = "[{0}]\nstart=1\nend=1\nlayer=1\n[{0}.0]\n_name=シーンチェンジ\n"
        exo = self.header + "".join(transition.format(index) for index in range(MAX_OBJECTS))
        self.assertEqual(len(tomllib.loads(exo_to_kup(exo))["シーンチェンジ"]), MAX_OBJECTS)
        with self.assertRaisesRegex(ValueError, "at most 15000 objects"):
            exo_to_kup(exo + transition.format(MAX_OBJECTS))


if __name__ == "__main__":
    unittest.main()
