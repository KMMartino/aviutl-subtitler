"""Experimental subscription-only Codex transport for preserved editorial jobs."""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
import hashlib
from copy import deepcopy
import json
import os
import re
import random
import shutil
import subprocess
import threading
import tempfile
import time
import uuid
from pathlib import Path
from typing import Any, Sequence

from PIL import Image

from .errors import SubtitlerError
from .hosted_inspection import _check_schema, _validate
from .model_request_budget import ModelRequestBudget


INSTRUCTION_PROFILE = {'version': 1, 'global_guidance': 'dedicated_codex_home',
                       'project_doc_max_bytes': 0}


def inference_home() -> Path:
    """Persistent CLI-owned login, separate from the user's interactive Codex home."""
    configured = os.environ.get('CODEX_SUBUTL_HOME')
    if configured:
        return Path(configured).expanduser().resolve()
    return Path.home() / '.codex-subutl'


class CodexInspectionError(SubtitlerError):
    def __init__(self, message: str, *, category: str):
        super().__init__(message)
        self.category = category


def _inline_image_bytes(path: Path) -> int:
    return 4 * ((path.stat().st_size + 2) // 3) + 128


def _stage_image(path: Path, target: Path, *, compress: bool) -> Path:
    if compress and path.suffix.lower() == '.png':
        packed = target.with_suffix('.webp')
        with Image.open(path) as image:
            if image.mode in ('RGB', 'RGBA') and not getattr(image, 'is_animated', False):
                metadata = {key: image.info[key] for key in ('icc_profile', 'exif') if key in image.info}
                image.save(packed, lossless=True, exact=True, method=1, **metadata)
                if packed.stat().st_size < path.stat().st_size:
                    return packed
                packed.unlink()
    try:
        os.link(path, target)
    except OSError:
        shutil.copy2(path, target)
    return target


def stage_images(paths: Sequence[Path], workspace: Path, label: str,
                 *, inline_limit: int = 480 * 1024**2) -> list[Path]:
    """Leave space below the transport limit without removing or resizing evidence."""
    compress = sum(map(_inline_image_bytes, paths)) > inline_limit
    targets = [workspace / f'{label}-i{index:05}{path.suffix}' for index, path in enumerate(paths)]
    if not compress:
        return [_stage_image(path, target, compress=False) for path, target in zip(paths, targets)]
    with ThreadPoolExecutor(max_workers=4) as pool:
        staged = list(pool.map(lambda pair: _stage_image(*pair, compress=True), zip(paths, targets)))
    if sum(map(_inline_image_bytes, staged)) > inline_limit:
        raise CodexInspectionError('Lossless inspection images exceed the inline transport budget.',
                                   category='configuration')
    return staged


def inspection_prompt(prompt: str, paths: Sequence[Path], *, schema: dict[str, Any] | None = None,
                      compact_image_labels: bool = False) -> str:
    references = (prompt + '\n' + json.dumps(schema, ensure_ascii=False)).casefold() if compact_image_labels else ''
    labels = []
    for i, path in enumerate(paths, 1):
        name = path.name
        if (compact_image_labels and re.fullmatch(r'(?:[0-9a-f]{32}|[0-9a-f]{64})', path.stem, re.I)
                and name.casefold() not in references and path.stem.casefold() not in references):
            name = f'img-{i:02}'
        labels.append(f'Image {i}: {name}')
    instruction = ('This is a bounded evidence inspection, not a coding task. Use only the supplied '
                   'prompt and attached images. Do not invoke tools, read other files, browse, '
                   'write files or delegate. Return exactly one final object matching the supplied schema.\n\n')
    return instruction + prompt + ('\n\n' + '\n'.join(labels) if labels else '')


def resolve_codex() -> Path:
    """Use a native executable; never run a prompt through a shell/batch shim."""
    native = shutil.which('codex.exe' if os.name == 'nt' else 'codex')
    if native and Path(native).suffix.lower() not in ('.cmd', '.bat', '.ps1', '.js'):
        return Path(native)
    # Standard npm Windows package; derive location from its installed shim.
    shim = shutil.which('codex.cmd')
    if shim:
        package = Path(shim).parent / 'node_modules' / '@openai' / 'codex' / 'node_modules' / '@openai'
        matches = list(package.glob('codex-win32-*/vendor/*/bin/codex.exe'))
        if len(matches) == 1:
            return matches[0]
    raise CodexInspectionError('Install Codex CLI or supply its native executable path.', category='configuration')


def subscription_environment() -> dict[str, str]:
    """Use the dedicated CLI login without importing personal instruction files."""
    environment = {key: value for key, value in os.environ.items()
            if key.upper() not in {'OPENAI_API_KEY', 'CODEX_API_KEY', 'CODEX_ACCESS_TOKEN',
                                   'OPENAI_BASE_URL', 'OPENAI_API_BASE', 'OPENAI_ORG_ID',
                                   'OPENAI_ORGANIZATION', 'OPENAI_PROJECT_ID', 'CODEX_HOME'}}
    environment['CODEX_HOME'] = str(inference_home())
    return environment


def _failure_category(text: str) -> str:
    lower = text.lower()
    # Status codes are tokens; hexadecimal trace IDs can contain 401/429 too.
    if any(word in lower for word in ('not logged in', 'unauthorized', 'authentication', 'sign in', 'login')) or re.search(r'\b401\b', lower):
        return 'authentication'
    if re.search(r'\b403\b', lower) and 'wss://chatgpt.com/backend-api/codex/responses' not in lower:
        return 'authentication'
    if any(word in lower for word in ('usage limit', 'quota', 'usage_limit')):
        return 'quota'
    if any(word in lower for word in ('rate limit', 'capacity')) or re.search(r'\b429\b', lower):
        return 'capacity'
    if any(word in lower for word in ('stream disconnected', 'timed out', 'timeout')) or re.search(r'\b503\b', lower):
        return 'transient'
    return 'execution'


def parse_codex_events(text: str, schema: dict[str, Any]) -> tuple[dict[str, Any], dict[str, Any]]:
    """A final-looking message alone is not proof that the turn succeeded."""
    events = [json.loads(line) for line in text.splitlines() if line.strip()]
    if not events or any(not isinstance(row, dict) for row in events):
        raise CodexInspectionError('Codex did not return a valid event stream.', category='invalid_output')
    # CLI reconnect notices can precede an ultimately completed HTTPS turn.
    # Only a transport reconnect notice is recoverable; a terminal failure,
    # authentication/usage-limit error or an arbitrary error remains fatal.
    def websocket_handshake(message: str) -> bool:
        return ('unexpected status 403 forbidden' in message
                and 'url: wss://chatgpt.com/backend-api/codex/responses' in message
                and _failure_category(message) == 'execution')

    def reconnect_notice(row: dict[str, Any]) -> bool:
        message = str(row.get('message', '')).lower()
        transient_rate_limit = ('last status: 429 too many requests' in message
                                or 'unexpected status 429 too many requests' in message)
        transient_capacity = re.fullmatch(
            r'reconnecting\.\.\. \d+/\d+ \(selected model is at capacity\. please try a different model\.\)', message)
        return (row.get('type') == 'error' and message.startswith('reconnecting...')
                and (transient_rate_limit or transient_capacity is not None or websocket_handshake(message) or
                     (('stream disconnected before completion' in message
                       or 'unexpected status 503 service unavailable' in message)
                      and _failure_category(message) in ('execution', 'transient'))))

    failures = [row for row in events if row.get('type') == 'turn.failed'
                or row.get('type') == 'error' and not reconnect_notice(row)]
    if failures:
        raise CodexInspectionError('Codex did not complete the request.',
                                   category=_failure_category(json.dumps(failures)))
    completions = [row for row in events if row.get('type') == 'turn.completed']
    if len(completions) != 1 or events[-1].get('type') != 'turn.completed':
        raise CodexInspectionError('Codex turn completion was missing or ambiguous.', category='invalid_output')
    messages = []
    for row in events:
        item = row.get('item', {})
        if isinstance(item, dict) and item.get('type') == 'error':
            message = str(item.get('message', '')).lower()
            rate_limit_fallback = (message == 'falling back from websockets to https transport. '
                                   'exceeded retry limit, last status: 429 too many requests')
            recovered = rate_limit_fallback or (message.startswith('falling back from websockets to https transport.')
                         and ('stream disconnected before completion' in message or websocket_handshake(message))
                         and _failure_category(message) in ('execution', 'transient'))
            if not recovered:
                raise CodexInspectionError('Codex reported an item failure.',
                                           category=_failure_category(message))
        if isinstance(item, dict) and item.get('type') in (
                'command_execution', 'file_change', 'mcp_tool_call', 'web_search', 'collab_tool_call'):
            raise CodexInspectionError('Inspection unexpectedly invoked an agent tool.', category='unexpected_tool')
        if row.get('type') == 'item.completed' and isinstance(item, dict) and item.get('type') == 'agent_message':
            messages.append(item.get('text', ''))
    if len(messages) != 1:
        raise CodexInspectionError('Inspection needs exactly one final structured message.', category='invalid_output')
    value = json.loads(messages[0], parse_constant=lambda token: (_ for _ in ()).throw(ValueError(token)))
    if not isinstance(value, dict) or not _validate(value, schema):
        raise CodexInspectionError('Codex result does not match the required schema.', category='invalid_output')
    usage = completions[0].get('usage')
    if not isinstance(usage, dict) or any(type(usage.get(key)) is not int or usage[key] < 0
                                          for key in ('input_tokens', 'output_tokens')):
        raise CodexInspectionError('Codex completed without usable token accounting.', category='invalid_output')
    return value, usage


def conversation_turn_usage(reported: dict[str, Any], previous: dict[str, Any]) -> dict[str, int]:
    """Codex CLI reports cumulative session totals on resume, not isolated turn usage."""
    result: dict[str, int] = {}
    for key in ('input_tokens', 'cached_input_tokens', 'cache_write_input_tokens',
                'output_tokens', 'reasoning_output_tokens'):
        current, prior = reported.get(key, 0), previous.get(key, 0)
        if type(current) is not int or type(prior) is not int or current < prior:
            raise CodexInspectionError('Conversation token totals regressed.', category='invalid_output')
        result[key] = current - prior
    return result


class CodexInspectionProvider:
    """Serial CLI turns with bounded transient retries and one process-timeout recovery.

    Subscription token usage is preserved separately from dollar API cost.
    CLI has no supported per-request hard output-token cap or cache policy.
    """
    def __init__(self, diagnostics_dir: Path, *, executable: Path | None = None, timeout_sec: int = 180,
                 request_budget: ModelRequestBudget | None = None, conversation: bool = False,
                 max_conversation_turns: int = 4, retry_timeout: bool = True):
        self.executable = executable or resolve_codex()
        if not self.executable.is_file() or self.executable.suffix.lower() in ('.cmd', '.bat', '.ps1', '.js'):
            raise CodexInspectionError('A native Codex executable is required.', category='configuration')
        if type(timeout_sec) is not int or not 1 <= timeout_sec <= 1800:
            raise ValueError('Codex timeout must be between 1 and 1800 seconds')
        self.diagnostics_dir = diagnostics_dir.resolve()
        self.timeout_sec = timeout_sec
        self.retry_timeout = retry_timeout
        self._lock = threading.RLock()
        self.request_budget = request_budget or ModelRequestBudget(1)
        self.conversation = conversation
        if type(max_conversation_turns) is not int or not 2 <= max_conversation_turns <= 6:
            raise ValueError('Conversation transport allows two to six bounded turns')
        self.max_conversation_turns = max_conversation_turns
        self._session_id: str | None = None
        self._session_workspace: Path | None = None
        self._session_model: str | None = None
        self._session_turns = 0
        self._session_failed = False
        self._session_usage: dict[str, Any] = {}
        self._session_profile: tuple[str, str] | None = None
        self._verified_turns: list[dict[str, Any]] = []
        self._last_request: Path | None = None

    def recover_completed(self, **expected: Any) -> dict[str, Any] | None:
        """Recover exact saved standalone evidence through normal result validation."""
        if self.conversation:
            raise CodexInspectionError('Conversation recovery requires ordered explicit turns.', category='configuration')
        for path in sorted(self.diagnostics_dir.glob('*/request.json'), reverse=True):
            try:
                record = json.loads(path.read_text(encoding='utf8'))
                value = self.restore_completed(path.parent, **expected)
            except (OSError, ValueError, TypeError, KeyError, CodexInspectionError):
                continue
            if record.get('status') != 'complete':
                _, usage = parse_codex_events((path.parent / 'events.jsonl').read_text(encoding='utf8'), expected['schema'])
                record.update(recovered_from_status=record.get('status'), status='complete', usage=usage, result=value)
                record.pop('usage_unknown', None)
                path.write_text(json.dumps(record, ensure_ascii=False, indent=2), encoding='utf8')
            return value
        return None

    def restore_completed(self, directory: Path, *, operation: str, model: str, prompt: str,
                          schema: dict[str, Any], images: Sequence[Path], reasoning_effort: str,
                          compact_image_labels: bool = False) -> dict[str, Any]:
        """Resume only a completed, schema-valid turn matching the exact current request."""
        record = json.loads((directory / 'request.json').read_text(encoding='utf8'))
        if record.get('instruction_profile') != INSTRUCTION_PROFILE:
            raise CodexInspectionError('Saved turn used a different instruction profile.', category='configuration')
        expected = dict(operation=operation, model=model, prompt=prompt, schema=schema,
                        reasoning_effort=reasoning_effort)
        if any(record.get(key) != value for key, value in expected.items()):
            raise CodexInspectionError('Saved turn does not match current request.', category='configuration')
        paths = [path.resolve(strict=True) for path in images]
        submitted = inspection_prompt(prompt, paths, schema=schema, compact_image_labels=compact_image_labels)
        if record.get('submitted_prompt', submitted if not compact_image_labels else None) != submitted:
            raise CodexInspectionError('Saved turn used a different rendered prompt.', category='configuration')
        if record['images'] != [dict(path=str(p), sha256=hashlib.sha256(p.read_bytes()).hexdigest()) for p in paths]:
            raise CodexInspectionError('Saved turn images changed.', category='configuration')
        stream = (directory / 'events.jsonl').read_text(encoding='utf8')
        result, usage = parse_codex_events(stream, schema)
        if self.conversation:
            if self._session_turns >= self.max_conversation_turns:
                raise CodexInspectionError('Saved conversation exceeds its turn allowance.', category='configuration')
            events = [json.loads(line) for line in stream.splitlines() if line.strip()]
            session = next(row['thread_id'] for row in events if row.get('type') == 'thread.started')
            if record.get('conversation_turn') != self._session_turns + 1:
                raise CodexInspectionError('Saved conversation turn is out of order.', category='configuration')
            if self._session_id is not None and session != self._session_id:
                raise CodexInspectionError('Saved conversation changed session.', category='configuration')
            profile = (reasoning_effort, json.dumps(schema, sort_keys=True, separators=(',', ':')))
            if self._session_profile is not None and profile != self._session_profile:
                raise CodexInspectionError('Saved conversation changed profile.', category='configuration')
            self._session_id = session
            self._session_workspace = self._session_workspace or Path(record.get('workspace', directory / 'workspace'))
            self._session_model = model
            self._session_profile = profile
            self._session_usage = usage
            self._session_turns += 1
            self._verified_turns.append(dict(prompt=prompt, result=deepcopy(result), images=paths))
        return result

    def inspect(self, *, operation: str, model: str, prompt: str, schema: dict[str, Any],
                images: Sequence[Path] = (), reasoning_effort: str = 'low',
                max_output_tokens: int | None = None, cache_policy: str = 'implicit',
                compact_image_labels: bool = False) -> dict[str, Any]:
        arguments: dict[str, Any] = dict(operation=operation, model=model, prompt=prompt, schema=schema,
                         images=images, reasoning_effort=reasoning_effort,
                         max_output_tokens=max_output_tokens, cache_policy=cache_policy)
        if compact_image_labels:
            arguments['compact_image_labels'] = True
        with self._lock:
            turn_before = self._session_turns
            for attempt in range(3):
                try:
                    result = self._inspect_once(**arguments)
                    if self.conversation:
                        self._verified_turns.append(dict(prompt=prompt, result=deepcopy(result), images=list(images)))
                    return result
                except CodexInspectionError as error:
                    if (error.category not in ('timeout', 'capacity', 'transient') or attempt == 2
                            or error.category == 'timeout' and (not self.retry_timeout or attempt >= 1)):
                        raise
                    # A timed-out resumed session may contain partial/duplicate turns.
                    # Start a new session from verified evidence/results, never that history.
                    time.sleep(2**attempt + random.uniform(0, 0.25))
                    retry_of = self._last_request
                    if self.conversation:
                        verified = [dict(prompt=row['prompt'], result=row['result'],
                                         image_names=[path.name for path in row['images']])
                                    for row in self._verified_turns]
                        if verified:
                            arguments['prompt'] = ('Recover this task using only these completed verified turns. '
                                'Partial output from the failed attempt is not evidence.\n'
                                + json.dumps(verified, ensure_ascii=False, separators=(',', ':'))
                                + '\nCurrent task:\n' + prompt)
                            arguments['images'] = list(dict.fromkeys([
                                path for row in self._verified_turns for path in row['images']] + list(images)))
                        self._session_id = None
                        self._session_workspace = None
                        self._session_usage = {}
                        self._session_turns = turn_before
                        self._session_failed = False
                    arguments['_retry_of'] = retry_of
            raise AssertionError('Bounded retry did not terminate')

    def _inspect_once(self, *, operation: str, model: str, prompt: str, schema: dict[str, Any],
                images: Sequence[Path] = (), reasoning_effort: str = 'low',
                max_output_tokens: int | None = None, cache_policy: str = 'implicit',
                compact_image_labels: bool = False,
                _retry_of: Path | None = None) -> dict[str, Any]:
        if model not in ('gpt-6-luna', 'gpt-6.1-sol', 'gpt-6.1-terra', 'gpt-6.2-sol', 'gpt-6-sol', 'gpt-6-astra'):
            raise CodexInspectionError('Model is outside the experimental Codex allowlist.', category='configuration')
        # Higher Sol effort is now authorized on subscription transport only.
        # This does not alter the preserved paid-API evaluation policy.
        allowed_efforts = ('none', 'low', 'medium', 'high') if model == 'gpt-6.1-terra' else ('low', 'medium', 'high')
        if reasoning_effort not in allowed_efforts:
            raise CodexInspectionError('Reasoning profile is outside this experiment.', category='configuration')
        if max_output_tokens is not None or cache_policy != 'implicit':
            raise CodexInspectionError('Codex CLI cannot enforce API token caps or cache overrides.', category='configuration')
        _check_schema(schema)
        if schema.get('type') != 'object' or not prompt.strip():
            raise CodexInspectionError('Inspection needs a prompt and object schema.', category='configuration')
        paths = [path.resolve(strict=True) for path in images]
        if any(path.suffix.lower() not in ('.jpg', '.jpeg', '.png', '.webp')
               or path.stat().st_size > 20_000_000 for path in paths):
            raise CodexInspectionError('Unsupported inspection image.', category='configuration')
        environment = subscription_environment()
        with self._lock, self.request_budget.slot('codex:' + model):
            profile = (reasoning_effort, json.dumps(schema, sort_keys=True, separators=(',', ':')))
            if self.conversation and (self._session_failed or self._session_turns >= self.max_conversation_turns
                                      or self._session_model not in (None, model)
                                      or self._session_profile not in (None, profile)):
                raise CodexInspectionError('Conversation is blocked, finished, or its model/schema/reasoning changed.',
                                           category='configuration')
            home = Path(environment['CODEX_HOME'])
            if any((home / name).exists() for name in ('AGENTS.override.md', 'AGENTS.md')):
                raise CodexInspectionError('The dedicated inference home must not contain AGENTS instruction files.',
                                           category='configuration')
            status = subprocess.run([str(self.executable), 'login', 'status'], env=environment,
                                    capture_output=True, text=True, encoding='utf8', timeout=20,
                                    creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
            if status.returncode or 'logged in using chatgpt' not in (status.stdout + status.stderr).lower():
                raise CodexInspectionError(
                    f'Sign in to Codex with ChatGPT using CODEX_HOME={home} before running subscription tests.',
                    category='authentication')
            name = re.sub(r'[^a-zA-Z0-9_-]', '_', operation)[:60] or 'inspection'
            # Deeply nested full-run stages must still supply a Windows-safe cwd.
            # Keep the full operation in request.json; the folder is only an ID.
            prefix_limit = max(0, min(60, 230 - len(str(self.diagnostics_dir.resolve())) - 44))
            directory = self.diagnostics_dir / (name[:prefix_limit] + '-' + uuid.uuid4().hex)
            directory.mkdir(parents=True)
            schema_path = directory / 'schema.json'
            schema_path.write_text(json.dumps(schema, ensure_ascii=False), encoding='utf8')
            workspace = self._session_workspace or directory / 'workspace'
            if len(str(workspace.resolve())) >= 240:
                workspace = Path(tempfile.gettempdir()) / 'subutl-codex' / directory.name[-32:]
            workspace.mkdir(parents=True, exist_ok=True)
            command = [str(self.executable), 'exec', '--ignore-user-config',
                       '--skip-git-repo-check', '--sandbox', 'read-only', '--json',
                       '-C', str(workspace)]
            if self._session_id is not None:
                command.extend(['resume', self._session_id])
            elif not self.conversation:
                command.append('--ephemeral')
            command.extend(['-m', model, '--output-schema', str(schema_path),
                       '-c', 'forced_login_method="chatgpt"', '-c', 'approval_policy="never"',
                       '-c', 'project_doc_max_bytes=0',
                       '-c', f'model_reasoning_effort="{reasoning_effort}"',
                       '-c', 'model_provider="openai_https"',
                       '-c', 'model_providers.openai_https.name="OpenAI HTTPS"',
                       '-c', 'model_providers.openai_https.requires_openai_auth=true',
                       '-c', 'model_providers.openai_https.wire_api="responses"',
                       '-c', 'model_providers.openai_https.supports_websockets=false'])
            # Short native paths avoid Windows command-line limits without thinning evidence.
            staged = stage_images(paths, workspace, directory.name[-8:])
            for local_path in staged:
                command.extend(['--image', local_path.name])
            command.append('-')
            submitted = inspection_prompt(prompt, paths, schema=schema, compact_image_labels=compact_image_labels)
            record: dict[str, Any] = {'operation': operation, 'transport': 'codex_cli', 'billing': 'chatgpt_subscription',
                'model': model, 'reasoning_effort': reasoning_effort, 'prompt': prompt, 'submitted_prompt': submitted,
                'timeout_sec': self.timeout_sec,
                'transport_protocol': 'https',
                'instruction_profile': INSTRUCTION_PROFILE, 'codex_home': str(home),
                'schema': schema, 'workspace': str(workspace), 'images': [{'path': str(p), 'sha256': hashlib.sha256(p.read_bytes()).hexdigest()}
                                           for p in paths], 'status': 'pending', 'automatic_retry': _retry_of is not None,
                'api_fallback': False, 'api_cost_usd': None, 'subscription_allowance_consumed': None,
                'hard_output_token_cap_supported': False}
            if compact_image_labels:
                record['compact_image_labels'] = True
            if _retry_of is not None:
                record.update(retry_of=str(_retry_of), attempt=json.loads(_retry_of.read_text(encoding='utf8')).get('attempt', 1)+1,
                              recovered_verified_turns=len(self._verified_turns))
            if self.conversation:
                self._session_turns += 1
                self._session_model = model
                self._session_profile = profile
                record.update(conversation_turn=self._session_turns, resumed_session_id=self._session_id)
            def persist() -> None:
                (directory / 'request.json').write_text(json.dumps(record, ensure_ascii=False, indent=2), encoding='utf8')
            persist()
            self._last_request = directory / 'request.json'
            started = time.monotonic()
            try:
                result = subprocess.run(command, input=submitted, env=environment, cwd=workspace,
                                        capture_output=True, text=True, encoding='utf8', timeout=self.timeout_sec,
                                        creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
                (directory / 'events.jsonl').write_text(result.stdout, encoding='utf8')
                (directory / 'stderr.log').write_text(result.stderr, encoding='utf8')
                if result.returncode:
                    raise CodexInspectionError('Codex request failed; no API fallback was attempted.',
                                               category=_failure_category(result.stdout + result.stderr))
                value, usage = parse_codex_events(result.stdout, schema)
                threads = [json.loads(line).get('thread_id') for line in result.stdout.splitlines()
                           if json.loads(line).get('type') == 'thread.started']
                if self.conversation:
                    if len(threads) != 1 or not isinstance(threads[0], str):
                        raise CodexInspectionError('Conversation did not return one session ID.', category='invalid_output')
                    try:
                        uuid.UUID(threads[0])
                    except ValueError as error:
                        raise CodexInspectionError('Conversation session ID is invalid.', category='invalid_output') from error
                    if self._session_id is not None and threads[0] != self._session_id:
                        raise CodexInspectionError('Conversation resumed a different session.', category='invalid_output')
                    self._session_id = threads[0]
                    self._session_workspace = workspace
                    record['session_id'] = self._session_id
                    record['reported_usage'] = usage
                    record['usage_basis'] = 'cumulative_session_delta'
                    per_turn = conversation_turn_usage(usage, self._session_usage)
                    self._session_usage = usage
                    usage = per_turn
                record.update(status='complete', usage=usage, result=value)
                return value
            except subprocess.TimeoutExpired as error:
                for filename, partial in [('events.jsonl', error.output), ('stderr.log', error.stderr)]:
                    if partial is not None:
                        text = partial.decode('utf8', errors='replace') if isinstance(partial, bytes) else partial
                        (directory / filename).write_text(text, encoding='utf8', newline='')
                record.update(status='timeout', usage_unknown=True)
                message = ('Codex request timed out on retry; attempts are preserved.' if _retry_of is not None
                           else 'Codex request timed out; the attempt is preserved.')
                raise CodexInspectionError(message, category='timeout') from error
            except (ValueError, TypeError) as error:
                record.update(status='invalid_output', usage_unknown=True)
                raise CodexInspectionError('Codex returned malformed structured output.', category='invalid_output') from error
            except CodexInspectionError as error:
                record.update(status=error.category, usage_unknown=True)
                raise
            except OSError as error:
                record.update(status='execution', usage_unknown=True)
                raise CodexInspectionError('Could not start Codex CLI.', category='execution') from error
            finally:
                if self.conversation and record['status'] != 'complete':
                    self._session_failed = True
                record['elapsed_sec'] = round(time.monotonic() - started, 3)
                persist()
