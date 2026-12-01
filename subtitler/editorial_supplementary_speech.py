"""Project supplementary recognition without replacing canonical voice evidence."""
from copy import deepcopy
from typing import Any

from .planner_speech_evidence import SPEECH_TIMING_POLICY
from .planner_temporal_evidence import aligned_semantic_passages


def recognition_evidence(result: dict[str, Any], binding: dict[str, Any],
                         voices: list[dict[str, Any]]) -> dict[str, Any]:
    """An empty recognition fragment is missing content, not a failed service request."""
    status = result.get('status')
    failures = [d for d in result.get('diagnostics', []) if d.get('code') == 'transcription_failed']
    if status not in ('ok', 'partial', 'failed') or any(
        not any(word in str(d.get('metadata', {}).get('error', '')).lower()
                for word in ('empty transcript', 'untranscribable')) for d in failures
    ) or any(d.get('code') == 'cost_estimate_only' for d in result.get('diagnostics', [])):
        raise RuntimeError('Requested hosted speech request failed; canonical speech preserved')
    if status != 'ok' and not failures:
        raise RuntimeError('Incomplete recognition lacks missing-content diagnostics; canonical speech preserved')
    lo, hi = binding['scope_ms']
    passages = aligned_semantic_passages(deepcopy(result['segments']))
    for row in passages:
        row.update(start_ms=row['start_ms'] + lo, end_ms=row['end_ms'] + lo,
                   exact_quote_authority=False, basis='fresh_bounded_hosted_recognition')
    unknown = []
    if status != 'ok':
        indices = {d.get('region_index') for d in failures}
        unknown = [[max(lo, lo + r['start'] * 1000), min(hi, lo + r['end'] * 1000)]
                   for r in result.get('speech_regions', []) if r.get('index') in indices]
        unknown = [r for r in unknown if r[0] < r[1]] or [[lo, hi]]
    return dict(deepcopy(binding), passages=passages,
                recognition_status='complete' if status == 'ok' else 'incomplete',
                unknown_audio_ms=unknown,
                unknown_audio_basis='Conservative failed parent regions; recovered words may overlap. '
                                    'Exact failed subfragment bounds are unavailable. Unknown is not silence.',
                speech_timing_policy=SPEECH_TIMING_POLICY,
                native_voice_owners=deepcopy([r for r in voices if r['start_ms'] < hi and r['end_ms'] > lo]),
                authority='Recovered words are positive, approximate evidence only. Unrecognized portions '
                          'remain unknown, not absent speech. Canonical native voice bounds are unchanged.')
