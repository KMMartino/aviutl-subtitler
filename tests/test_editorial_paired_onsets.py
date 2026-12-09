"""Paired motion bursts only offer source-owned, speech-safe endpoint pairs."""

from copy import deepcopy
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import Mock

from PIL import Image

from subtitler.auto_edit.join_assessment import paired_onset_candidates
from subtitler.auto_edit.semantic_handoffs import (
    material_motion_dimensions,
    reconcile_verdicts,
    seed_motion_repair_boundaries,
)
from subtitler.editorial_assembled_join_review import inspect


class PairedOnsetTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.still = self.root / "still.png"
        self.moving = self.root / "moving.png"
        image = Image.new("L", (160, 90), color=50)
        image.save(self.still)
        image.paste(115, (32, 18, 75, 76))
        image.save(self.moving)
        self.left = dict(start_ms=0, end_ms=2000, owner="0", treatment="keep", transition="hard")
        self.right = dict(start_ms=5000, end_ms=7000, owner="1", treatment="keep", transition="hard")
        self.packet = dict(motion_endpoint_ownership=dict(
            out_floor=0, in_ceiling=7000, lock_out=False, lock_in=False,
        ))
        self.images = {}
        for edge in (1250, 5000):
            for offset, path in enumerate([self.still, self.still, self.still, self.moving, self.still, self.moving]):
                self.images[edge + offset * 125] = path

    def frame(self, t, **kwargs):
        return dict(id=f"game-frame-{t}", source_ms=t, path=str(self.images.get(t, self.still)), retained=True)

    def detect(self):
        frames = [self.frame(t) for t in self.images]
        return paired_onset_candidates(frames, self.left, self.right, self.packet)

    def test_paired_bursts_offer_three_phase_offsets(self):
        onset = self.detect()
        self.assertEqual((onset["departure_onset_ms"], onset["arrival_onset_ms"]), (1625, 5375))
        self.assertEqual([(p["out_ms"], p["in_ms"]) for p in onset["pairs"]],
                         [(1625, 5250), (1750, 5375), (1875, 5500)])

    def test_guards_protect_the_entire_trim_not_just_candidate_boundary(self):
        for field in ("protected_audio", "voice_cut_envelopes", "protected_game_dialogue",
                      "optional_game_dialogue", "protected_visual_transitions"):
            with self.subTest(field=field):
                self.packet[field] = [dict(start_ms=5400, end_ms=5410)]
                self.assertEqual([p["in_ms"] for p in self.detect()["pairs"]], [5250, 5375])
                self.packet[field] = [dict(start_ms=5100, end_ms=5110)]
                self.assertIsNone(self.detect())
                self.packet.pop(field)

    def test_single_frame_flash_missing_sample_or_only_one_onset_cannot_trigger(self):
        original = self.images.copy()
        for changed in (
            {5500: self.moving, 5625: self.moving},
            {5375: self.still, 5500: self.still, 5625: self.still},
        ):
            with self.subTest(changed=changed):
                self.images = dict(original)
                self.images.update(changed)
                self.assertIsNone(self.detect())
        self.images = original
        self.images.pop(1375)
        self.assertIsNone(self.detect())

    def assembled(self, *, preferred="onset-pair-2", locked=True):
        owners = []
        for i, (section, scope) in enumerate(((self.left, (0, 2000)), (self.right, (2000, 7000)))):
            a, b = scope
            start = section["start_ms"]
            sections = [dict(start_ms=a, end_ms=start, treatment="remove")] if a < start else []
            sections.append(section)
            boundaries = [dict(id=f"edge-{t}", source_ms=t) for t in sorted({a, b, start})]
            packet = dict(
                source_id="source", scope_ms=[a, b], frames=[], boundaries=boundaries,
                treatment_route=dict(route="cutscene" if i == 0 and locked else "ordinary"),
            )
            owners.append((i, dict(sections=sections), packet))
        join = dict(id="assembled-0", left=self.left, right=self.right)

        def hosted(job, folder):
            row = json.loads(job["prompt"].rsplit("\n", 1)[-1])[0]
            finding = dict(
                join_id=row["join_id"], departure_phase="routine_transit", arrival_status="present",
                suggestion="hard", evidence_frame_ids=["game-frame-1875", "game-frame-2125"],
                cut_benefit=dict(decision="worthwhile"),
            )
            if "paired_onsets" in row:
                self.assertEqual(job["model"], "gpt-6-luna")
                self.assertIn("onset_comparison_ja", job["schema"]["properties"]["joins"]["items"]["required"])
                finding.update(preferred_onset_pair_id=preferred, onset_comparison_ja="移動の始まりを一度にする。")
            return dict(joins=[finding])

        run = SimpleNamespace(
            frame=self.frame, inspect=Mock(side_effect=hosted), save=Mock(), editorial_payload=lambda x: x,
            DURATION=7000,
        )
        inspect(run, owners, [join], self.root)
        return run, owners, join

    def test_assembled_luna_review_picks_from_legal_pairs_and_keeps_locked_departure(self):
        run, owners, join = self.assembled()
        run.inspect.assert_called_once()
        finding = join["assembled_motion_finding"]
        paired = finding["paired_onsets"]
        self.assertEqual(paired["preferred_pair"], dict(id="onset-pair-2", out_ms=2000, in_ms=5375))
        self.assertTrue(all(p["out_ms"] == 2000 for p in paired["pairs"]))
        relevant = [dict(join=join)]
        left_packet = deepcopy(owners[0][2])
        right_packet = deepcopy(owners[1][2])
        seed_motion_repair_boundaries(left_packet, 0, relevant)
        for _ in range(2):
            seed_motion_repair_boundaries(right_packet, 1, relevant)
        self.assertEqual(left_packet, owners[0][2])
        self.assertEqual([r["source_ms"] for r in right_packet["boundaries"]],
                         [2000, 5000, 5250, 5375, 5500, 7000])
        self.assertEqual(material_motion_dimensions(join), {"visual_arrival"})
        issue = dict(join_id=join["id"], out_ms=2000, in_ms=5000, category="join_quality",
                     defect_dimension="visual_arrival", severity="advisory")
        verdict = dict(issue, verdict="dismiss", contradictory_visual_frame_ms=[], visual_counterevidence_ja="")
        sustained = reconcile_verdicts([issue], [], [verdict], [join], [], run)
        self.assertEqual(sustained, [dict(issue, severity="blocking")])
        verdict.update(contradictory_visual_frame_ms=[5125], visual_counterevidence_ja="The avatar was already moving.")
        self.assertEqual(reconcile_verdicts([issue], [], [verdict], [join], [self.frame(5125)], run), [])

    def test_unflagged_join_gets_only_ordinary_review_and_no_repair(self):
        self.images.clear()
        run, _, join = self.assembled()
        run.inspect.assert_called_once()
        job = run.inspect.call_args.args[0]
        self.assertNotIn("preferred_onset_pair_id", job["schema"]["properties"]["joins"]["items"]["required"])
        self.assertNotIn("paired_onsets", join["assembled_motion_finding"])
        self.assertEqual(material_motion_dimensions(join), set())

    def test_luna_can_keep_actual_join_but_cannot_select_an_unknown_pair(self):
        _, _, join = self.assembled(preferred="current")
        self.assertIsNone(join["assembled_motion_finding"]["paired_onsets"]["preferred_pair"])
        self.assertEqual(material_motion_dimensions(join), set())
        with self.assertRaisesRegex(ValueError, "selected an endpoint pair owned by another join"):
            self.assembled(preferred="arbitrary")
