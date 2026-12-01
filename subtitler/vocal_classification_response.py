"""Validate native vocal tool output and recover without inventing classifications."""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any, Callable

from .hosted_inspection import _validate


def classification(body: dict[str, Any], schema: dict[str, Any]) -> dict[str, Any]:
    try:
        calls = body['choices'][0]['message']['tool_calls']
        if len(calls) != 1 or calls[0]['function']['name'] != 'classify_vocals':
            raise ValueError('Expected the requested classify_vocals tool')
        value = json.loads(calls[0]['function']['arguments'])
        if not isinstance(value, dict) or not _validate(value, schema):
            raise ValueError('Vocal classification does not match its schema')
        return value
    except (KeyError, IndexError, TypeError) as error:
        raise ValueError('Malformed vocal tool response') from error


def validated_response(folder: Path, schema: dict[str, Any],
                       submit: Callable[[], dict[str, Any]]) -> dict[str, Any]:
    """One retry, including a saved rejected response; never cache failure as unknown."""
    response = folder / 'response.json'
    rejected = folder / 'rejected'
    prior = list(rejected.glob('*/response.json'))
    attempts = len(prior)
    while attempts < 2:
        body = json.loads(response.read_text(encoding='utf8')) if response.exists() else submit()
        attempts += 1
        try:
            classification(body, schema)
        except ValueError:
            raw = json.dumps(body, ensure_ascii=False, indent=2)
            target = rejected / f'{attempts:02}-{hashlib.sha256(raw.encode()).hexdigest()}'
            target.mkdir(parents=True, exist_ok=True)
            (target / 'response.json').write_text(raw, encoding='utf8')
            if response.exists():
                response.unlink()
            unknown = folder / 'unknown.json'
            if unknown.exists():
                unknown.replace(target / 'unknown.json')
            continue
        response.write_text(json.dumps(body, ensure_ascii=False, indent=2), encoding='utf8')
        return body
    raise RuntimeError('Native vocal output failed its schema twice; rejected responses preserved')


def response_cost(folder: Path) -> float:
    """Include rejected provider output as normal request work, without cache double counting."""
    return sum(sum(json.loads(path.read_text(encoding='utf8')).get('usage', {}).get(key, 0)
                   for key in ('prompt_tokens', 'completion_tokens')) * 4 / 1_000_000
               for path in folder.rglob('response.json'))
