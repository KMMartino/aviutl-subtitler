import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
import urllib.error

from subtitler.analysis_decisions import accepted_answers, classify, subtitle_questions, subtitle_edge_checks
from subtitler.errors import SubtitlerError
from subtitler.model_request_budget import ModelRequestBudget


class AnalysisDecisionsTests(unittest.TestCase):
    def test_openai_decisions_requires_explicit_api_transport(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            with (
                patch('subtitler.analysis_decisions.load_env_file') as load_env,
                patch('subtitler.analysis_decisions.require_api_key') as require_key,
                patch('subtitler.analysis_decisions.inspect_decisions') as request,
            ):
                for transport, message in ((None, 'requires explicit API transport'),
                                           ('codex_cli', 'unavailable through Codex CLI')):
                    with self.subTest(transport=transport), self.assertRaisesRegex(SubtitlerError, message):
                        classify(root / 'request', [], [], 'context', repo=root,
                                 budget=ModelRequestBudget(), transport=transport)
                load_env.assert_not_called()
                require_key.assert_not_called()
                request.assert_not_called()

    def test_crop_negatives_at_dialogue_edges_require_full_frame_confirmation(self):
        rows=[dict(frame_id=f'f{i}',text_role=role) for i,role in enumerate([
            'none','none','character_dialogue','character_dialogue','none','none'])]
        self.assertEqual(subtitle_edge_checks(rows),['f1','f4'])
        self.assertEqual(subtitle_edge_checks([dict(frame_id='empty',text_role='none')]),[])

    def test_ambiguity_and_refusal_are_not_negative_evidence(self):
        result=accepted_answers([
            dict(type='predicate',name='yes',probability=.99),
            dict(type='predicate',name='no',probability=.01),
            dict(type='predicate',name='ambiguous',probability=.54),
            dict(type='refusal',name='refused'),
            dict(type='choice',name='bark',confidence=.96,choice='generic_combat_bark'),
            dict(type='choice',name='unclear',confidence=.5,choice='generic_combat_bark')])
        self.assertEqual(result,dict(yes=True,no=False,bark='generic_combat_bark'))

    def test_cached_answers_are_bound_to_actual_image_bytes(self):
        with tempfile.TemporaryDirectory() as temporary:
            root=Path(temporary)
            image=root/'image.jpg'
            image.write_bytes(b'preserved-image')
            frames=[dict(id='native-17',source_ms=17,path=str(image))]
            questions=subtitle_questions(frames)
            response=dict(answers=[dict(type='predicate',name='native-17',probability=.99)],usage=dict(input_tokens=100))
            budget=ModelRequestBudget()
            with patch('subtitler.analysis_decisions.load_env_file'), patch('subtitler.analysis_decisions.require_api_key',return_value='test-secret'), \
                    patch('subtitler.analysis_decisions.inspect_decisions',return_value=response) as call:
                self.assertEqual(classify(root/'request',frames,questions,'context',repo=root,budget=budget,
                                          transport='api'),response)
                classify(root/'request',frames,questions,'context',repo=root,budget=budget,transport='api')
                moved=root/'relocated.jpg'
                moved.write_bytes(image.read_bytes())
                classify(root/'request',[dict(frames[0],path=str(moved))],questions,'context',repo=root,
                         budget=budget,transport='api')
                call.assert_called_once()
                self.assertEqual(budget.snapshot()['peak'],1)
                self.assertNotIn('test-secret',(root/'request/request.json').read_text(encoding='utf-8'))
                image.write_bytes(b'different-source')
                with self.assertRaisesRegex(ValueError,'ownership changed'):
                    classify(root/'request',frames,questions,'context',repo=root,budget=budget,transport='api')

    def test_authentication_failure_pauses_without_retry_or_cached_answer(self):
        with tempfile.TemporaryDirectory() as temporary:
            root=Path(temporary)
            frames=[]
            questions=[dict(type='predicate',name='test',instructions='test')]
            error=urllib.error.HTTPError('https://api.openai.com',401,'Unauthorized',{},None)
            with patch('subtitler.analysis_decisions.load_env_file'), patch('subtitler.analysis_decisions.require_api_key',return_value='secret'), \
                    patch('subtitler.analysis_decisions.inspect_decisions',side_effect=error) as call:
                with self.assertRaisesRegex(RuntimeError,'PAUSE'):
                    classify(root/'request',frames,questions,'context',repo=root,budget=ModelRequestBudget(),
                             transport='api')
                call.assert_called_once()
                self.assertFalse((root/'request/result.json').exists())
                self.assertEqual(json.loads((root/'request/attempts.json').read_text())[0]['http_status'],401)
