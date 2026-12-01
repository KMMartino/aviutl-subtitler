import unittest
from subtitler.editorial_entry_pacing import validate_entry_pacing


class EntryPacingTests(unittest.TestCase):
    def setUp(self):
        self.plan = {"sections": [
            {"treatment": "keep", "start_id": "opening", "start_ms": 0, "end_ms": 1000},
            {"treatment": "remove", "start_id": "removed", "start_ms": 1000, "end_ms": 2000},
            {"treatment": "keep", "start_id": "cut", "start_ms": 2000, "end_ms": 4000},
            {"treatment": "narrate", "start_id": "summary", "start_ms": 4000, "end_ms": 8000},
            {"treatment": "keep", "start_id": "return", "start_ms": 8000, "end_ms": 15000},
        ]}
        self.packet = {"frames": [
            {"id": "opening-frame", "source_ms": 0},
            {"id": "cut-frame", "source_ms": 2200},
            {"id": "return-frame", "source_ms": 8200},
        ]}

    def audit(self, start_id):
        return {"start_id": start_id, "entry_value": {
            "event_frame_id": f"{start_id}-frame", "mode": "punctual_event",
            "reason": "Source shows the action beginning.",
        }}

    def test_narration_exit_and_opening_audits_are_valid_optional_entries(self):
        for entries in [("cut",), ("cut", "return"), ("opening", "cut", "return")]:
            with self.subTest(entries=entries):
                validate_entry_pacing([self.audit(s) for s in entries], self.plan, self.packet)

    def test_optional_entries_do_not_replace_required_cut_audit(self):
        with self.assertRaisesRegex(ValueError, "Missing.*cut"):
            validate_entry_pacing([self.audit("return")], self.plan, self.packet)

    def test_omitted_left_neighbor_requires_opening_audit_as_well_as_internal_audit(self):
        packet = dict(self.packet, neighbor_omissions={"left_neighbor_omitted": True})
        with self.assertRaisesRegex(ValueError, "Missing.*opening"):
            validate_entry_pacing([self.audit("cut")], self.plan, packet)
        validate_entry_pacing([self.audit("opening"), self.audit("cut")], self.plan, packet)

    def test_continuous_seams_and_fixed_openings_are_exempt(self):
        plan = {"sections": self.plan["sections"][:1]}
        for flags, contract in [
            ({"left_neighbor_omitted": None}, {}),
            ({"left_neighbor_omitted": False, "right_neighbor_omitted": True}, {}),
            ({"left_neighbor_omitted": True}, {"treatment_route": {"route": "cutscene"}}),
            ({"left_neighbor_omitted": True}, {"keep_whole": "continuous"}),
        ]:
            with self.subTest(flags=flags, contract=contract):
                validate_entry_pacing([], plan, dict(self.packet, neighbor_omissions=flags, **contract))
        with self.assertRaisesRegex(ValueError, "Missing.*opening"):
            validate_entry_pacing([self.audit("cut")], self.plan,
                                  dict(self.packet, neighbor_omissions={"left_neighbor_omitted": True},
                                       keep_whole="overridden by a split selection"))

    def test_duplicate_cut_or_optional_audit_is_rejected(self):
        for duplicate in ["cut", "return"]:
            with self.subTest(duplicate=duplicate), self.assertRaisesRegex(ValueError, "Duplicate"):
                validate_entry_pacing(
                    [self.audit(s) for s in ["cut", "return", duplicate]], self.plan, self.packet,
                )

    def test_removed_narrated_and_unknown_targets_are_rejected(self):
        for target in ["removed", "summary", "unknown"]:
            with self.subTest(target=target), self.assertRaisesRegex(ValueError, "must name a keep section"):
                validate_entry_pacing([self.audit("cut"), self.audit(target)], self.plan, self.packet)

    def test_optional_narration_exit_receives_event_timing_checks(self):
        for stamp, mode in [(7999, "active_buildup"), (15000, "active_buildup"),
                            (10000, "punctual_event"), (13500, "essential_establishing")]:
            with self.subTest(stamp=stamp, mode=mode), self.assertRaises(ValueError):
                self.packet["frames"][-1]["source_ms"] = stamp
                audit = self.audit("return")
                audit["entry_value"]["mode"] = mode
                validate_entry_pacing([self.audit("cut"), audit], self.plan, self.packet)

    def test_optional_narration_exit_needs_real_event_and_purpose(self):
        for key, value in [("event_frame_id", "missing"), ("reason", " "), ("mode", "unknown")]:
            with self.subTest(key=key), self.assertRaises(ValueError):
                audit = self.audit("return")
                audit["entry_value"][key] = value
                validate_entry_pacing([self.audit("cut"), audit], self.plan, self.packet)

    def check(self, stamp, mode="punctual_event"):
        packet = {"frames": [{"id": "event", "source_ms": stamp}]}
        plan = {"sections": [{"treatment": "remove"}, {"treatment": "keep", "start_id": "entry", "start_ms": 1000, "end_ms": 15000}]}
        audits = [{"start_id": "entry", "entry_value": {"event_frame_id": "event", "mode": mode, "reason": "Source shows the action beginning."}}]
        validate_entry_pacing(audits, plan, packet)

    def test_silent_entry_does_not_excuse_waiting_for_a_late_action(self):
        with self.assertRaises(ValueError):
            self.check(8000)
        with self.assertRaises(ValueError):
            self.check(8000, "essential_establishing")

    def test_entry_purposes_use_their_own_timing(self):
        for mode, valid, invalid in [
            ("punctual_event", 1400, 1450),
            ("motion_continuity", 1400, 1450),
            ("essential_establishing", 6000, 6050),
        ]:
            with self.subTest(mode=mode):
                self.check(valid, mode)
                with self.assertRaises(ValueError):
                    self.check(invalid, mode)
        self.check(4000, "active_buildup")
        self.check(8000, "active_buildup")

    def test_active_buildup_requires_three_seconds_before_payoff(self):
        for stamp in (1625, 3999):
            with self.subTest(stamp=stamp), self.assertRaisesRegex(ValueError, "at least 3000ms"):
                self.check(stamp, "active_buildup")

    def test_future_unretained_event_is_not_entry_evidence(self):
        with self.assertRaises(ValueError):
            self.check(16000, "active_buildup")
