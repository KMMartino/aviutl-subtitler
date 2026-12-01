"""Refine executable narration joins while freezing the broader editorial plan."""
from __future__ import annotations

import copy
import json
import time
from dataclasses import asdict
from pathlib import Path
from typing import Any

from .api_usage import ApiUsageLedger
from .artifact_io import write_json_artifact
from .editorial_join_review import PROMPT, SCHEMA, apply_review, review_packet
from .editorial_project import EDITORIAL_STAGE_VERSIONS
from .editorial_selection_exo import write_selection_exos
from .editorial_timing import inspect_timing
from .errors import SubtitlerError
from .hosted_inspection import HostedInspectionProvider
from .operation_store import OperationStore, content_digest
from .transcript_document import load_transcript_document
from .transcript_normalizer import is_non_spoken_text


def subdivide_join_units(plan: dict[str, Any], evidence: dict[str, Any], clips: list[dict[str, Any]],
                         handles: list[int]) -> tuple[dict[str, Any], dict[str, Any]]:
    """Add choices only at retained narration edges, remapping references losslessly."""
    windows = []
    for i, clip in enumerate(clips):
        if clip['decision'] != 'keep':
            continue
        if i and clips[i-1]['decision'] == 'condense':
            windows.append((clip['start_ms'], min(clip['end_ms']-1000, clip['start_ms']+15000)))
        if i+1 < len(clips) and clips[i+1]['decision'] == 'condense':
            windows.append((max(clip['start_ms']+1000, clip['end_ms']-15000), clip['end_ms']))
    result, updated = copy.deepcopy(plan), copy.deepcopy(evidence)
    units: list[dict[str, Any]] = []
    mapping: dict[str, list[str]] = {}
    for old in evidence['units']:
        points = [old['start_ms']]
        for point in sorted(set(handles)):
            if (points[-1]+200 <= point <= old['end_ms']-200
                    and any(a < point < b for a, b in windows)):
                points.append(point)
        points.append(old['end_ms'])
        children = []
        for a, b in zip(points, points[1:]):
            uid = f'j{len(units):04}'
            units.append({**old, 'unit_id': uid, 'start_ms': a, 'end_ms': b})
            children.append(uid)
        mapping[old['unit_id']] = children
    for section in result['sections']:
        section['first_unit'] = mapping[section['first_unit']][0]
        section['last_unit'] = mapping[section['last_unit']][-1]
        for retained in section.get('retained_ranges', []):
            retained['first_unit'] = mapping[retained['first_unit']][0]
            retained['last_unit'] = mapping[retained['last_unit']][-1]
        for shot in section['shots']:
            children = mapping[shot['unit_id']]
            if len(children) != 1:
                raise SubtitlerError('Join refinement must not subdivide narration footage')
            shot['unit_id'] = children[0]
        section['dependencies'] = [{**dependency, 'unit_id': uid}
            for dependency in section['dependencies'] for uid in mapping[dependency['unit_id']]]
    updated['units'] = units
    updated['fine_join_handles'] = True
    return result, updated


def refine_selection(source: dict[str, Any], baseline_path: Path, workspace: Path, model: str) -> dict[str, Any]:
    from .editorial_selection import timeline, validate_plan

    baseline = json.loads(baseline_path.read_text(encoding='utf-8'))
    if baseline['status'] != 'complete' or baseline['identity']['source_fingerprint'] != source['fingerprint']:
        raise SubtitlerError('Join refinement requires a completed selection for this exact source')
    if len(baseline['windows']) != 1:
        raise SubtitlerError('Refine one preserved selection window at a time')
    window, evidence = baseline['windows'][0], baseline['identity']['packets'][0]
    document = load_transcript_document(Path(source['stages']['transcription']['output']['transcript_path']))
    if any(s.get('transcript_revision') != document.revision_id for s in evidence['speech']):
        raise SubtitlerError('Join refinement needs speech evidence from the current aligned transcript')
    timing = inspect_timing(Path(source['audio_path']), evidence['start_ms'], evidence['end_ms'], minimum_quiet_ms=500)
    activity = [(round(v.start*1000), round(v.end*1000)) for v in document.backend.raw_vad_speech_intervals]
    if not activity:
        raise SubtitlerError('Fine join handles require independent speech detection')
    handles = [p for core in timing['quiet_cores'] for p in core if not any(a < p < b for a, b in activity)]
    plan, refined = subdivide_join_units(window['plan'], evidence, window['clips'], handles)
    refined['acoustic_timing'] = timing
    # The saved preview's outer bounds are fixed inputs to this local pass.
    # Protect every interior detected speech interval; do not treat this as a
    # reassessment of the outer excerpt boundaries or their context.
    refined['protected_speech'] = [*timing['protected_sound'], *(
        (max(a, evidence['start_ms']), min(b, evidence['end_ms'])) for a, b in activity
        if a < evidence['end_ms'] and evidence['start_ms'] < b)]
    refined['join_scope'] = 'Narration-adjacent interior joins only; outer excerpt boundaries are preserved.'
    tokens = document.aligned_tokens()
    for unit in refined['units']:
        # CTC can stretch a letter across silence. Do not show that letter in a
        # silent candidate merely because the untrimmed token envelope overlaps.
        words = []
        local_activity = [(a, b) for a, b in activity if a < unit['end_ms'] and unit['start_ms'] < b]
        for token in tokens:
            a, b = round(token.start*1000), round(token.end*1000)
            if a >= unit['end_ms'] or b < unit['start_ms']:
                continue
            if is_non_spoken_text(token.text):
                if unit['start_ms'] <= a < unit['end_ms']:
                    words.append(token.text)
                continue
            if any(max(a, x, unit['start_ms']) < min(b, y, unit['end_ms']) for x, y in local_activity):
                words.append(token.text)
        unit['aligned_text'] = ''.join(words)
        unit['quiet_only'] = any(a <= unit['start_ms'] and unit['end_ms'] <= b for a, b in timing['quiet_cores'])
    plan = validate_plan(plan, refined)
    before = timeline(plan, refined)
    def ranges(clips: list[dict[str, Any]]) -> list[tuple[Any, ...]]:
        return [(c['section'], c['decision'], c['start_ms'], c['end_ms']) for c in clips]
    if ranges(before) != ranges(window['clips']):
        raise SubtitlerError('Adding join handles changed the preserved edit')
    inputs = review_packet(plan, before, refined)
    identity = {'version': 1, 'boundary_version': EDITORIAL_STAGE_VERSIONS['action_planning'],
                'source_fingerprint': source['fingerprint'], 'baseline_revision': baseline['revision'],
                'baseline_digest': content_digest(baseline), 'model': model, 'reasoning_effort': 'low',
                'prompt': PROMPT, 'packets': [refined], 'review_inputs': inputs}
    revision = content_digest(identity)
    workspace.mkdir(parents=True, exist_ok=True)
    write_json_artifact(workspace/'01-acoustic-timing.json', timing)
    usage = ApiUsageLedger()
    store = OperationStore(workspace/'operations'/revision, revision, usage)
    provider = HostedInspectionProvider(usage, workspace/'requests')
    artifact: dict[str, Any] = {'identity': identity, 'revision': revision, 'status': 'in_progress', 'windows': [],
        'upstream_recorded_cost_usd': baseline['upstream_recorded_cost_usd'],
        'preserved_selection_cost_usd': baseline['api_cost_usd']}
    started = time.monotonic()
    try:
        print(f'Refining saved narration joins; {len(inputs["targets"])} targets; no selection regeneration.', flush=True)
        review = store.execute('refine_narration_joins', 1, inputs,
            lambda: provider.inspect(operation='refine_narration_joins', model=model,
                prompt=PROMPT+'\n'+json.dumps(inputs, ensure_ascii=False), schema=SCHEMA,
                max_output_tokens=3000, reasoning_effort='low'), lambda raw: raw)
        result = validate_plan(apply_review(plan, before, refined, review), refined)
        clips = timeline(result, refined)
        # Dependency restoration is not allowed to silently turn local polish
        # into a new broad edit. Surface the conflict for upstream correction.
        if len(clips) != len(before) or any(
            (a['section'], a['decision']) != (b['section'], b['decision'])
            or b['start_ms'] < a['start_ms'] or b['end_ms'] > a['end_ms']
            or a['decision'] == 'condense' and (a['start_ms'], a['end_ms']) != (b['start_ms'], b['end_ms'])
            for a, b in zip(before, clips)):
            raise SubtitlerError('Join refinement changed broader treatment or restored omitted material')
        outputs = write_selection_exos(workspace/'01', source, refined, result, clips)
        artifact['windows'] = [{**window, 'plan': result, 'clips': clips, 'outputs': outputs,
            'output_ms': sum(c['end_ms']-c['start_ms'] for c in clips), 'elapsed_sec': time.monotonic()-started}]
        artifact['status'] = 'complete'
    except BaseException as exc:
        artifact.update(status='failed', error=str(exc))
        raise
    finally:
        artifact.update(api_cost_usd=usage.total_cost_usd, incremental_cost_usd=usage.total_cost_usd,
                        api_usage=[asdict(row) for row in usage.rows], elapsed_sec=time.monotonic()-started)
        write_json_artifact(workspace/'selection.json', artifact)
    return artifact
