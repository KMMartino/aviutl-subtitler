import unittest
from subtitler.editorial_cut_benefit import adjudicate_join_findings, refinement_points, compile_join_transitions, join_review_issues


class BoundaryRefinementTests(unittest.TestCase):
    def packet(self):
        return dict(scope_ms=[0,10000],export_rate=60,
                    boundaries=[dict(source_ms=t) for t in [0,3500,7000,10000]],
                    voice_cut_envelopes=[dict(start_ms=1000,end_ms=2000)],
                    protected_game_dialogue=[dict(start_ms=1500,end_ms=2500)])

    def test_dialogue_end_is_added_without_splitting_overlapping_voice(self):
        self.assertEqual(refinement_points(self.packet()),[2500])

    def test_overlapping_transition_defers_candidate_until_its_end(self):
        packet=self.packet()
        packet['protected_visual_transitions']=[dict(start_ms=2400,end_ms=3000)]
        self.assertEqual(refinement_points(packet),[3000])

    def test_existing_or_nearby_points_need_no_refinement(self):
        packet=self.packet()
        packet['boundaries'].append(dict(source_ms=2600))
        self.assertEqual(refinement_points(packet),[])

    def test_refinement_is_bounded_and_rounds_outside_guard(self):
        packet=self.packet()
        packet['protected_game_dialogue']=[dict(start_ms=1500,end_ms=2500.5)]
        result=refinement_points(packet,maximum=1)
        self.assertEqual(len(result),1)
        self.assertGreater(result[0],2500.5)


class JoinTransitionCompilerTests(unittest.TestCase):
    def test_final_benefit_requires_a_reasoned_comparison_for_shortened_saving(self):
        from subtitler.editorial_cut_benefit import worthwhile
        finding = dict(out_ms=10500, in_ms=18750, suggestion='hard')
        for comparison in (None, 'worthwhile', {}, dict(decision='worthwhile', reason_ja=' '),
                           dict(decision='needs_editor', reason_ja='追加確認')):
            self.assertFalse(worthwhile(dict(finding, cut_benefit=comparison)))
        self.assertTrue(worthwhile(dict(finding, cut_benefit=dict(decision='worthwhile', reason_ja='反復を省略'))))

    def test_model_selected_fade_preserves_source_selection_and_original_plan(self):
        plan=dict(sections=[dict(start_ms=0,end_ms=1000,treatment='keep',relation='continuous',transition='hard',duration_frames=0),
                            dict(start_ms=1000,end_ms=3000,treatment='remove'),
                            dict(start_ms=3000,end_ms=5000,treatment='keep',relation='scene_change',transition='hard',duration_frames=0)])
        findings=[dict(out_ms=1000,in_ms=3000,suggestion='crossfade')]
        result=compile_join_transitions(plan,findings)
        self.assertEqual(result['sections'][2]['transition'],'crossfade')
        self.assertEqual(result['sections'][2]['duration_frames'],30)
        self.assertEqual(plan['sections'][2]['transition'],'hard')
        self.assertEqual([(s['start_ms'],s['end_ms']) for s in result['sections']],[(0,1000),(1000,3000),(3000,5000)])
        plan['sections'][2]['relation']='motion_match'
        self.assertEqual(compile_join_transitions(plan,findings),plan)


class CombinedJoinReviewTests(unittest.TestCase):
    def test_reviewer_hints_are_nullable_advice_and_historical_judgments_still_work(self):
        from subtitler.editorial_cut_benefit import join_judgment_schema

        schema = join_judgment_schema()
        fields = ('suggested_out_boundary_id', 'suggested_in_boundary_id')
        for field in fields:
            self.assertEqual(schema['properties'][field]['anyOf'], [{'type': 'string'}, {'type': 'null'}])
        finding = dict(out_ms=1000, in_ms=3000, suggestion='hard')
        judgment = dict(out_ms=1000, in_ms=3000, decision='accept', reason_ja='有効なカット')
        self.assertEqual(adjudicate_join_findings([finding], [judgment]), [])
        self.assertEqual(adjudicate_join_findings([finding], [dict(judgment, **dict.fromkeys(fields))]), [])

    def test_editor_may_accept_a_legitimate_cut_despite_visual_advice(self):
        findings = [dict(out_ms=1000, in_ms=3000, suggestion='reconsider_endpoints')]
        judgments = [dict(out_ms=1000, in_ms=3000, decision='accept', reason_ja='Routine travel; useful speech begins immediately.',
                          source_observation_status='agrees', source_observation_ja='Walking is still underway.',
                          retained_value_ja='Distinctive spoken joke and its trigger survive.',
                          omission_comparison_ja='Omitting the episode would lose the joke; its walking tail is shortened.')]
        self.assertEqual(adjudicate_join_findings(findings, judgments), [])
        judgments[0].update(decision='repair', reason_ja='Physical pickup retained but use omitted.')
        self.assertEqual(len(adjudicate_join_findings(findings, judgments)), 1)

    def test_uncertain_motion_does_not_veto_a_reasoned_editorial_acceptance(self):
        findings = [dict(out_ms=1000, in_ms=2000, suggestion='reconsider_endpoints',
                         departure_phase='uncertain', arrival_status='present')]
        judgments = [dict(out_ms=1000, in_ms=2000, decision='accept',
                          reason_ja='The retained setup resolves across this legible omission.')]
        self.assertEqual(adjudicate_join_findings(findings, judgments), [])

    def test_judgment_cannot_ignore_or_reassign_a_source_join(self):
        findings = [dict(out_ms=1000, in_ms=3000)]
        valid = dict(out_ms=1000, in_ms=3000, decision='accept', reason_ja='A complete thought leads to a new action.')
        for judgments in [[], [valid, valid], [dict(valid, in_ms=4000)], [dict(valid, reason_ja='')]]:
            with self.assertRaises(ValueError):
                adjudicate_join_findings(findings, judgments)

    def test_fractional_frame_boundary_uses_schema_precision_for_review(self):
        findings = [dict(out_ms=2224933.3333333335, in_ms=2298000)]
        judgment = dict(out_ms=2224933, in_ms=2298000, decision='accept', reason_ja='The action has resolved.')
        self.assertEqual(adjudicate_join_findings(findings, [judgment]), [])
        with self.assertRaises(ValueError):
            adjudicate_join_findings(findings, [dict(judgment, out_ms=2224934)])

    def test_unresolved_visual_review_cannot_be_lost_to_empty_semantic_review(self):
        plan=dict(sections=[dict(start_ms=0,end_ms=1000,treatment='keep'),dict(start_ms=3000,end_ms=5000,treatment='keep',transition='hard')])
        finding=dict(out_ms=1000,in_ms=3000,suggestion='reconsider_endpoints',motion_ja='incompatible movement',reason_ja='no anchor')
        self.assertEqual(len(join_review_issues(plan,[finding])),1)
        plan['sections'][1]['transition']='crossfade'
        self.assertEqual(len(join_review_issues(plan,[finding])),1)
        plan['sections'][1].update(start_ms=3200,transition='hard')
        self.assertEqual(join_review_issues(plan,[finding]),[])

    def test_deterministic_arrival_black_lead_cannot_be_rubber_stamped(self):
        findings = [dict(
            out_ms=2224933.3333333335, in_ms=2298000,
            arrival_status='absent', suggestion='reconsider_endpoints',
            arrival_black_lead=dict(
                authority='deterministic_measurement',
                dark_lead_ms=4066.667, first_non_black_ms=2302066.667,
                suggested_boundary_ids=['refined-edge-2302634', 'b-0049'],
            ),
        )]
        judgments = [dict(out_ms=2224933, in_ms=2298000, decision='accept',
                          reason_ja='再挑戦の攻防が後に続くので許容する。')]
        issues = adjudicate_join_findings(findings, judgments)
        self.assertEqual(len(issues), 1)
        self.assertEqual(issues[0]['category'], 'transition')
        self.assertIn('refined-edge-2302634', issues[0]['description_ja'])

    def test_contradicted_motion_continuity_audit_cannot_be_accepted_silently(self):
        plan = dict(
            sections=[
                dict(start_id='b-0000', end_id='b-0004', start_ms=2173500, end_ms=2187500, treatment='keep'),
                dict(start_id='b-0004', end_id='b-0007', start_ms=2187500, end_ms=2198000, treatment='remove'),
                dict(start_id='b-0007', end_id='b-0010', start_ms=2198000, end_ms=2224900, treatment='keep'),
            ],
            entry_context_audits=[
                dict(start_id='b-0007', entry_value=dict(mode='motion_continuity', event_frame_id='f', reason='x')),
            ],
        )
        findings = [dict(
            out_ms=2187500, in_ms=2198000,
            visual_relation='same_scene_mismatch', arrival_status='absent',
            departure_phase='uncertain', suggestion='reconsider_endpoints',
        )]
        judgments = [dict(out_ms=2187500, in_ms=2198000, decision='accept',
                          reason_ja='監査の動作連続は不適切だが、12フレームのクロスフェードで許容する。')]
        issues = adjudicate_join_findings(findings, judgments, plan=plan)
        self.assertEqual(len(issues), 1)
        self.assertIn('motion_continuity', issues[0]['description_ja'])
        # Also blocks contradicted motion_continuity even when arrival is present/crossfade
        findings[0].update(arrival_status='present', suggestion='crossfade')
        self.assertEqual(len(adjudicate_join_findings(findings, judgments, plan=plan)), 1)
        # Switching to a non-motion entry mode (e.g. active_buildup) preserves editorial discretion
        plan['entry_context_audits'][0]['entry_value']['mode'] = 'active_buildup'
        self.assertEqual(adjudicate_join_findings(findings, judgments, plan=plan), [])

    def test_join_judgment_schema_passes_hosted_inspection(self):
        from subtitler.editorial_cut_benefit import join_judgment_schema
        from subtitler.hosted_inspection import _check_schema, _validate

        schema = join_judgment_schema()
        _check_schema(schema)
        sample = dict(
            out_ms=1000, in_ms=2000, decision='repair', reason_ja='境界を前倒しする。',
            suggested_out_boundary_id=None, suggested_in_boundary_id='b-01',
        )
        self.assertTrue(_validate(sample, schema))

    def test_compile_join_transitions_supports_dip_to_black_and_near_miss_motion_match(self):
        from subtitler.editorial_native_transition import NATIVE_TRANSITION_TYPES, add_scene_change

        plan = dict(sections=[
            dict(start_ms=0, end_ms=2000, treatment='keep', relation='start', transition='hard', duration_frames=0),
            dict(start_ms=4000, end_ms=6000, treatment='keep', relation='motion_match', transition='hard', duration_frames=0),
            dict(start_ms=9000, end_ms=12000, treatment='keep', relation='after_cut', transition='hard', duration_frames=0),
        ])
        findings = [
            dict(out_ms=2000, in_ms=4000, visual_relation='same_scene_mismatch', suggestion='crossfade'),
            dict(out_ms=6000, in_ms=9000, visual_relation='distinct_scene', suggestion='dip_to_black'),
        ]
        compiled = compile_join_transitions(plan, findings, fade_frames=30)
        self.assertEqual(compiled['sections'][1]['transition'], 'crossfade')
        self.assertEqual(compiled['sections'][1]['relation'], 'after_cut')
        self.assertEqual(compiled['sections'][1]['duration_frames'], 30)
        self.assertEqual(compiled['sections'][2]['transition'], 'dip_to_black')
        self.assertEqual(compiled['sections'][2]['duration_frames'], 30)
        self.assertEqual(NATIVE_TRANSITION_TYPES, {'crossfade': 0, 'dip_to_black': 14})

        # Verify add_scene_change writes type=14 cleanly for dip_to_black
        sample_exo = '[0]\nstart=1\nend=60\nlayer=1\n[0.0]\n_name=動画ファイル\n[1]\nstart=1\nend=60\nlayer=2\n[1.0]\n_name=音声ファイル\n[2]\nstart=61\nend=120\nlayer=1\n[2.0]\n_name=動画ファイル\n[3]\nstart=61\nend=120\nlayer=2\n[3.0]\n_name=音声ファイル\n'
        ref = '[9]\nstart=1\nend=30\nlayer=3\n[9.0]\n_name=シーンチェンジ\n調整=0.00\ntype=0\n'
        out = add_scene_change(sample_exo, ref, incoming_frame=61, duration_frames=30, media_layers=2, transition_type=14)
        self.assertIn('type=14', out)
