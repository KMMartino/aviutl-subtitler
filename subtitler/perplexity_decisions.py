"""Translate the experimental typed Decisions contract to Perplexity's API."""
from __future__ import annotations

import base64
import io
import json
import threading
import time
from collections.abc import Callable
from typing import Any, TypeVar
from urllib.error import HTTPError, URLError

from .hosted_http import _parse_retry_after, _retry_delay
import urllib.request

from PIL import Image

from .editorial_concurrency import DECIDER_WORKERS

MODELS = ('pplx-decider-v1.2', 'pplx-decider-flash-v1.2', 'pplx-decider-v1.3')
MAX_IMAGES = 8


class RequestPacer:
    """Space starts at nine/second, below the shared ten/second provider limit."""
    def __init__(self) -> None:
        self.next_start = 0.0
        self.lock = threading.Lock()

    def wait(self) -> None:
        while True:
            with self.lock:
                now = time.monotonic()
                if now >= self.next_start:
                    self.next_start = now + 1/9
                    return
                delay = max(.001, self.next_start-now)
            time.sleep(delay)


PACER = RequestPacer()
REQUEST_SLOTS = threading.BoundedSemaphore(DECIDER_WORKERS)


def request_body(payload: dict[str, Any]) -> dict[str, Any]:
    questions = payload['questions']
    names = [q['name'] for q in questions]
    if not 1 <= len(names) <= 128 or len(set(names)) != len(names) or not all(names):
        raise ValueError('Perplexity requires 1–128 uniquely named questions')
    state = []
    images = 0
    for message in payload['input']:
        if message.get('role') != 'user':
            raise ValueError('Perplexity adapter accepts supplied user evidence only')
        for part in message['content']:
            if part['type'] == 'input_text':
                state.append(part['text'])
            elif part['type'] == 'input_image':
                url = part['image_url']
                if not url.startswith(('data:image/jpeg;base64,', 'data:image/png;base64,', 'data:image/webp;base64,')):
                    raise ValueError('Perplexity requires inline PNG, JPEG or WebP images')
                with Image.open(io.BytesIO(base64.b64decode(url.split(',', 1)[1], validate=True))) as image:
                    width, height = image.size
                if ((width + 31) // 32) * ((height + 31) // 32) > 2048:
                    raise ValueError('Perplexity image exceeds 2048 tiles; resize evidence explicitly')
                images += 1
                state.append(dict(type='image_url', image_url=dict(url=url)))
            else:
                raise ValueError('Unsupported Perplexity evidence part')
    if images > MAX_IMAGES:
        raise ValueError('Perplexity accepts at most eight images; use a bounded evidence packet')
    translated = {}
    for q in questions:
        row: dict[str, Any] = dict(type=q['type'], instructions=q.get('instructions', ''))
        if q['type'] == 'predicate':
            row['type'] = 'noul'
        elif q['type'] == 'choice':
            if not 1 <= len(q['choices']) <= 255:
                raise ValueError('Perplexity choice count must be 1–255')
            row['criteria'] = {f'option_{i}': str(o['value']) + ': ' + str(o.get('description', ''))
                               for i, o in enumerate(q['choices'])}
        elif q['type'] == 'score':
            if not 2 <= len(q['levels']) <= 10:
                raise ValueError('Perplexity score requires 2–10 levels')
            row['criteria'] = [str(o['label']) + ': ' + str(o.get('description', '')) for o in q['levels']]
        else:
            raise ValueError('Unsupported Perplexity question type')
        translated[q['name']] = row
    body = dict(model=payload['model'], state=state, questions=translated)
    if len(json.dumps(body).encode()) > 32 * 1024 * 1024:
        raise ValueError('Perplexity request exceeds 32 MiB')
    return body


def normalize(result: dict[str, Any], questions: list[dict[str, Any]]) -> dict[str, Any]:
    raw = result['answers']
    if not isinstance(raw, dict) or set(raw) != {q['name'] for q in questions}:
        raise ValueError('Perplexity answer identities differ from questions')
    answers = []
    for q in questions:
        answer = raw[q['name']]
        expected = 'noul' if q['type'] == 'predicate' else q['type']
        if answer.get('type') != expected:
            raise ValueError('Perplexity answer type differs from question')
        row = dict(name=q['name'], type=q['type'])
        if q['type'] == 'predicate':
            row['probability'] = answer['noul']
        else:
            keys = ([f'option_{i}' for i in range(len(q['choices']))] if q['type'] == 'choice'
                    else [str(i) for i in range(len(q['levels']))])
            probabilities = answer['probabilities']
            if set(probabilities) != set(keys) or any(
                not isinstance(p, (int, float)) or isinstance(p, bool) or not 0 <= p <= 1
                for p in probabilities.values()
            ) or abs(sum(probabilities.values()) - 1) > .01:
                raise ValueError('Invalid Perplexity probability distribution')
            row['confidence'] = answer['confidence']
            row['probabilities'] = probabilities
            if q['type'] == 'choice':
                if answer['choice'] not in keys:
                    raise ValueError('Unknown Perplexity choice')
                row['choice'] = q['choices'][keys.index(answer['choice'])]['value']
            else:
                row['score'] = answer['score']
        answers.append(row)
    return dict(answers=answers, usage=result['usage'], provider='perplexity',
                model=result.get('model'), raw_response=result)


T = TypeVar('T')


def retry_provider(request: Callable[[], T], provider: str) -> T:
    for attempt in range(3):
        retry_after = None
        try:
            return request()
        except HTTPError as exc:
            if exc.code in (401, 403):
                raise RuntimeError(f'PAUSE: {provider} authentication failed (HTTP {exc.code})') from exc
            if exc.code not in (408, 429, 500, 502, 503, 504):
                raise
            retry_after = exc.headers.get('Retry-After') if exc.headers else None
            failure: Exception = exc
        except (TimeoutError, URLError, ConnectionError) as exc:
            failure = exc
        delay = _parse_retry_after(retry_after)
        if attempt == 2 or (delay is not None and delay > 30):
            raise RuntimeError(f'PAUSE: {provider} temporarily unavailable: {failure}') from failure
        time.sleep(delay if delay is not None else _retry_delay(attempt, None))
    raise AssertionError('Retry loop did not terminate')


def inspect(payload: dict[str, Any], api_key: str) -> dict[str, Any]:
    body = request_body(payload)
    request = urllib.request.Request(
        'https://api.perplexity.ai/v1/decisions', data=json.dumps(body).encode(),
        headers={'Authorization': 'Bearer ' + api_key, 'Content-Type': 'application/json'}, method='POST')
    def submit() -> dict[str, Any]:
        with REQUEST_SLOTS:
            PACER.wait()
            with urllib.request.urlopen(request, timeout=30) as response:
                result = normalize(json.loads(response.read()), payload['questions'])
                result['http_status'] = response.status
                result['request_id'] = response.headers.get('x-request-id')
                return result
    return retry_provider(submit, 'Decisions')
