"""Exact-input reuse for standalone inspections; no inference about equivalent edits."""
from copy import deepcopy
import hashlib
import json
from pathlib import Path
import threading
from typing import Any, Callable

from .artifact_io import write_json_artifact
from .hosted_inspection import _validate
from .codex_inspection import inspection_prompt

_LOCK = threading.Lock()
_KEY_LOCKS: dict[str, Any] = {}


def _submitted_prompt(job: dict[str, Any], paths: list[Path]) -> str:
    return inspection_prompt(job['prompt'], paths, schema=job.get('schema'),
                             compact_image_labels=job.get('compact_image_labels', False))


def request_identity(job: dict[str, Any], source: dict[str, Any]) -> str:
    value = {k: v for k, v in job.items() if k not in ('images', 'timeout_sec', 'compact_image_labels')}
    value.setdefault('reasoning_effort', 'low')
    paths = [Path(p).resolve(strict=True) for p in job.get('images', [])]
    value['submitted_prompt'] = _submitted_prompt(job, paths)
    value['images'] = [hashlib.sha256(p.read_bytes()).hexdigest() for p in paths]
    raw = json.dumps(dict(version=2, source=source, request=value), sort_keys=True,
                     ensure_ascii=False, separators=(',', ':'))
    return hashlib.sha256(raw.encode('utf8')).hexdigest()


def reuse_or_inspect(cache: Path, job: dict[str, Any], source: dict[str, Any],
                     inspect: Callable[[], dict[str, Any]]) -> tuple[dict[str, Any], dict[str, Any]]:
    identity = request_identity(job, source)
    path = cache / (identity + '.json')
    with _LOCK:
        lock = _KEY_LOCKS.setdefault(str(path.resolve()), threading.Lock())
    with lock:
        if path.exists():
            entry = json.loads(path.read_text(encoding='utf8'))
            if entry['identity'] == identity and _validate(entry['result'], job['schema']):
                return deepcopy(entry['result']), dict(identity=identity, reused=True, origin=entry['origin'])
        result = inspect()
        if not _validate(result, job['schema']):
            raise ValueError('Inspection returned a result outside its submitted schema')
        write_json_artifact(path, dict(identity=identity, result=result, origin='current inspection'))
        return result, dict(identity=identity, reused=False, origin='current inspection')


def seed_completed(origin: Path, cache: Path, source: dict[str, Any]) -> dict[str, int]:
    """Import only byte-matched standalone completed requests, never conversation turns."""
    from .codex_inspection import parse_codex_events
    state = json.loads((origin / 'run-state.json').read_text(encoding='utf8'))
    binding = dict(source_id=source['source_id'], game_fingerprint=state['game_fingerprint'],
                   mic_fingerprint=state['mic_fingerprint'])
    if binding != source:
        raise ValueError('Inspection cache seed belongs to a different source')
    imported = 0
    for path in sorted(origin.rglob('job.json')):
        if any(p in ('code-snapshot', 'inspection-cache') for p in path.parts):
            continue
        if not (path.parent / 'result.json').exists():
            continue
        job = json.loads(path.read_text(encoding='utf8'))
        if not all(k in job for k in ('prompt', 'schema', 'operation', 'model')):
            continue
        try:
            identity = request_identity(job, source)
            paths = [Path(p).resolve(strict=True) for p in job.get('images', [])]
            images = [dict(path=str(p), sha256=hashlib.sha256(p.read_bytes()).hexdigest()) for p in paths]
        except OSError:
            continue
        target = cache / (identity + '.json')
        if target.exists():
            continue
        for record_path in sorted((path.parent / 'requests').glob('*/request.json')):
            record = json.loads(record_path.read_text(encoding='utf8'))
            if record.get('status') != 'complete' or record.get('conversation_turn') not in (None, 0):
                continue
            if any(record.get(k, 'low' if k == 'reasoning_effort' else None) != job.get(k, 'low')
                   for k in ('prompt', 'schema', 'operation', 'model', 'reasoning_effort')):
                continue
            if record.get('submitted_prompt') != _submitted_prompt(job, paths):
                continue
            if record.get('images') != images:
                continue
            events = record_path.parent / 'events.jsonl'
            if not events.exists():
                continue
            result, _ = parse_codex_events(events.read_text(encoding='utf8'), job['schema'])
            saved = json.loads((path.parent / 'result.json').read_text(encoding='utf8'))
            if result != saved:
                continue
            write_json_artifact(target, dict(identity=identity, result=result, origin=str(record_path)))
            imported += 1
            break
    return dict(imported=imported)
