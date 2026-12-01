"""Every assembled cross-owner splice reaches source review and binds final output."""

from copy import deepcopy
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import Mock

from subtitler.editorial_assembled_join_review import (
    apply_cross_owner_transitions,
    assert_review_current,
    cross_owner_packet,
    inspect,
    selection_binding,
)


class AssembledJoinTests(unittest.TestCase):
    def owners(self):
        rows = []
        for i, (a, b, spans) in enumerate(
            [
                (0, 100, [(0, 80, "keep"), (80, 100, "remove")]),
                (100, 200, [(100, 130, "remove"), (130, 200, "keep")]),
                (200, 300, [(200, 300, "keep")]),
            ]
        ):
            packet = dict(
                source_id="s",
                scope_ms=[a, b],
                boundaries=[dict(id="reused-local-id", source_ms=a), dict(id="end", source_ms=b)],
                frames=[],
                semantic_speech=[],
                protected_audio=[],
            )
            rows.append((i, dict(sections=[dict(start_ms=x, end_ms=y, treatment=t, transition='hard',
                duration_frames=0, end_id=f'end-{y}', evidence_ids=[]) for x, y, t in spans]), packet))
        return rows

    def join(self, owners):
        return dict(
            id="join-0",
            left=dict(owners[0][1]["sections"][0], owner="0"),
            right=dict(owners[1][1]["sections"][1], owner="1"),
        )

    def test_actual_gap_preserves_contiguous_followthrough_and_namespaces_boundaries(self):
        owners = self.owners()
        packet, plan = cross_owner_packet(owners, self.join(owners))
        self.assertEqual(packet["scope_ms"], [0, 300])
        self.assertEqual(plan["sections"][1]["end_ms"], 300)
        ids = [b["id"] for b in packet["boundaries"]]
        self.assertEqual(len(ids), len(set(ids)))
        self.assertIn(80, [b["source_ms"] for b in packet["boundaries"]])
        self.assertEqual(owners[1][1]["sections"][1]["end_ms"], 200)

    def test_cross_owner_join_cannot_slice_optional_dialogue(self):
        owners = self.owners()
        guard = dict(start_ms=70, end_ms=95, open_start=False, open_end=False)
        for _, _, packet in owners:
            packet['optional_game_dialogue'] = [guard]
        join = self.join(owners)
        packet, _ = cross_owner_packet(owners, join)
        self.assertEqual(packet['optional_game_dialogue'], [guard])
        assess = Mock()
        with self.assertRaisesRegex(ValueError, 'splits sampled character dialogue'):
            inspect(SimpleNamespace(), owners, [join], Path('review'), assess=assess)
        assess.assert_not_called()

    def test_different_source_cannot_enter_same_join(self):
        owners = self.owners()
        owners[1][2]["source_id"] = "other"
        with self.assertRaisesRegex(ValueError, "mixes sources"):
            cross_owner_packet(owners, self.join(owners))

    def test_only_cross_owner_gaps_get_additional_source_review(self):
        owners = self.owners()
        gap = self.join(owners)
        continuous = dict(id="continuous", left=dict(end_ms=200, owner="1"), right=dict(start_ms=200, owner="2"))
        local = deepcopy(gap)
        local["id"] = "local"
        local["right"]["owner"] = "0"
        calls = []
        saved = []

        def assess(run, plan, packet, folder, **kwargs):
            calls.append((plan, packet))
            return [dict(out_ms=80, in_ms=130, departure_phase="routine_transit")]

        run = SimpleNamespace(save=lambda p, x: saved.append(x))
        inspect(run, owners, [gap, continuous, local], Path("review"), assess=assess)
        self.assertEqual(len(calls), 1)
        self.assertEqual(gap["assembled_motion_finding"]["out_ms"], 80)
        self.assertEqual(gap["assembled_motion_finding"]["export_review"]["source_frames"], [4, 8])
        self.assertEqual(gap["assembled_motion_finding"]["export_review"]["source_windows_ms"], [[0, 80], [130, 300]])
        self.assertEqual(set(saved[0]["findings"]), {"join-0"})

    def test_incomplete_motion_coverage_cannot_be_saved(self):
        owners = self.owners()
        run = SimpleNamespace(save=lambda *args: self.fail("invalid coverage saved"))
        with self.assertRaisesRegex(ValueError, "missed the actual"):
            inspect(run, owners, [self.join(owners)], Path("review"), assess=Mock(return_value=[]))

    def test_binding_changes_when_retained_followthrough_changes(self):
        owners = self.owners()
        before = selection_binding(owners)
        owners[-1][1]["sections"][0]["end_ms"] = 290
        self.assertNotEqual(before, selection_binding(owners))

    def test_export_rejects_a_stale_assembled_review(self):
        from tempfile import TemporaryDirectory

        with TemporaryDirectory() as directory:
            root = Path(directory)
            p = root / "local/000/validated.json"
            p.parent.mkdir(parents=True)
            p.touch()
            owner = self.owners()[0]

            def load(path):
                if path.name == "packet.json":
                    return owner[2]
                if path.name == "validated.json":
                    return owner[1]
                return dict(selection_binding="stale")

            with self.assertRaisesRegex(ValueError, "final selected sequence"):
                assert_review_current(SimpleNamespace(ROOT=root, load=load))

    def test_export_requires_current_review_contract_even_for_same_selection(self):
        from tempfile import TemporaryDirectory
        from subtitler.editorial_review_context import REVIEW_VERSION

        with TemporaryDirectory() as directory:
            root = Path(directory)
            path = root / 'local/000/validated.json'
            path.parent.mkdir(parents=True)
            path.touch()
            owner = self.owners()[0]
            report = dict(selection_binding=selection_binding([owner]))

            def load(path):
                return owner[2] if path.name == 'packet.json' else owner[1] if path.name == 'validated.json' else report

            run = SimpleNamespace(ROOT=root, load=load)
            with self.assertRaises(ValueError):
                assert_review_current(run)
            report['review_contract_version'] = REVIEW_VERSION
            assert_review_current(run)

    def test_assembled_motion_stamps_actual_join_id_and_reuses_cache(self):
        import json
        from tempfile import TemporaryDirectory

        owners = self.owners()
        gap = self.join(owners)
        gap["id"] = "join-5"
        gap["join_key"] = "0:1:80:130"
        calls = []

        def assess(run, plan, packet, folder, **kwargs):
            calls.append(folder.name)
            return [dict(join_id="join-0", out_ms=80, in_ms=130, suggestion="crossfade")]

        with TemporaryDirectory() as directory:
            root = Path(directory)
            cache = root / "cache"
            run = SimpleNamespace(
                save=lambda p, x: (p.parent.mkdir(parents=True, exist_ok=True), p.write_text(json.dumps(x))),
                load=lambda p: json.loads(p.read_text()),
            )
            with self.assertRaisesRegex(ValueError, "requires the assessor's version"):
                inspect(run, owners, [gap], root / "round-0", assess=assess, cache_root=cache)
            self.assertEqual(calls, [])
            inspect(run, owners, [gap], root / "round-0", assess=assess, assessment_version=23, cache_root=cache)
            self.assertEqual(gap["assembled_motion_finding"]["join_id"], "join-5")
            self.assertEqual(gap["assembled_motion_finding"]["join_key"], "0:1:80:130")
            # A shifted ordinal can reuse the assessment for the same splice.
            gap2 = self.join(owners)
            gap2["id"] = "join-4"
            gap2["join_key"] = "0:1:80:130"
            inspect(run, owners, [gap2], root / "round-1", assess=assess, assessment_version=23, cache_root=cache)
            self.assertEqual(len(calls), 1)
            self.assertEqual(gap2["assembled_motion_finding"]["join_id"], "join-4")
            inspect(run, owners, [gap2], root / "round-2", assess=assess, assessment_version=24, cache_root=cache)
            self.assertEqual(len(calls), 2)

    def test_apply_cross_owner_transitions_compiles_eligible_crossfades_only(self):
        owners = [
            (0, dict(sections=[dict(start_ms=0, end_ms=2000, treatment="keep", transition="hard", relation="cut")]), dict(source_id="s", scope_ms=[0, 3000])),
            (1, dict(sections=[dict(start_ms=4000, end_ms=8000, treatment="keep", transition="hard", relation="cut")]), dict(source_id="s", scope_ms=[3000, 8000])),
            (2, dict(sections=[dict(start_ms=9000, end_ms=9400, treatment="keep", transition="hard", relation="cut")]), dict(source_id="s", scope_ms=[8000, 10000])),
        ]
        long_join = dict(
            id="join-0",
            join_key="0:1:2000:4000",
            left=dict(owners[0][1]["sections"][0], owner="0"),
            right=dict(owners[1][1]["sections"][0], owner="1"),
            assembled_motion_finding=dict(out_ms=2000, in_ms=4000, suggestion="crossfade", arrival_status='present'),
        )
        short_join = dict(
            id="join-1",
            join_key="1:2:8000:9000",
            left=dict(owners[1][1]["sections"][0], owner="1"),
            right=dict(owners[2][1]["sections"][0], owner="2"),
            assembled_motion_finding=dict(out_ms=8000, in_ms=9000, suggestion="crossfade", arrival_status='present'),
        )
        updated, applied = apply_cross_owner_transitions(owners, [long_join, short_join])
        self.assertEqual(list(updated.keys()), [1])
        self.assertEqual(updated[1]["sections"][0]["transition"], "crossfade")
        self.assertEqual(updated[1]["sections"][0]["duration_frames"], 30)
        self.assertEqual(len(applied), 1)
        self.assertEqual(applied[0]["join_id"], "join-0")
        owners[1][2]["treatment_route"] = dict(route="cutscene")
        self.assertEqual(apply_cross_owner_transitions(owners, [long_join, short_join]), ({}, []))

    def test_cross_owner_packet_preserves_incoming_entry_context_audits(self):
        owners = self.owners()
        owners[1][1]["sections"][1]["start_id"] = "b-in"
        owners[1][1]["entry_context_audits"] = [
            dict(start_id="b-in", entry_value=dict(mode="essential_establishing", event_frame_id="f-ev", reason="setup"))
        ]
        owners[1][2]["frames"] = [dict(id="f-ev", source_ms=160, path="160.jpg")]
        gap = self.join(owners)
        packet, plan = cross_owner_packet(owners, gap)
        self.assertEqual(len(plan.get("entry_context_audits", [])), 1)
        self.assertEqual(plan["entry_context_audits"][0]["start_id"], "b-in")
        self.assertIn("f-ev", [f["id"] for f in packet["frames"]])
