"""Source-timed evidence contracts for content analysis operations.

Coordinates use milliseconds on the original source timeline. Subtitle-only
conversion retains display timing; editorial callers must use the aligned
adapter to recover speech timing while retaining the complete raw text.
"""

from dataclasses import dataclass
from pathlib import Path

from .timed_text import load_timed_text


@dataclass(frozen=True)
class TranscriptEvidence:
    start_ms: int
    end_ms: int
    text: str


@dataclass(frozen=True)
class VisualEvidence:
    start_ms: int
    end_ms: int
    description: str
    tags: tuple[str, ...] = ()
    confidence: float = 0.0
    motion_level: float | None = None
    visual_category: str = "other"
    observed_label: str = ""


def load_transcript_evidence(document_path: Path) -> list[TranscriptEvidence]:
    """Adapt validated source-timed text into the editorial evidence model."""
    document = load_timed_text(document_path, require_complete_raw=True)
    return [
        TranscriptEvidence(round(span.start_sec * 1000), round(span.end_sec * 1000), span.text.strip())
        for span in document.spans
        if span.text.strip() and round(span.end_sec * 1000) > round(span.start_sec * 1000)
    ]


def load_aligned_transcript_evidence(document_path: Path, transcript_path: Path) -> list[TranscriptEvidence]:
    """Use subtitle text/grouping with source alignment, not display timing."""
    from .editorial_analysis import build_utterance_groups
    from .editorial_speech import restore_speech_timing
    from .transcript_document import load_transcript_document

    # Display fragments can be a lone zero-duration aligned character. Retain
    # the existing meaning groups rather than inventing timing for that fragment.
    rows = restore_speech_timing(build_utterance_groups(load_transcript_evidence(document_path)),
                                 load_transcript_document(transcript_path))
    return [TranscriptEvidence(row['start_ms'], row['end_ms'], row['text']) for row in rows]
