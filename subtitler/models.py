"""Shared data structures."""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Literal


@dataclass
class AudioChunk:
    index: int
    start: float
    end: float
    samples: Any
    wav_path: Path | None = None
    vad_activation: float = 0.0
    vad_peak: float = 0.0
    vad_group_index: int | None = None


@dataclass
class TranscriptChunk:
    chunk: AudioChunk
    text: str
    error: str = ""
    tokens: list["AlignedToken"] = field(default_factory=list)


@dataclass
class AlignedToken:
    text: str
    start: float
    end: float
    kind: Literal["word", "char", "token"] = "token"
    metadata: dict[str, Any] = field(default_factory=dict)


@dataclass
class AlignedChunk:
    chunk: AudioChunk
    text: str
    tokens: list[AlignedToken]
    fallback: bool = False


@dataclass
class Subtitle:
    start_time: float
    end_time: float
    text: str
    tokens: list[AlignedToken] = field(default_factory=list)
    alignment_fallback: bool = False
    chain_index: int | None = None
    chain_part_index: int | None = None
    cleanup_group_index: int | None = None
    split_source: str = ""
    timing_adjustment: str = "none"
    outline_color: str | None = None


@dataclass
class ExoMarker:
    start_time: float
    end_time: float
    text: str = ""
    group_id: int | None = None
    is_cut: bool = False


@dataclass
class ChapterSuggestion:
    start_subtitle_index: int
    end_subtitle_index: int
    title: str
    previous_topic: str = ""
    next_topic: str = ""


@dataclass
class MisTranscriptionFlag:
    line_number: int
    text: str
    reason: str = ""
    severity: str = "medium"


@dataclass
class ExoSettings:
    width: int = 2560
    height: int = 1440
    rate: int = 60
    scale: int = 1
    audio_rate: int = 48000
    audio_ch: int = 2
    font: str = "M+ 2p heavy"
    font_size: int = 60
    text_color: str = "ffffff"
    y_position: float = 717.0

    @property
    def layout_scale(self) -> float:
        """Scale design pixels from the original 2560x1440 layout."""
        return self.height / 1440.0


@dataclass(frozen=True)
class ExoMediaSegment:
    output_start_frame: int
    output_end_frame: int
    source_start_frame: int
    group_id: int


@dataclass(frozen=True)
class ExoMediaPlan:
    source_path: Path
    segments: list[ExoMediaSegment]


@dataclass(frozen=True)
class ExoCompositeMediaClip:
    video_path: Path
    audio_path: Path
    segment: ExoMediaSegment
    overlay_video_path: Path | None = None
    overlay_audio_path: Path | None = None
    video_crop: tuple[int, int, int, int] | None = None
    video_scale_percent: float = 100.0
    video_x: float = 0.0
    video_y: float = 0.0
    overlay_crop: tuple[int, int, int, int] | None = None
    overlay_scale_percent: float = 100.0
    overlay_x: float = 0.0
    overlay_y: float = 0.0
    overlay_audio_volume: float = 100.0


@dataclass(frozen=True)
class BrollPlacement:
    id: str
    asset_id: str
    asset_path: Path
    media_kind: Literal["video", "image"]
    output_start_frame: int
    output_end_frame: int
    source_start_frame: int
    confidence: float
    reason: str
    description: str = ""
    has_audio: bool = False
    scale_percent: float = 100.0
    display_mode: Literal["cover", "contain", "overlay"] = "cover"


@dataclass
class SplitPlanResult:
    selected_ids: list[str] | None
    candidate_ids: list[str] = field(default_factory=list)
    raw_line_count: int = 0
    valid_id_count: int = 0
    accepted: bool = False
    reject_reason: str = "none"
    input_text: str = ""
    raw_response: str = ""
    parsed_ids: list[str] = field(default_factory=list)
    sentence_break_count: int = 0
    connective_break_count: int = 0
    request_attempts: list[dict[str, Any]] = field(default_factory=list)
