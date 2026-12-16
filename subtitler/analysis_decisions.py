"""Typed analysis classification with explicit ownership and conservative routing."""
from __future__ import annotations

import base64
import hashlib
import json
from pathlib import Path
import time
from typing import Any
import urllib.error

from .decisions_inspection import inspect_decisions, validate_answers
from .env import load_env_file
from .errors import SubtitlerError
from .external_transcribers import require_api_key
from .model_request_budget import ModelRequestBudget

ANALYSIS_DECISIONS_VERSION = 1
CONFIDENCE_THRESHOLD = .9


def accepted_answers(answers: list[dict[str, Any]]) -> dict[str, Any]:
    """Refusals and ambiguity cannot become negative evidence."""
    accepted = {}
    for answer in answers:
        if answer['type'] == 'predicate':
            probability = answer['probability']
            if probability >= CONFIDENCE_THRESHOLD:
                accepted[answer['name']] = True
            elif probability <= 1 - CONFIDENCE_THRESHOLD:
                accepted[answer['name']] = False
        elif answer['type'] == 'choice' and answer['confidence'] >= CONFIDENCE_THRESHOLD:
            accepted[answer['name']] = answer['choice']
    return accepted


def classify(
    folder: Path, frames: list[dict[str, Any]], questions: list[dict[str, Any]],
    context: str, *, repo: Path | None, budget: ModelRequestBudget, model: str = 'gpt-6-luna',
    transport: str | None = None,
) -> dict[str, Any]:
    """Cache immutable source hashes and exact questions; share the global ceiling."""
    if transport == 'codex_cli':
        raise SubtitlerError('The typed Decisions endpoint is unavailable through Codex CLI.')
    if transport not in (None, 'api'):
        raise ValueError('Unsupported decision transport')
    from .perplexity_decisions import MODELS
    if model not in ('gpt-6-luna', *MODELS):
        raise ValueError('Unsupported decision model')
    if model == 'gpt-6-luna' and transport != 'api':
        raise SubtitlerError('OpenAI Decisions requires explicit API transport selection.')
    files = [Path(frame['path']) for frame in frames]
    contents = [path.read_bytes() for path in files]
    images = [dict(id=frame['id'], source_ms=frame['source_ms'], path=str(path),
                   sha256=hashlib.sha256(data).hexdigest())
              for frame, path, data in zip(frames, files, contents)]
    binding = dict(version=ANALYSIS_DECISIONS_VERSION, model=model,
                   context=context, questions=questions, images=images)
    request_file = folder / 'request.json'
    result_file = folder / 'result.json'
    if result_file.exists():
        def identity(value: dict[str, Any]) -> dict[str, Any]:
            # Relocated comparison workspaces preserve source pixels and ownership;
            # filesystem location is provenance, not model input.
            return dict(value, images=[{k: v for k, v in image.items() if k != 'path'}
                                       for image in value['images']])
        if not request_file.exists() or identity(json.loads(request_file.read_text(encoding='utf-8'))) != identity(binding):
            raise ValueError('Decisions cache input or source ownership changed')
        result: dict[str, Any] = json.loads(result_file.read_text(encoding='utf-8'))
        validate_answers(result, questions)
        return result
    # Auto-Edit already supplies a filtered environment from the selected settings.
    if repo is not None:
        load_env_file(repo / '.env')
    key = require_api_key('PERPLEXITY_API_KEY' if model in MODELS else 'OPENAI_API_KEY')
    content: list[dict[str, Any]] = [dict(type='input_text', text=context)]
    for index, (frame, data) in enumerate(zip(frames, contents)):
        content.append(dict(type='input_text', text=f'Image {index+1}; frame_id {frame["id"]}; source_ms {frame["source_ms"]}'))
        content.append(dict(type='input_image', detail='high',
                            image_url='data:image/jpeg;base64,' + base64.b64encode(data).decode()))
    payload = dict(model=model, input=[dict(role='user', content=content)], questions=questions)
    folder.mkdir(parents=True, exist_ok=True)
    request_file.write_text(json.dumps(binding, ensure_ascii=False, indent=2), encoding='utf-8')
    attempts = []
    for attempt in range(3):
        started = time.monotonic()
        try:
            with budget.slot('analysis_decisions:' + model):
                result = inspect_decisions(payload, key)
            attempts.append(dict(status='complete', elapsed_sec=time.monotonic()-started))
            result_file.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding='utf-8')
            break
        except urllib.error.HTTPError as exc:
            attempts.append(dict(status='failed', http_status=exc.code, elapsed_sec=time.monotonic()-started))
            if exc.code == 429 and model in MODELS and attempt < 2:
                delay = float(exc.headers.get('Retry-After', '2'))
                if not 0 <= delay <= 30:
                    raise RuntimeError('PAUSE: Decisions rate limit requires a later retry') from None
                time.sleep(delay)
                continue
            if exc.code in (401, 403, 429):
                raise RuntimeError(f'PAUSE: Decisions authentication or usage blocked (HTTP {exc.code})') from None
            if exc.code not in (408, 500, 502, 503, 504) or attempt == 2:
                raise RuntimeError(f'Decisions request failed (HTTP {exc.code})') from None
            time.sleep(2)
        finally:
            (folder / 'attempts.json').write_text(json.dumps(attempts, indent=2), encoding='utf-8')
    (folder / 'stats.json').write_text(json.dumps(dict(
        elapsed_sec=sum(row['elapsed_sec'] for row in attempts), usage=result['usage'],
        cost_usd=result['usage']['input_tokens']*(.01 if model == 'pplx-decider-flash-v1.2'
                 else .02 if model in MODELS else .1)/1000000,
        accepted_names=list(accepted_answers(result['answers'])),
        fallback_names=[q['name'] for q in questions if q['name'] not in accepted_answers(result['answers'])],
    ), indent=2), encoding='utf-8')
    return result


def subtitle_questions(frames: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [dict(type='predicate', name=frame['id'], instructions=
        f'In image {index+1} ({frame["id"]}) ONLY, are actual spoken character dialogue subtitles visibly present? '
        'Count spoken announcements and inner thoughts. Exclude non-spoken captions such as names with dates or times, '
        'locations, menus, item notifications, HUD and FPS. Do not infer presence from neighboring images.')
        for index, frame in enumerate(frames)]


def subtitle_review_inputs(
    pending: list[dict[str, Any]], crops: list[dict[str, Any]],
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], str]:
    """Give each uncertain sample one answer keyed to the full frame, with its crop first."""
    images, questions = [], []
    by_id = {crop['id']: crop for crop in crops}
    for frame in pending:
        key = frame['id']
        images.extend([dict(by_id[key], id=f'{key}-crop'), frame])
        question = (
            f"Images {len(images)-1} (detail) and {len(images)} (full screen) show the SAME instant ({key}). "
            "Is character dialogue visibly subtitled at this instant? Include faint text, inner thoughts and "
            "voiced announcements. Exclude loading tips, HUD, name/date cards and menu text. "
            "Use the detail to read the text and the full screen to identify its role. "
            "Require visible words in this pair even if nearby samples have subtitles."
        )
        questions.append(dict(name=key, type='predicate', instructions=question))
    return images, questions, "Each consecutive crop/full-screen pair is one independent subtitle decision."


def subtitle_edge_checks(observations: list[dict[str, Any]]) -> list[str]:
    """A crop's negative at a dialogue edge must not shorten protection alone."""
    return [row['frame_id'] for index, row in enumerate(observations)
            if row['text_role'] != 'character_dialogue' and (
                (index > 0 and observations[index-1]['text_role'] == 'character_dialogue')
                or (index+1 < len(observations) and observations[index+1]['text_role'] == 'character_dialogue'))]


def relevance_questions(batch: list[dict[str, Any]]) -> list[dict[str, Any]]:
    choices = [dict(value='story_dialogue', description='Scene-specific story, instructions, objectives or consequential interaction.'),
               dict(value='generic_combat_bark', description='Incidental combat cry, taunt or impact reaction during active combat; no scene-specific information.'),
               dict(value='uncertain', description='Evidence insufficient to distinguish.')]
    return [dict(type='choice', name=row['decision_id'], choices=choices, instructions=
        f'Classify ONLY range {row["decision_id"]}, using only its assigned images and surrounding gameplay context. '
        'Reusable content does not require a literal repeated line. A taunt in traversal or a scripted interaction '
        'is not a combat bark. Do not invent story content.') for row in batch]


def relevance_rows(batch: list[dict[str, Any]], accepted: dict[str, Any]) -> list[dict[str, Any]]:
    """Preserve canonical source IDs; descriptions are labels, not invented facts."""
    descriptions = dict(story_dialogue='場面固有の会話・説明', generic_combat_bark='戦闘中の汎用的な掛け声・反応', uncertain='内容の判別が不確か')
    return [dict(decision_id=row['decision_id'], relevance=accepted[row['decision_id']],
                 reason_ja=descriptions[accepted[row['decision_id']]]) for row in batch]
