import unittest
from subtitler.game_dialogue_evidence import assert_game_dialogue_boundary, sampled_dialogue_guards, project_dialogue_guards, editorial_dialogue_guards


class GameDialogueEvidenceTests(unittest.TestCase):
    def test_native_step_tightens_start_and_end_outward(self):
        from PIL import Image, ImageDraw
        from subtitler.game_dialogue_evidence import refine_dialogue_display_edges, stationary_subtitle_predicate

        blank = Image.new('L', (80, 24), 20)
        text = blank.copy()
        draw = ImageDraw.Draw(text)
        for x in range(20, 60, 5):
            draw.rectangle((x, 8, x+1, 14), fill=220)
        guard = dict(start_ms=1000, end_ms=2500, open_start=False, open_end=False)
        result = refine_dialogue_display_edges(guard, (1500, 2000),
            read_frames=lambda lo, hi: [text if 79 <= i < 133 else blank for i in range(lo, hi+1)],
            same_subtitle=stationary_subtitle_predicate)
        self.assertEqual((result['start_ms'], result['end_ms']), (1316, 2217))
        self.assertEqual(result['coarse_display_ms'], [1000, 2500])
        self.assertFalse(result['voice_alignment_verified'])
        self.assertEqual(guard['start_ms'], 1000)

        shifted = blank.copy()
        shifted.paste(text.crop((20, 8, 60, 15)), (24, 8))
        for invalid, description in (
            (lambda i: shifted if i == 78 else text if 79 <= i < 133 else blank, 'moving or replacement text'),
            (lambda i: text if i == 68 or 79 <= i < 133 else blank, 'nonmonotone'),
            (lambda i: shifted if i == 60 else text if 79 <= i < 133 else blank, 'replacement in outside anchor'),
        ):
            with self.subTest(description=description):
                actual = refine_dialogue_display_edges(guard, (1500, 2000),
                    read_frames=lambda lo, hi: [invalid(i) for i in range(lo, hi+1)],
                    same_subtitle=stationary_subtitle_predicate)
                self.assertEqual(actual, guard)
        self.assertEqual(refine_dialogue_display_edges(guard, (1500, 2000),
            read_frames=lambda lo, hi: [], same_subtitle=stationary_subtitle_predicate), guard)

    def test_native_step_tolerates_moving_background_outside_subtitle_strokes(self):
        from PIL import Image, ImageDraw
        from subtitler.game_dialogue_evidence import refine_dialogue_display_edges, stationary_subtitle_predicate

        def make_frame(idx: int, *, show_text: bool):
            img = Image.new('L', (120, 40), 25 + (idx * 3) % 45)
            draw = ImageDraw.Draw(img)
            # Moving bright scenery band away from the subtitle strokes
            draw.rectangle(((idx * 4) % 90, 0, ((idx * 4) % 90) + 20, 6), fill=160)
            if show_text:
                # Dark subtitle backing + white glyphs
                draw.rectangle((18, 16, 102, 30), fill=20)
                for x in range(24, 96, 6):
                    draw.rectangle((x, 19, x + 2, 27), fill=235)
            return img

        guard = dict(start_ms=1000, end_ms=2500, open_start=False, open_end=False)
        result = refine_dialogue_display_edges(
            guard, (1500, 2000),
            read_frames=lambda lo, hi: [make_frame(i, show_text=79 <= i < 133) for i in range(lo, hi + 1)],
            same_subtitle=stationary_subtitle_predicate,
        )
        self.assertEqual((result['start_ms'], result['end_ms']), (1316, 2217))
        self.assertEqual(result['timing_basis'], 'native_subtitle_display_step')

    def test_review_does_not_display_padding_of_outside_dialogue(self):
        guard=dict(id='g',start_ms=900,end_ms=2000,evidence_frame_ids=['caption'])
        frames=[dict(id='caption',source_ms=1200)]
        self.assertEqual(project_dialogue_guards([guard],frames,(0,1000)),[])
        self.assertEqual(project_dialogue_guards([guard],frames,(1000,1600))[0]['display_end_ms'],1600)
        self.assertEqual(guard['start_ms'],900)

    def test_story_uncertainty_protected_and_bark_optional(self):
        guards=[dict(id=x,evidence_frame_ids=[x]) for x in ['a','b','c']]
        choices=[dict(guard_id=x,relevance=k,evidence_frame_ids=[x],reason_ja='context') for x,k in zip(['a','b','c'],['story_dialogue','generic_combat_bark','uncertain'])]
        protected,optional=editorial_dialogue_guards(guards,choices)
        self.assertEqual([g['id'] for g in protected],['a','c'])
        self.assertEqual([g['id'] for g in optional],['b'])
        choices[1]['evidence_frame_ids']=['a']
        with self.assertRaises(ValueError):
            editorial_dialogue_guards(guards,choices)
    def guards(self, roles):
        return sampled_dialogue_guards([dict(source_ms=i*1000,frame_id=f'f{i}',text_role=role)
            for i,role in enumerate(roles)],source_id='source',source_digest='a'*64)

    def test_dense_dialogue_keeps_whole_display_and_item_notifications_are_not_speech(self):
        rows=self.guards(['none','character_dialogue','character_dialogue','item_notification','other_interface'])
        self.assertEqual(len(rows),1)
        self.assertEqual((rows[0]['start_ms'],rows[0]['end_ms']),(0,3000))
        with self.assertRaisesRegex(ValueError,'character dialogue'):
            assert_game_dialogue_boundary(1500,rows)
        assert_game_dialogue_boundary(3000,rows)

    def test_sparse_samples_never_invent_long_dialogue_extent(self):
        rows=sampled_dialogue_guards([dict(source_ms=0,frame_id='a',text_role='none'),
            dict(source_ms=30000,frame_id='b',text_role='character_dialogue'),
            dict(source_ms=60000,frame_id='c',text_role='none')],source_id='source',source_digest='a'*64)
        self.assertEqual((rows[0]['start_ms'],rows[0]['end_ms']),(30000,30000))
        self.assertTrue(rows[0]['open_start'])
        self.assertTrue(rows[0]['open_end'])
        with self.assertRaises(ValueError):
            assert_game_dialogue_boundary(30000,rows)

    def test_open_dialogue_end_is_not_a_safe_scope_endpoint(self):
        rows=self.guards(['none','character_dialogue','character_dialogue'])
        with self.assertRaises(ValueError):
            assert_game_dialogue_boundary(2000,rows)
