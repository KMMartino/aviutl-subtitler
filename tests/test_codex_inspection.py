import json
import os
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from subtitler.codex_inspection import (
    CodexInspectionError, CodexInspectionProvider, parse_codex_events, subscription_environment, conversation_turn_usage,
    INSTRUCTION_PROFILE, inference_home, inspection_prompt)


SCHEMA = {'type': 'object', 'properties': {'answer': {'type': 'integer'}},
          'required': ['answer'], 'additionalProperties': False}


def stream(*, message='{"answer": 7}', tail=None):
    return '\n'.join(json.dumps(row) for row in [
        {'type': 'thread.started', 'thread_id': 'fixture'},
        {'type': 'turn.started'},
        {'type': 'item.completed', 'item': {'type': 'agent_message', 'text': message}},
        tail or {'type': 'turn.completed', 'usage': {'input_tokens': 100, 'output_tokens': 30}}])


class CodexInspectionTests(unittest.TestCase):
    def setUp(self):
        home = self.enterContext(tempfile.TemporaryDirectory())
        self.enterContext(patch.dict(os.environ, {'CODEX_SUBUTL_HOME': home}))

    def test_inference_home_defaults_and_accepts_portable_override(self):
        expected = Path(os.environ['CODEX_SUBUTL_HOME']).resolve()
        self.assertEqual(inference_home(), expected)
        self.assertEqual(subscription_environment()['CODEX_HOME'], str(expected))
        with patch.dict(os.environ, {'CODEX_SUBUTL_HOME': '', 'CODEX_HOME': 'interactive'}):
            self.assertEqual(inference_home(), Path.home() / '.codex-subutl')

    def test_opt_in_ordinals_preserve_references_and_attachment_order(self):
        names = ['a'*32+'.jpg', 'game-frame-1673250.png', 'b'*64+'.webp',
                 'c'*32+'.png', 'd'*64+'.jpg', 'frame-000000012345.jpeg', 'e'*64+'.png']
        paths = [Path('frames')/name for name in names]
        prompt = f'Compare {names[2]} with frame {paths[3].stem.upper()}.'
        schema = {'properties': {'choice': {'enum': [paths[4].stem]}}}
        def labels(rendered):
            return rendered.split('\n\n')[-1].splitlines()
        self.assertEqual(labels(inspection_prompt(prompt, paths, schema=schema)),
                         [f'Image {i}: {name}' for i, name in enumerate(names, 1)])
        expected = ['img-01', *names[1:6], 'img-07']
        self.assertEqual(labels(inspection_prompt(prompt, paths, schema=schema, compact_image_labels=True)),
                         [f'Image {i}: {name}' for i, name in enumerate(expected, 1)])

    def test_terra_supports_none_and_medium_without_changing_other_profiles(self):
        with tempfile.TemporaryDirectory() as temp:
            exe=Path(temp)/'codex.exe'
            exe.touch()
            provider=CodexInspectionProvider(Path(temp)/'requests',executable=exe)
            for effort in ('none','medium'):
                with self.subTest(effort=effort), patch('subtitler.codex_inspection.subprocess.run',side_effect=[
                    subprocess.CompletedProcess([],0,'Logged in using ChatGPT',''),
                    subprocess.CompletedProcess([],0,stream(),'')]) as invoke:
                    provider.inspect(operation='terra',model='gpt-6.1-terra',reasoning_effort=effort,
                                     prompt='evidence',schema=SCHEMA)
                    self.assertIn(f'model_reasoning_effort="{effort}"',invoke.call_args.args[0])
                    self.assertIn('model_providers.openai_https.supports_websockets=false',invoke.call_args.args[0])
                    self.assertIn('model_providers.openai_https.requires_openai_auth=true',invoke.call_args.args[0])
                    self.assertIn('model_provider="openai_https"',invoke.call_args.args[0])
                    self.assertIn('-m',invoke.call_args.args[0])
                    self.assertIn('evidence',invoke.call_args.kwargs['input'])
            with self.assertRaisesRegex(CodexInspectionError,'Reasoning profile'):
                provider.inspect(operation='unchanged',model='gpt-6.1-sol',reasoning_effort='none',
                                 prompt='evidence',schema=SCHEMA)

    def test_optional_evidence_transport_allows_six_turns_but_blocks_seventh(self):
        with tempfile.TemporaryDirectory() as temp:
            exe=Path(temp)/'codex.exe'
            exe.touch()
            provider=CodexInspectionProvider(Path(temp)/'requests',executable=exe,
                conversation=True,max_conversation_turns=6)
            output=stream().replace('fixture','a069e786-15ea-4a0f-9ab8-aed6569ccf38')
            def execute(command,**kwargs):
                return subprocess.CompletedProcess(command,0,
                    'Logged in using ChatGPT' if command[-2:]==['login','status'] else output,'')
            with patch('subtitler.codex_inspection.subprocess.run',side_effect=execute) as run:
                for turn in range(6):
                    provider.inspect(operation=f'turn-{turn}',model='gpt-6.1-sol',prompt='evidence',schema=SCHEMA)
                count=run.call_count
                with self.assertRaises(CodexInspectionError):
                    provider.inspect(operation='seventh',model='gpt-6.1-sol',prompt='extra',schema=SCHEMA)
                self.assertEqual(run.call_count,count)

    def test_deep_diagnostics_keep_cli_working_directory_short(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            exe = root / 'codex.exe'
            exe.touch()
            diagnostics = root / ('nested-' + 'x' * 95) / 'requests'
            provider = CodexInspectionProvider(diagnostics, executable=exe)
            with patch('subtitler.codex_inspection.subprocess.run', side_effect=[
                    subprocess.CompletedProcess([], 0, 'Logged in using ChatGPT', ''),
                    subprocess.CompletedProcess([], 0, stream(), '')]) as run:
                provider.inspect(operation='long-operation-name-' * 4, model='gpt-6.1-sol', prompt='test', schema=SCHEMA)
                cwd = run.call_args.kwargs['cwd'].resolve()
                self.assertLessEqual(len(str(cwd)), max(230, len(str(diagnostics.resolve())) + 32))
                self.assertLess(len(str(cwd)), len(str(diagnostics.resolve())) + len('long-operation-name-' * 4))
                record = json.loads(next(diagnostics.glob('*/request.json')).read_text(encoding='utf8'))
                self.assertEqual(record['operation'], 'long-operation-name-' * 4)

    def test_conversation_rejects_schema_or_reasoning_change_before_another_request(self):
        with tempfile.TemporaryDirectory() as temp:
            exe = Path(temp) / 'codex.exe'
            exe.touch()
            provider = CodexInspectionProvider(Path(temp) / 'requests', executable=exe, conversation=True)
            session = 'a069e786-15ea-4a0f-9ab8-aed6569ccf38'
            with patch('subtitler.codex_inspection.subprocess.run', side_effect=[
                    subprocess.CompletedProcess([], 0, 'Logged in using ChatGPT', ''),
                    subprocess.CompletedProcess([], 0, stream().replace('fixture', session), '')]) as run:
                provider.inspect(operation='first',model='gpt-6.1-sol',prompt='evidence',schema=SCHEMA)
                for settings in [dict(reasoning_effort='medium',schema=SCHEMA),
                                 dict(reasoning_effort='low',schema=dict(SCHEMA,description='different contract'))]:
                    with self.assertRaises(CodexInspectionError):
                        provider.inspect(operation='next',model='gpt-6.1-sol',prompt='delta',**settings)
                self.assertEqual(run.call_count,2)

    def test_cumulative_conversation_usage_is_charged_once(self):
        prior = dict(input_tokens=72721, output_tokens=2232, reasoning_output_tokens=286)
        reported = dict(input_tokens=147699, output_tokens=2785, reasoning_output_tokens=645)
        delta = conversation_turn_usage(reported, prior)
        self.assertEqual(delta['input_tokens'], 74978)
        self.assertEqual(delta['output_tokens'], 553)
        self.assertEqual(delta['reasoning_output_tokens'], 359)
        with self.assertRaises(CodexInspectionError):
            conversation_turn_usage(prior, reported)

    def test_conversation_resumes_exact_session_with_strict_schema_and_four_turn_limit(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            exe = root / 'codex.exe'
            exe.touch()
            provider = CodexInspectionProvider(root / 'requests', executable=exe, conversation=True)
            session = 'a069e786-15ea-4a0f-9ab8-aed6569ccf38'
            output = stream().replace('fixture', session)
            def execute(command, **kwargs):
                if command[-2:] == ['login', 'status']:
                    return subprocess.CompletedProcess(command, 0, 'Logged in using ChatGPT', '')
                return subprocess.CompletedProcess(command, 0, output, '')
            with patch('subtitler.codex_inspection.subprocess.run', side_effect=execute) as run:
                for turn in range(4):
                    provider.inspect(operation=f'turn-{turn}', model='gpt-6.1-sol', prompt=f'delta-{turn}', schema=SCHEMA)
                    command = run.call_args.args[0]
                    self.assertNotIn('--ephemeral', command)
                    self.assertIn('--output-schema', command)
                    self.assertEqual('resume' in command, turn > 0)
                    if turn:
                        self.assertEqual(command[command.index('resume') + 1], session)
                count = run.call_count
                with self.assertRaises(CodexInspectionError):
                    provider.inspect(operation='fifth', model='gpt-6.1-sol', prompt='extra', schema=SCHEMA)
                self.assertEqual(run.call_count, count)

    def test_failed_conversation_cannot_continue_on_unverified_history(self):
        with tempfile.TemporaryDirectory() as temp:
            exe = Path(temp) / 'codex.exe'
            exe.touch()
            provider = CodexInspectionProvider(Path(temp) / 'requests', executable=exe, conversation=True)
            with patch('subtitler.codex_inspection.subprocess.run', side_effect=[
                    subprocess.CompletedProcess([], 0, 'Logged in using ChatGPT', ''),
                    subprocess.CompletedProcess([], 1, '', 'hard quota')]) as run:
                with self.assertRaises(CodexInspectionError):
                    provider.inspect(operation='first', model='gpt-6.1-sol', prompt='test', schema=SCHEMA)
                count = run.call_count
                with self.assertRaises(CodexInspectionError):
                    provider.inspect(operation='second', model='gpt-6.1-sol', prompt='delta', schema=SCHEMA)
                self.assertEqual(run.call_count, count)

    def test_reconnect_notice_can_precede_complete_valid_turn(self):
        rows = [json.loads(line) for line in stream().splitlines()]
        rows.insert(2, {'type': 'error', 'message': 'Reconnecting... 1/5 (stream disconnected before completion)'})
        rows.insert(3, {'type': 'item.completed', 'item': {'type': 'error', 'message':
            'Falling back from WebSockets to HTTPS transport. stream disconnected before completion'}})
        self.assertEqual(parse_codex_events('\n'.join(map(json.dumps, rows)), SCHEMA)[0], {'answer': 7})

    def test_restore_completed_turn_checks_identity_before_resume(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            exe = root / 'codex.exe'
            exe.touch()
            request = dict(operation='first', model='gpt-6.1-sol', prompt='evidence',
                           schema=SCHEMA, images=[], reasoning_effort='medium', conversation_turn=1,
                           instruction_profile=INSTRUCTION_PROFILE)
            (root / 'request.json').write_text(json.dumps(request), encoding='utf8')
            (root / 'events.jsonl').write_text(stream(), encoding='utf8')
            provider = CodexInspectionProvider(root, executable=exe, conversation=True)
            expected = {key: request[key] for key in ('operation', 'model', 'prompt', 'schema', 'images', 'reasoning_effort')}
            with self.assertRaises(CodexInspectionError):
                provider.restore_completed(root, **dict(expected, prompt='changed evidence'))
            legacy = dict(request)
            legacy.pop('instruction_profile')
            (root / 'request.json').write_text(json.dumps(legacy), encoding='utf8')
            with self.assertRaisesRegex(CodexInspectionError, 'instruction profile'):
                provider.restore_completed(root, **expected)
            (root / 'request.json').write_text(json.dumps(request), encoding='utf8')
            self.assertEqual(provider.restore_completed(root, **expected), {'answer': 7})
            self.assertEqual(provider._session_turns, 1)
            self.assertEqual(provider._session_usage['input_tokens'], 100)
            with self.assertRaises(CodexInspectionError):
                provider.restore_completed(root, **expected)

    def test_server_reconnect_notice_requires_successful_completion(self):
        rows = [json.loads(line) for line in stream().splitlines()]
        rows.insert(2, {'type': 'error', 'message': 'Reconnecting... 2/5 (unexpected status 503 Service Unavailable)'})
        self.assertEqual(parse_codex_events('\n'.join(map(json.dumps, rows)), SCHEMA)[0], {'answer': 7})
        with self.assertRaises(CodexInspectionError):
            parse_codex_events('\n'.join(map(json.dumps, rows[:-1])), SCHEMA)

    def test_rate_limit_reconnect_requires_complete_valid_turn(self):
        rows = [json.loads(line) for line in stream().splitlines()]
        rows.insert(2, {'type': 'error', 'message':
            'Reconnecting... 2/5 (exceeded retry limit, last status: 429 Too Many Requests)'})
        self.assertEqual(parse_codex_events('\n'.join(map(json.dumps, rows)), SCHEMA)[0], {'answer': 7})
        for invalid in (rows[:-1], rows + [{'type': 'turn.failed', 'error': {'message': '429'}}]):
            with self.assertRaises(CodexInspectionError):
                parse_codex_events('\n'.join(map(json.dumps, invalid)), SCHEMA)

    def test_websocket_403_notice_requires_completed_valid_turn(self):
        rows = [json.loads(line) for line in stream().splitlines()]
        notice = {'type': 'error', 'message': 'Reconnecting... 2/5 (unexpected status 403 Forbidden: '
                  'Unknown error, url: wss://chatgpt.com/backend-api/codex/responses, cf-ray: fixture)'}
        rows.insert(2,notice)
        rows.insert(3,{'type':'item.completed','item':{'type':'error','message':
            'Falling back from WebSockets to HTTPS transport. unexpected status 403 Forbidden: '
            'Unknown error, url: wss://chatgpt.com/backend-api/codex/responses, cf-ray: fixture'}})
        self.assertEqual(parse_codex_events('\n'.join(map(json.dumps, rows)), SCHEMA)[0], {'answer': 7})
        for invalid in (rows[:-1],rows+[{'type':'turn.failed','error':{'message':'403 Forbidden'}}],
                        [*rows[:2],dict(notice,message='403 Forbidden'),*rows[3:]],
                        [*rows[:2],dict(notice,message=notice['message']+' authentication failure'),*rows[3:]]):
            with self.assertRaises(CodexInspectionError):
                parse_codex_events('\n'.join(map(json.dumps, invalid)),SCHEMA)
        # Actual failed records included these digit sequences in trace IDs.
        traced=json.dumps(rows).replace('cf-ray: fixture','cf-ray: a51234019e3ad401429f-KIX')
        self.assertEqual(parse_codex_events('\n'.join(map(json.dumps,json.loads(traced))),SCHEMA)[0],{'answer':7})

    def test_rate_limit_https_fallback_requires_completed_valid_turn(self):
        rows = [json.loads(line) for line in stream().splitlines()]
        notice = {'type': 'item.completed', 'item': {'type': 'error', 'message':
            'Falling back from WebSockets to HTTPS transport. exceeded retry limit, '
            'last status: 429 Too Many Requests'}}
        rows.insert(2, notice)
        self.assertEqual(parse_codex_events('\n'.join(map(json.dumps, rows)), SCHEMA)[0], {'answer': 7})
        for invalid in (rows[:-1], rows+[{'type': 'turn.failed', 'error': {'message': '429'}}],
                        [*rows[:2], {'type': 'item.completed', 'item': {'type': 'error',
                            'message': notice['item']['message']+'; usage limit reached'}}, *rows[3:]]):
            with self.assertRaises(CodexInspectionError):
                parse_codex_events('\n'.join(map(json.dumps, invalid)), SCHEMA)
        # A successful HTTP transport still must return valid output and accounting.
        with self.assertRaises(CodexInspectionError):
            parse_codex_events('\n'.join(map(json.dumps, rows)), dict(type='object',
                properties={'different': {'type': 'string'}}, required=['different'], additionalProperties=False))
        rows[-1]['usage'] = None
        with self.assertRaises(CodexInspectionError):
            parse_codex_events('\n'.join(map(json.dumps, rows)), SCHEMA)

    def test_status_codes_are_not_substrings_of_trace_identifiers(self):
        from subtitler.codex_inspection import _failure_category
        self.assertEqual(_failure_category('cf-ray: a51234019e3ad401429f-KIX'),'execution')
        self.assertEqual(_failure_category('HTTP 401 Unauthorized'),'authentication')
        self.assertEqual(_failure_category('HTTP 429 Too Many Requests'),'capacity')

    def test_standalone_recovery_validates_exact_evidence_without_model_call(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            exe = root / 'codex.exe'
            exe.touch()
            folder = root / 'requests' / 'preserved'
            folder.mkdir(parents=True)
            request = dict(operation='visual', model='gpt-6-luna', prompt='evidence',
                           schema=SCHEMA, images=[], reasoning_effort='high',
                           status='capacity', usage_unknown=True, elapsed_sec=12,
                           instruction_profile=INSTRUCTION_PROFILE)
            (folder / 'request.json').write_text(json.dumps(request), encoding='utf8')
            rows = [json.loads(line) for line in stream().splitlines()]
            rows.insert(2, {'type': 'error', 'message':
                'Reconnecting... 1/5 (Selected model is at capacity. Please try a different model.)'})
            (folder / 'events.jsonl').write_text('\n'.join(map(json.dumps, rows)), encoding='utf8')
            provider = CodexInspectionProvider(root / 'requests', executable=exe)
            expected = {key: request[key] for key in ('operation', 'model', 'prompt', 'schema', 'images', 'reasoning_effort')}
            with patch('subtitler.codex_inspection.subprocess.run') as run:
                self.assertIsNone(provider.recover_completed(**dict(expected, prompt='changed')))
                self.assertEqual(provider.recover_completed(**expected), {'answer': 7})
                run.assert_not_called()
            saved = json.loads((folder / 'request.json').read_text(encoding='utf8'))
            self.assertEqual(saved['status'], 'complete')
            self.assertEqual(saved['recovered_from_status'], 'capacity')
            self.assertEqual(saved['usage']['input_tokens'], 100)
            self.assertEqual(saved['elapsed_sec'], 12)
            self.assertNotIn('usage_unknown', saved)
            (folder / 'events.jsonl').write_text(stream(tail={'type': 'turn.failed'}), encoding='utf8')
            self.assertIsNone(provider.recover_completed(**expected))

    def test_fatal_error_is_not_rescued_by_later_completion(self):
        for error in ({'type': 'error', 'message': 'usage limit reached'},
                      {'type': 'turn.failed', 'error': {'message': 'failure'}},
                      {'type': 'item.completed', 'item': {'type': 'error', 'message': 'authentication failure'}}):
            rows = [json.loads(line) for line in stream().splitlines()]
            rows.insert(2, error)
            with self.assertRaises(CodexInspectionError):
                parse_codex_events('\n'.join(map(json.dumps, rows)), SCHEMA)

    def test_reconnect_without_terminal_completion_still_rejects(self):
        rows = [json.loads(line) for line in stream(tail={'type': 'error', 'message':
                'Reconnecting... 1/5 (stream disconnected before completion)'}).splitlines()]
        with self.assertRaises(CodexInspectionError):
            parse_codex_events('\n'.join(map(json.dumps, rows)), SCHEMA)

    def test_complete_structured_turn_and_usage(self):
        result, usage = parse_codex_events(stream(), SCHEMA)
        self.assertEqual(result, {'answer': 7})
        self.assertEqual(usage['output_tokens'], 30)

    def test_failed_or_missing_terminal_event_rejects_final_looking_message(self):
        for event in ({'type': 'turn.failed', 'error': {'message': 'usage limit reached'}},
                      {'type': 'turn.started'}):
            with self.assertRaises(CodexInspectionError):
                parse_codex_events(stream(tail=event), SCHEMA)

    def test_unknown_fields_and_wrong_types_reject(self):
        for value in ({'answer': True}, {'answer': 7, 'extra': 1}, {'answer': '7'}):
            with self.assertRaises(CodexInspectionError):
                parse_codex_events(stream(message=json.dumps(value)), SCHEMA)

    def test_tool_execution_rejects_result(self):
        text = stream().replace('{"type": "turn.started"}', json.dumps(
            {'type': 'item.completed', 'item': {'type': 'command_execution', 'command': 'anything'}}))
        with self.assertRaisesRegex(CodexInspectionError, 'tool'):
            parse_codex_events(text, SCHEMA)

    def test_credential_overrides_are_removed_case_insensitively(self):
        home = inference_home()
        with patch.dict(os.environ, {'CODEX_API_KEY': 'secret', 'OpenAI_API_Key': 'secret',
                                     'CODEX_ACCESS_TOKEN': 'secret',
                                     'OPENAI_BASE_URL': 'other', 'CODEX_HOME': '/auth-location'}, clear=True), \
                patch('subtitler.codex_inspection.inference_home', return_value=home):
            self.assertEqual(subscription_environment(), {'CODEX_HOME': str(home)})

    def test_inherited_auth_home_is_not_used_for_inference_or_resume(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            exe = root / 'codex.exe'
            exe.touch()
            home = root / 'inference'
            home.mkdir()
            personal = root / 'personal'
            personal.mkdir()
            (personal / 'AGENTS.md').write_text('Unrelated global instructions', encoding='utf8')
            provider = CodexInspectionProvider(root / 'requests', executable=exe, conversation=True)
            output = stream().replace('fixture', 'a069e786-15ea-4a0f-9ab8-aed6569ccf38')
            api_credentials = dict.fromkeys(('OPENAI_API_KEY', 'CODEX_API_KEY', 'CODEX_ACCESS_TOKEN'), 'secret')
            def execute(command, **kwargs):
                self.assertEqual(kwargs['env']['CODEX_HOME'], str(home))
                self.assertTrue(api_credentials.keys().isdisjoint(kwargs['env']))
                if 'exec' in command:
                    self.assertIn('project_doc_max_bytes=0', command)
                return subprocess.CompletedProcess(command, 0,
                    'Logged in using ChatGPT' if command[-2:] == ['login', 'status'] else output, '')
            with patch.dict(os.environ, {**api_credentials, 'CODEX_HOME': str(personal)}), \
                    patch('subtitler.codex_inspection.inference_home', return_value=home), \
                    patch('subtitler.codex_inspection.subprocess.run', side_effect=execute):
                for turn in range(2):
                    provider.inspect(operation=f'turn-{turn}', model='gpt-6.1-terra', prompt='evidence', schema=SCHEMA)
            for path in (root / 'requests').glob('*/request.json'):
                record = json.loads(path.read_text(encoding='utf8'))
                self.assertEqual(record['instruction_profile'], INSTRUCTION_PROFILE)
                self.assertEqual(record['codex_home'], str(home))

    def test_instruction_files_in_dedicated_home_are_rejected_before_inference(self):
        for name in ('AGENTS.md', 'AGENTS.override.md'):
            with self.subTest(name=name), tempfile.TemporaryDirectory() as temp:
                root = Path(temp)
                exe = root / 'codex.exe'
                exe.touch()
                (root / name).write_text('Unrelated instructions', encoding='utf8')
                provider = CodexInspectionProvider(root / 'requests', executable=exe)
                with patch('subtitler.codex_inspection.inference_home', return_value=root), \
                        patch('subtitler.codex_inspection.subprocess.run') as invoke:
                    with self.assertRaisesRegex(CodexInspectionError, 'AGENTS'):
                        provider.inspect(operation='test', model='gpt-6.1-terra', prompt='test', schema=SCHEMA)
                    invoke.assert_not_called()

    def test_native_process_receives_stdin_schema_images_and_isolated_config(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            exe = root / 'codex.exe'
            exe.touch()
            image = root / 'frame-000000012345.png'
            image.write_bytes(b'fixture')
            provider = CodexInspectionProvider(root / 'requests', executable=exe)
            results = [subprocess.CompletedProcess([], 0, '', 'Logged in using ChatGPT'),
                       subprocess.CompletedProcess([], 0, stream(), '')]
            with patch('subtitler.codex_inspection.subprocess.run', side_effect=results) as run:
                self.assertEqual(provider.inspect(operation='../sample', model='gpt-6-luna',
                    prompt='Unicode 日本語; $(anything) `literal`', schema=SCHEMA, images=[image]), {'answer': 7})
            command = run.call_args.args[0]
            self.assertIn('--output-schema', command)
            self.assertIn('--ignore-user-config', command)
            self.assertIn('project_doc_max_bytes=0', command)
            self.assertIn('--ephemeral', command)
            self.assertIn('forced_login_method="chatgpt"', command)
            self.assertNotIn('日本語', ' '.join(command))
            self.assertIn('日本語', run.call_args.kwargs['input'])
            self.assertFalse(run.call_args.kwargs.get('shell', False))
            record = json.loads(next((root / 'requests').glob('*/request.json')).read_text(encoding='utf8'))
            self.assertEqual(record['billing'], 'chatgpt_subscription')
            self.assertIsNone(record['api_cost_usd'])
            self.assertIsNone(record['subscription_allowance_consumed'])
            self.assertEqual(record['status'], 'complete')

    def test_deep_request_uses_short_working_directory_without_dropping_images(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            exe = root / 'codex.exe'
            exe.touch()
            image = root / 'source.png'
            image.write_bytes(b'original image')
            diagnostics = root / ('nested-' * 12) / ('more-' * 12) / ('last-' * 12)
            provider = CodexInspectionProvider(diagnostics, executable=exe)
            results = [subprocess.CompletedProcess([], 0, 'Logged in using ChatGPT', ''),
                       subprocess.CompletedProcess([], 0, stream(), '')]
            with patch('subtitler.codex_inspection.tempfile.gettempdir', return_value=temp), \
                    patch('subtitler.codex_inspection.subprocess.run', side_effect=results) as run:
                provider.inspect(operation='deep', model='gpt-6-luna', prompt='inspect',
                                 schema=SCHEMA, images=[image])
            cwd = Path(run.call_args.kwargs['cwd'])
            self.assertLess(len(str(cwd)), 240)
            command = run.call_args.args[0]
            attached = cwd / command[command.index('--image') + 1]
            self.assertEqual(attached.read_bytes(), image.read_bytes())
            record = json.loads(next(diagnostics.glob('*/request.json')).read_text(encoding='utf8'))
            self.assertEqual(record['workspace'], str(cwd))

    def test_api_login_is_rejected_before_inference(self):
        with tempfile.TemporaryDirectory() as temp:
            exe = Path(temp) / 'codex.exe'
            exe.touch()
            provider = CodexInspectionProvider(Path(temp) / 'requests', executable=exe)
            with patch('subtitler.codex_inspection.subprocess.run', return_value=
                       subprocess.CompletedProcess([], 0, 'Logged in using an API key', '')) as run:
                with self.assertRaises(CodexInspectionError) as error:
                    provider.inspect(operation='test', model='gpt-6-luna', prompt='test', schema=SCHEMA)
            self.assertEqual(error.exception.category, 'authentication')
            self.assertEqual(run.call_count, 1)

    def test_hard_quota_has_no_retry_and_preserves_terminal_status(self):
        with tempfile.TemporaryDirectory() as temp:
            exe = Path(temp) / 'codex.exe'
            exe.touch()
            provider = CodexInspectionProvider(Path(temp) / 'requests', executable=exe)
            with patch('subtitler.codex_inspection.subprocess.run', side_effect=[
                    subprocess.CompletedProcess([], 0, 'Logged in using ChatGPT', ''),
                    subprocess.CompletedProcess([], 1, '', 'usage limit reached')]) as run:
                with self.assertRaises(CodexInspectionError) as error:
                    provider.inspect(operation='test', model='gpt-6-luna', prompt='test', schema=SCHEMA)
            self.assertEqual(error.exception.category, 'quota')
            self.assertEqual(run.call_count, 2)
            record = json.loads(next((Path(temp) / 'requests').glob('*/request.json')).read_text())
            self.assertEqual(record['status'], 'quota')

    def test_transient_terminal_failures_retry_at_most_three_times(self):
        login = subprocess.CompletedProcess([], 0, 'Logged in using ChatGPT', '')
        for reason in ('HTTP 429', 'model at capacity', '503 unavailable', 'stream disconnected', 'request timeout'):
            with self.subTest(reason=reason), tempfile.TemporaryDirectory() as temp:
                exe = Path(temp)/'codex.exe'
                exe.touch()
                provider = CodexInspectionProvider(Path(temp)/'requests', executable=exe)
                failed = subprocess.CompletedProcess([], 1, '', reason)
                with patch('subtitler.codex_inspection.subprocess.run', side_effect=[login, failed]*3) as send, \
                        patch('subtitler.codex_inspection.time.sleep') as sleep:
                    with self.assertRaises(CodexInspectionError):
                        provider.inspect(operation='test', model='gpt-6-luna', prompt='test', schema=SCHEMA)
                    self.assertEqual((send.call_count, sleep.call_count), (6, 2))
                    records = [json.loads(p.read_text()) for p in (Path(temp)/'requests').glob('*/request.json')]
                    self.assertEqual(sorted(r.get('attempt', 1) for r in records), [1, 2, 3])

    def test_unsupported_token_cap_rejects_before_process(self):
        with tempfile.TemporaryDirectory() as temp:
            exe = Path(temp) / 'codex.exe'
            exe.touch()
            with patch('subtitler.codex_inspection.subprocess.run') as run:
                with self.assertRaises(CodexInspectionError):
                    CodexInspectionProvider(Path(temp), executable=exe).inspect(
                        operation='test', model='gpt-6-luna', prompt='test', schema=SCHEMA, max_output_tokens=500)
            run.assert_not_called()

    def test_two_timeouts_preserve_both_attempts_and_stop(self):
        with tempfile.TemporaryDirectory() as temp:
            exe = Path(temp) / 'codex.exe'
            exe.touch()
            provider = CodexInspectionProvider(Path(temp) / 'requests', executable=exe)
            partial = b'{"type":"turn.started"}\n'
            with patch('subtitler.codex_inspection.subprocess.run', side_effect=[
                    subprocess.CompletedProcess([], 0, 'Logged in using ChatGPT', ''),
                    subprocess.TimeoutExpired(['codex'], 1, output=partial, stderr=b'partial'),
                    subprocess.CompletedProcess([], 0, 'Logged in using ChatGPT', ''),
                    subprocess.TimeoutExpired(['codex'], 1, output=partial, stderr=b'partial')]) as run:
                with self.assertRaises(CodexInspectionError) as error:
                    provider.inspect(operation='test', model='gpt-6-luna', prompt='test', schema=SCHEMA)
            self.assertEqual(error.exception.category, 'timeout')
            self.assertEqual(run.call_count, 4)
            self.assertEqual([call.kwargs['timeout'] for call in run.call_args_list], [20, 180, 20, 180])
            directories = list((Path(temp) / 'requests').iterdir())
            self.assertEqual(len(directories), 2)
            for directory in directories:
                self.assertEqual((directory / 'events.jsonl').read_bytes(), partial)
                self.assertEqual(json.loads((directory / 'request.json').read_text())['status'], 'timeout')

    def test_timeout_retry_uses_identical_task_and_recovers(self):
        with tempfile.TemporaryDirectory() as temp:
            exe = Path(temp) / 'codex.exe'
            exe.touch()
            provider = CodexInspectionProvider(Path(temp) / 'requests', executable=exe)
            login = subprocess.CompletedProcess([], 0, 'Logged in using ChatGPT', '')
            with patch('subtitler.codex_inspection.subprocess.run', side_effect=[login,
                    subprocess.TimeoutExpired(['codex'], 1), login,
                    subprocess.CompletedProcess([], 0, stream(), '')]) as run:
                self.assertEqual(provider.inspect(operation='test', model='gpt-6-luna',
                    prompt='original task', schema=SCHEMA), {'answer': 7})
            self.assertEqual(run.call_args_list[1].kwargs['input'], run.call_args_list[3].kwargs['input'])
            rows = [json.loads(f.read_text()) for f in (Path(temp) / 'requests').glob('*/request.json')]
            retry = next(r for r in rows if r['status']=='complete')
            self.assertTrue(retry['automatic_retry'])
            self.assertEqual(retry['attempt'], 2)
            self.assertTrue(Path(retry['retry_of']).is_file())

    def test_resumed_timeout_recovers_from_verified_turn_without_replaying_failed_session(self):
        with tempfile.TemporaryDirectory() as temp:
            exe = Path(temp) / 'codex.exe'
            exe.touch()
            provider = CodexInspectionProvider(Path(temp) / 'requests', executable=exe, conversation=True)
            login = subprocess.CompletedProcess([], 0, 'Logged in using ChatGPT', '')
            first = 'a069e786-15ea-4a0f-9ab8-aed6569ccf38'
            recovery = 'be4db484-a55a-41bd-8871-3587bd8fc56c'
            with patch('subtitler.codex_inspection.subprocess.run', side_effect=[login,
                    subprocess.CompletedProcess([], 0, stream().replace('fixture', first), ''), login,
                    subprocess.TimeoutExpired(['codex'], 1), login,
                    subprocess.CompletedProcess([], 0, stream().replace('fixture', recovery), '')]) as run:
                first_result=provider.inspect(operation='plan',model='gpt-6.1-sol',prompt='source evidence',schema=SCHEMA)
                first_result['answer']=99
                provider.inspect(operation='review',model='gpt-6.1-sol',prompt='review prior',schema=SCHEMA)
            self.assertIn('resume', run.call_args_list[3].args[0])
            self.assertNotIn('resume', run.call_args_list[5].args[0])
            self.assertIn('source evidence', run.call_args_list[5].kwargs['input'])
            self.assertIn('"answer":7', run.call_args_list[5].kwargs['input'])
            self.assertEqual(provider._session_turns, 2)
