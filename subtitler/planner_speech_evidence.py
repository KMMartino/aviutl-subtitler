"""Separate native voice protection from approximate semantic transcript text."""
import math
from copy import deepcopy
from typing import Any


SPEECH_TIMING_POLICY = """protected_audio contains the reconciled native voice intervals used for
the review's voice markers. Their IDs and native source times are shared across stages.
They combine native VAD detections with transcribed speech bounded by local microphone activity.
Semantic passage start_ms/end_ms are approximate transcript context, not continuous audible speech.
assigned_alignment_region_context bounds an unresolved point token to its assigned local region;
it does not establish the word's audible duration or exact cut boundaries.
voice_ids link that context to overlapping native voice markers; overlap does not certify which
words occur in each voice interval. A stretched token or a passage spanning several voice markers
must not turn intervening silence into speech or establish a connection between unrelated remarks.
Missing voice overlap means unresolved timing, not proof of silence. Keep timing warnings visible.
Voice cut envelopes add an explicit safety margin; they do not replace native marker timing.
"""


TIMING_FIELDS = ('timing_basis', 'contains_stretched_token', 'contains_zero_duration_lexical')


def reconcile_speech_timing(speech: dict[str, Any], *,
                            aligned_passages: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    """Link text context to the shared voice records without relocating unverified words.

    Cached evidence can recover lost diagnostics only from an exact matching source passage.
    Bounded re-recognition keeps its own text, timing and diagnostics.
    """
    result = deepcopy(speech)
    originals = {(r['start_ms'], r['end_ms'], r['text']): r for r in aligned_passages or []}
    voices = result['protected_audio']
    ids = [v['id'] for v in voices]
    if len(set(ids)) != len(ids):
        raise ValueError('Native voice IDs must be unique')
    for row in result['semantic_speech']:
        if any(v['source_id'] != row['source_id'] for v in voices):
            raise ValueError('Speech timing links cannot cross sources')
        original = originals.get((row['start_ms'], row['end_ms'], row['text']), {})
        for key in TIMING_FIELDS:
            if key not in row and key in original:
                row[key] = original[key]
        row['voice_ids'] = [v['id'] for v in voices
                            if v['start_ms'] < row['end_ms'] and v['end_ms'] > row['start_ms']]
        row['voice_link_basis'] = 'temporal_overlap_not_word_alignment'
    result['speech_timing_policy'] = SPEECH_TIMING_POLICY
    return result


def speech_timing_context(speech: dict[str, Any], rows: list[dict[str, Any]]) -> dict[str, Any]:
    """Carry complete native records for all supplied text, including exterior context."""
    reconciled = reconcile_speech_timing(dict(speech, semantic_speech=rows))
    wanted = {vid for row in reconciled['semantic_speech'] for vid in row['voice_ids']}
    return dict(semantic_speech=reconciled['semantic_speech'],
                protected_audio=[v for v in reconciled['protected_audio'] if v['id'] in wanted],
                speech_timing_policy=SPEECH_TIMING_POLICY)


def validate_voice_marker_agreement(speech: dict[str, Any], packets: list[dict[str, Any]]) -> None:
    """Refuse review export if native timing diverged from the planner's packets."""
    for packet in packets:
        a, b = packet['scope_ms']
        expected = {v['id']: (v['source_id'], v['start_ms'], v['end_ms'])
                    for v in speech['protected_audio'] if v['start_ms'] < b and v['end_ms'] > a}
        actual = {v['id']: (v['source_id'], v['start_ms'], v['end_ms'])
                  for v in packet['protected_audio']}
        if actual != expected or len(actual) != len(packet['protected_audio']):
            raise ValueError('Review voice markers disagree with planner native voice timing')


def planner_speech_evidence(
    activity: list[dict[str, Any]], semantic: list[dict[str, Any]], *,
    source_id: str, scope_ms: tuple[int, int],
) -> dict[str, Any]:
    a, b = scope_ms
    if not source_id or not 0 <= a < b:
        raise ValueError("Speech evidence needs a native source scope")
    protected = []
    previous = a
    for i, row in enumerate(activity):
        lo, hi = row['start_ms'], row['end_ms']
        if not all(math.isfinite(t) for t in (lo, hi)) or not previous <= lo < hi <= b:
            raise ValueError("Voice ownership must be ordered and inside native scope")
        protected.append(dict(id=f'voice-{i:03}', source_id=source_id,
                              start_ms=lo, end_ms=hi, kind='voice_activity'))
        previous = hi
    meaning = []
    for i, row in enumerate(semantic):
        lo, hi = row['start_ms'], row['end_ms']
        if not all(math.isfinite(t) for t in (lo, hi)) or not a <= lo < hi <= b:
            raise ValueError("Semantic context escapes native scope")
        if not isinstance(row['text'], str) or not row['text'].strip():
            continue
        # Approximate text conveys meaning, never exact word/cut ownership.
        if row.get('source_id', source_id) != source_id:
            raise ValueError('Semantic context belongs to another source')
        meaning.append(dict(id=row.get('id', f'meaning-{i:03}'), source_id=source_id,
                            start_ms=lo, end_ms=hi, text=row['text'],
                            **{k: row[k] for k in TIMING_FIELDS if k in row},
                            kind='approximate_transcript', exact_quote_authority=False))
    if len({r['id'] for r in meaning}) != len(meaning):
        raise ValueError('Semantic IDs must be unique')
    return reconcile_speech_timing(dict(protected_audio=protected, semantic_speech=meaning, local_words=[]))
