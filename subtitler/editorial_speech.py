"""Recover editorial speech timing from text-linked alignment, never display holds."""
from __future__ import annotations

from typing import Any

from .errors import SubtitlerError
from .transcript_document import TranscriptDocument
from .transcript_normalizer import is_non_spoken_text


def _compact(text: str) -> str:
    return ''.join(text.split())


def restore_speech_timing(rows: list[dict[str, Any]], document: TranscriptDocument) -> list[dict[str, Any]]:
    """Preserve ordered text/grouping, replace display coordinates with lexical anchors.

    Exact full-stream matching disambiguates repeated phrases without trusting the
    broken display timestamps. Unpadded VAD trims alignment's silence tails only
    after text has established the correct interval. Neither VAD nor energy can
    associate words with an arbitrary neighboring sound.
    """
    if any(s.fallback_timing or not s.tokens for s in document.backend.segments if s.text.strip()):
        raise SubtitlerError('Editorial speech timing requires complete token alignment; realign the transcript')
    tokens = document.aligned_tokens()
    stream, owners = [], []
    for index, token in enumerate(tokens):
        text = _compact(token.text)
        stream.append(text)
        owners.extend([index] * len(text))
    if ''.join(_compact(row['text']) for row in rows) != ''.join(stream):
        raise SubtitlerError('Editorial text does not exactly match the aligned transcript; reconcile text before retiming')
    activity = sorted((round(v.start * 1000), round(v.end * 1000))
                      for v in document.backend.raw_vad_speech_intervals)
    result: list[dict[str, Any]] = []
    cursor = 0
    for row in rows:
        end = cursor + len(_compact(row['text']))
        indices = list(dict.fromkeys(owners[cursor:end]))
        cursor = end
        lexical = [i for i in indices if not is_non_spoken_text(tokens[i].text)]
        if not lexical:
            # Standalone punctuation is meaning, not an independently audible span.
            result.append({**row, 'speech_spans': [], 'timing_basis': 'punctuation_only'})
            continue
        start_ms = round(min(tokens[i].start for i in lexical) * 1000)
        end_ms = round(max(tokens[i].end for i in lexical) * 1000)
        if start_ms >= end_ms:
            raise SubtitlerError('Editorial phrase has no usable lexical alignment; realign the transcript')
        spans = [(max(start_ms, a), min(end_ms, b)) for a, b in activity
                 if a < end_ms and start_ms < b]
        # Missing VAD support is not permission to relocate text or discard it.
        if not spans:
            spans = [(start_ms, end_ms)]
        result.append({**row, 'start_ms': spans[0][0], 'end_ms': spans[-1][1],
                       'speech_spans': [{'start_ms': a, 'end_ms': b} for a, b in spans],
                       'timing_basis': 'aligned_text_and_raw_vad' if activity and any(
                           a < end_ms and start_ms < b for a, b in activity) else 'aligned_text',
                       'transcript_revision': document.revision_id,
                       'source_token_range': [indices[0], indices[-1] + 1]})
    return result
