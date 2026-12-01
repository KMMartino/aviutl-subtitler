"""Attach machine vocabulary to a bounded hosted recognition request."""
from dataclasses import replace
from typing import Any

from .scoped_game_terms import scoped_term_hints
from .transcription_backend import TranscriptionRequest


def with_scoped_machine_terms(
    request: TranscriptionRequest, entries: list[dict[str, Any]], *,
    source_id: str, scope_ms: tuple[int, int],
) -> TranscriptionRequest:
    if abs((scope_ms[1] - scope_ms[0]) / 1000 - request.duration_sec) > .001:
        raise ValueError("Vocabulary scope must match the complete native request")
    hints = scoped_term_hints(entries, source_id=source_id, scope_ms=scope_ms,
                              evidence_margin_ms=30000)
    existing = {entry.term for entry in request.glossary}
    added = [entry for entry in hints if entry.term not in existing]
    return replace(request, glossary=[*request.glossary, *added], metadata={
        **request.metadata, "machine_vocabulary_scope": {
            "source_id": source_id, "scope_ms": list(scope_ms),
            "terms": [entry.term for entry in added], "human_corrections_used": False,
        },
    })
