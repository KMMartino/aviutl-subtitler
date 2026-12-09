"""Continuous source coverage and nested selects in the canonical Auto-Edit EXO."""
import configparser
from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
import time
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from subtitler.auto_edit import review_media, run_full
from subtitler.editorial_boundary_compile import project_export
from subtitler.exo import time_to_frame
from subtitler.models import ExoMarker
from subtitler.narration_outline import VERSION, build_outline_request, resolve_outline


class NarrationExportTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))

        def section(start, end, treatment, *facts):
            return dict(start_ms=start, end_ms=end, start_id=f"b-{start}", end_id=f"b-{end}",
                        treatment=treatment, transition="hard", duration_frames=0, facts=list(facts),
                        narration_purpose="行動を説明" if treatment == "narrate" else "")

        def fact(anchor, *witnesses):
            return dict(anchor_frame_id=f"frame-{anchor}", evidence_ids=[f"frame-{t}" for t in witnesses],
                        statement="映像で確認")

        self.frames = {f"frame-{t}": t for t in (3000, 3500, 4000, 4500, 6500, 7000)}
        self.sections = [
            section(0, 1000, "keep"), section(1000, 2000, "remove"),
            section(2000, 5000, "narrate", fact(3500, 3000, 4000, 4500)),
            section(5000, 6000, "remove"),
            section(6000, 9000, "narrate", fact(6500, 7000)),
            section(9000, 10000, "remove"),
        ]
        run = SimpleNamespace(editorial_payload=lambda payload: payload)
        self.job, self.lookup = build_outline_request(run, self.sections, dict(semantic_speech=[]),
                                                      dict(thoughts=[]), frame_times=self.frames)
        ids = {ms: key for key, ms in self.lookup.items()}
        self.outline = dict(sequence_contract_version=VERSION, passages=[
            dict(start_id=ids[2000], end_id=ids[9000], title_ja="選択肢", end_reason_ja="結果を確認", points=[
                dict(text_ja="選択の前半", supports=[
                    dict(start_id=ids[3000], end_id=ids[4500], fact_ids=["fact-2-0"])]),
                dict(text_ja="選択の後半", supports=[
                    dict(start_id=ids[4000], end_id=ids[7000], fact_ids=["fact-4-0"])]),
            ]),
        ])
        self.plan = dict(sections=self.sections)

    def packet(self):
        parents = resolve_outline(deepcopy(self.outline), self.sections, self.lookup, frame_times=self.frames)
        return dict(source_id="source", scope_ms=[0, 10000], protected_audio=[], narration_consolidations=parents,
                    frames=[dict(id=identity, source_ms=ms) for identity, ms in self.frames.items()])

    def test_outline_support_preserves_full_source_range_including_removed_internal_gap(self):
        packet = self.packet()
        clips, joins = project_export([(0, self.plan, packet)])
        self.assertEqual([join.edges for join in joins], [(1000, 2000)])
        narration = clips[1]
        self.assertEqual((narration.section["start_ms"], narration.section["end_ms"]), (2000, 9000))
        self.assertEqual((narration.first_source_frame, narration.last_source_frame), (121, 540))
        self.assertEqual((narration.first_output_frame, narration.last_output_frame), (61, 480))
        self.assertEqual(len(narration.section["facts"]), 2)
        self.assertEqual(self.sections[3]["treatment"], "remove")
        parent, = packet["narration_consolidations"]
        self.assertEqual([(point["supports"][0]["start_ms"], point["supports"][0]["end_ms"])
                          for point in parent["points"]], [(3000, 4500), (4000, 7000)])
        self.assertIn("recommended keeps", self.job["prompt"])

    def test_outline_rejects_select_without_a_cited_visual_inside_its_range(self):
        support = self.outline["passages"][0]["points"][1]["supports"][0]
        support["end_id"] = next(key for key, ms in self.lookup.items() if ms == 6500)
        with self.assertRaisesRegex(ValueError, "does not contain cited source evidence"):
            self.packet()

    def test_projection_rejects_unowned_footage_between_narrated_sections(self):
        packet = self.packet()
        plan = dict(sections=self.sections[:3] + self.sections[4:])
        with self.assertRaisesRegex(ValueError, "continuous planned source coverage"):
            project_export([(0, plan, packet)])

    def test_canonical_exo_keeps_paired_media_and_full_overlapping_select_ranges(self):
        game = self.root / "game.mkv"
        face = self.root / "face.mkv"
        game.touch()
        face.touch()
        review_media.save(self.root / "source.json", dict(
            source_id="source", media_mode="paired", visual_path=str(game), audio_path=str(face),
            width=1920, height=1080, audio_width=1920, audio_height=1080, frame_rate=60))
        review_media.save(self.root / "local/000/packet.json", self.packet())
        review_media.save(self.root / "structure/validated.json", dict(units=[
            dict(kind="cutscene", fixed_passage=dict(visual_start_ms=250, visual_end_ms=750,
                                                    visual_confirmation=dict(exit_status="provisional"))),
        ]))
        with patch.multiple(run_full, create=True, ROOT=self.root, DURATION=10000, START=time.monotonic(),
                            BUDGET=Mock(), has_facecam=Mock(return_value=True)):
            run_full.BUDGET.snapshot.return_value = {}
            result = run_full.export([self.plan], dict(protected_audio=[]))
        self.assertEqual(result["integrity"]["paired_segments"], 2)
        self.assertEqual((result["cuts"], result["narrations"], result["output_seconds"]), (1, 1, 8))
        exo = configparser.RawConfigParser()
        exo.read_string(Path(result["artifact"]).read_text(encoding="cp932"))
        marker_objects = {}
        for identity in exo.sections():
            if identity.endswith(".0") and "text" in exo[identity]:
                label = bytes.fromhex(exo[identity]["text"]).decode("utf-16-le").split("\0", 1)[0]
                row = exo[identity[:-2]]
                marker_objects[label.split("：", 1)[0]] = tuple(int(row[key]) for key in ("start", "end", "layer"))
        broad = marker_objects["ナレーション1"]
        first, later = marker_objects["要点1.1"], marker_objects["要点1.2"]
        self.assertEqual(broad[:2], (61, 480))
        self.assertEqual(first[:2], (121, 210))
        self.assertEqual(later[:2], (181, 360))
        self.assertEqual(len({broad[2], first[2], later[2]}), 3)
        self.assertTrue(all(layer > 4 for layer in (broad[2], first[2], later[2])))
        self.assertEqual(marker_objects["カットシーン検出（終了未確認）"][:2], (16, 45))

    def test_adjacent_selects_share_one_layer_with_exact_frame_boundaries(self):
        markers = [ExoMarker(120 / 60, 121 / 60, "first"),
                   ExoMarker(121 / 60, 123 / 60, "next")]
        layer, = review_media.nested_marker_layers(markers)
        self.assertEqual([(time_to_frame(m.start_time, 60), time_to_frame(m.end_time, 60) - 1)
                          for m in layer], [(121, 121), (122, 123)])

    def test_selects_at_the_same_start_keep_both_labels_and_durations(self):
        short = ExoMarker(2, 3, "short")
        long = ExoMarker(2, 4, "long")
        self.assertEqual(review_media.nested_marker_layers([long, short]), [[short], [long]])

    def test_resolve_outline_rejects_narration_absorbing_locked_cutscene(self):
        sections = [
            dict(start_ms=0, end_ms=1000, treatment="narrate", facts=[
                dict(id="fact-1", source_start_ms=100, source_end_ms=900, evidence_frame_ids=["f1"]),
            ]),
            dict(start_ms=1000, end_ms=2000, treatment="keep", facts=[]),
            dict(start_ms=2000, end_ms=3000, treatment="narrate", facts=[]),
        ]
        lookup = {"b0": 0, "b1": 1000, "b2": 2000, "b3": 3000}
        value = dict(passages=[dict(
            start_id="b0", end_id="b3", title_ja="要点", end_reason_ja="終了",
            points=[dict(text_ja="説明", supports=[dict(start_id="b0", end_id="b1", fact_ids=["fact-1"])])],
        )])
        with self.assertRaisesRegex(ValueError, "locked cutscene"):
            resolve_outline(value, sections, lookup, frame_times={"f1": 500}, locked_cutscenes=[(1000, 2000)])
