"""Sampled visual analysis for media-library assets."""

from __future__ import annotations

import argparse
import base64
import json
import math
import subprocess
import tempfile
import threading
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict, dataclass, field, replace
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Literal, Protocol, Sequence

import numpy as np

from .api_costs import token_cost
from .env import load_env_file
from .errors import ModelLoadError, SubtitlerError
from .editorial_locale import output_language_instruction
from .external_transcribers import require_api_key
from .hosted_http import request_json
from .model_prompts import MEDIA_ANALYSIS_SYSTEM_PROMPT, MEDIA_BOUNDARY_SYSTEM_PROMPT


DETAIL_MULTIPLIERS = {
    "simple": 1,
    "medium": 2,
    "detailed": 5,
    "precise": 10,
}
DETAIL_OPTIONS = (*DETAIL_MULTIPLIERS, "probe")
MAX_COARSE_PROBES = 100
MIN_TRANSITION_BUDGET = 16
MAX_TRANSITION_BUDGET = 96
MAX_FRAME_EXTRACTION_WORKERS = 4
SECONDS_PER_TRANSITION = 150.0
PROMPT_VERSION = "media-analysis-v15-preserve-range-overflow"
BROLL_PROMPT_VERSION = "broll-analysis-v17-preserve-range-overflow"
RESULT_PREFIX = "@@SUBUTL_MEDIA_ANALYSIS@@"
MEDIA_ANALYSIS_MAX_OUTPUT_TOKENS = 16_384
BOUNDARY_ANALYSIS_MAX_OUTPUT_TOKENS = 8_192
_DIAGNOSTIC_WRITE_LOCK = threading.Lock()


class MediaAnalysisResponseError(SubtitlerError):
    """The model response could not safely produce a complete media analysis."""


_RANGE_SCHEMA = {
    "type": "object",
    "properties": {
        "start_index": {"type": "integer"},
        "end_index": {"type": "integer"},
        "description": {"type": "string"},
        "observed_label": {"type": "string"},
        "tags": {"type": "array", "items": {"type": "string"}},
        "confidence": {"type": "number"},
        "motion_level": {"type": "number"},
        "visual_category": {"type": "string"},
        "suitability": {"type": "string"},
        "handoff_required": {"type": "boolean"},
        "handoff_reason": {"type": "string"},
    },
    "required": [
        "start_index", "end_index", "description", "observed_label", "tags", "confidence",
        "motion_level", "visual_category", "suitability", "handoff_required",
        "handoff_reason",
    ],
    "additionalProperties": False,
}
MEDIA_ANALYSIS_RESPONSE_SCHEMA = {
    "type": "object",
    "properties": {
        "description": {"type": "string"},
        "tags": {"type": "array", "items": {"type": "string"}},
        "ranges": {"type": "array", "items": _RANGE_SCHEMA},
    },
    "required": ["description", "tags", "ranges"],
    "additionalProperties": False,
}
BOUNDARY_ANALYSIS_RESPONSE_SCHEMA = {
    "type": "object",
    "properties": {
        "decisions": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "boundary_index": {"type": "integer"},
                    "probe_position": {"type": "integer"},
                    "scene": {"type": "string", "enum": ["left", "right", "new"]},
                    "scene_id": {"type": "string"},
                    "description": {"type": "string"},
                    "observed_label": {"type": "string"},
                    "visual_category": {"type": "string"},
                    "suitability": {"type": "string"},
                    "tags": {"type": "array", "items": {"type": "string"}},
                    "confidence": {"type": "number"},
                    "motion_level": {"type": "number"},
                },
                "required": [
                    "boundary_index", "probe_position", "scene", "scene_id", "description", "observed_label",
                    "visual_category", "suitability", "tags", "confidence", "motion_level",
                ],
                "additionalProperties": False,
            },
        }
    },
    "required": ["decisions"],
    "additionalProperties": False,
}


@dataclass(frozen=True)
class VisualSample:
    index: int
    timestamp_sec: float
    jpeg_path: Path


@dataclass(frozen=True)
class SamplingPlan:
    coarse_count: int
    adaptive: bool
    breakpoint_precision_sec: float | None
    refinement_rounds: int
    max_boundaries: int


@dataclass(frozen=True)
class BoundaryProbe:
    boundary_index: int
    probe_position: int
    timestamp_sec: float
    jpeg_path: Path
    left_description: str
    left_category: str
    right_description: str
    right_category: str


@dataclass
class BoundaryBracket:
    coarse_boundary_index: int
    boundary_index: int
    left_sec: float
    right_sec: float
    left_range: AnalyzedRange
    right_range: AnalyzedRange


@dataclass(frozen=True)
class BoundaryClassification:
    scene: str
    scene_id: str = ""
    description: str = ""
    tags: tuple[str, ...] = ()
    confidence: float = 0.7
    motion_level: float | None = None
    visual_category: str = "other"
    suitability: str = ""
    observed_label: str = ""


@dataclass(frozen=True)
class RefinedBoundary:
    coarse_boundary_index: int
    timestamp_sec: float
    left_range: AnalyzedRange
    right_range: AnalyzedRange


@dataclass(frozen=True)
class AnalyzedRange:
    start_index: int
    end_index: int
    description: str
    tags: list[str]
    confidence: float
    motion_level: float | None
    visual_category: str
    suitability: str
    observed_label: str = ""
    handoff_required: bool = False
    handoff_reason: str = ""


@dataclass(frozen=True)
class AnalysisSegment:
    start_ms: int
    end_ms: int
    description: str
    tags: list[str]
    confidence: float
    motion_level: float | None
    visual_category: str
    suitability: str
    observed_label: str = ""
    handoff_required: bool = False
    handoff_reason: str = ""

    evidence_spacing_sec: float = 0.0


@dataclass(frozen=True)
class MediaAnalysisResult:
    description: str
    tags: list[str]
    segments: list[AnalysisSegment]
    provider: str
    model: str
    prompt_version: str
    sample_count: int
    input_tokens: int
    output_tokens: int
    cost_usd: float
    frame_differences: list[dict[str, Any]] = field(default_factory=list)


class MediaAnalysisProvider(Protocol):
    provider: str
    model: str

    def analyze(self, samples: Sequence[VisualSample], media_kind: str, title: str, max_ranges: int) -> tuple[str, list[str], list[AnalyzedRange], int, int]: ...

    def refine_boundaries(self, probes: Sequence[BoundaryProbe]) -> tuple[dict[tuple[int, int], BoundaryClassification], int, int]: ...


class OpenAIMediaAnalysisProvider:
    provider = "openai"
    prompt_version = BROLL_PROMPT_VERSION

    def __init__(
        self,
        model: str,
        api_key: str | None = None,
        *,
        editorial_context: str = "",
        output_locale: str = "en",
        reasoning_effort: str = "low",
        diagnostics_path: Path | None = None,
    ) -> None:
        self.model = model
        self.api_key = api_key or require_api_key("OPENAI_API_KEY")
        self.editorial_context = editorial_context.strip()[:12000]
        self.output_locale = output_locale
        self.diagnostics_path = diagnostics_path
        self.reasoning_effort = (
            reasoning_effort
            if reasoning_effort in {"none", "low", "medium", "high", "xhigh", "max"}
            else "low"
        )

    def analyze(
        self,
        samples: Sequence[VisualSample],
        media_kind: str,
        title: str,
        max_ranges: int,
    ) -> tuple[str, list[str], list[AnalyzedRange], int, int]:
        content: list[dict[str, Any]] = [
            {
                "type": "input_text",
                "text": self._analysis_instruction(media_kind, title, max_ranges),
            }
        ]
        for sample in samples:
            encoded = base64.b64encode(sample.jpeg_path.read_bytes()).decode("ascii")
            content.append(
                {
                    "type": "input_text",
                    "text": f"Sample index {sample.index}, timestamp {sample.timestamp_sec:.3f} seconds.",
                }
            )
            content.append(
                {
                    "type": "input_image",
                    "image_url": f"data:image/jpeg;base64,{encoded}",
                    "detail": "low",
                }
            )
        data = request_json(
            "POST",
            "https://api.openai.com/v1/responses",
            {
                "model": self.model,
                "instructions": MEDIA_ANALYSIS_SYSTEM_PROMPT,
                "reasoning": {"effort": self.reasoning_effort},
                "input": [{"role": "user", "content": content}],
                "max_output_tokens": MEDIA_ANALYSIS_MAX_OUTPUT_TOKENS,
                "text": {
                    "format": {
                        "type": "json_schema",
                        "name": "media_analysis",
                        "strict": True,
                        "schema": MEDIA_ANALYSIS_RESPONSE_SCHEMA,
                    }
                },
            },
            ModelLoadError,
            "OpenAI media analysis failed",
            headers={"Authorization": f"Bearer {self.api_key}", "Content-Type": "application/json"},
            timeout_sec=300.0,
        )
        text = _response_text(data)
        self._record_response("analysis", data, text)
        text = _structured_response_text(data, "Media analysis")
        parsed = _json_object(text)
        ranges = _parse_ranges(parsed.get("ranges"), len(samples))
        usage = data.get("usage") or {}
        return (
            str(parsed.get("description") or "").strip()[:4000],
            _tags(parsed.get("tags")),
            ranges,
            int(usage.get("input_tokens") or 0),
            int(usage.get("output_tokens") or 0),
        )

    def _analysis_instruction(self, media_kind: str, title: str, max_ranges: int) -> str:
        return (
                    "Task: analyze every labeled sample as an editor searching for useful B-roll. "
                    "Keep the overall description to 1–3 short factual sentences (roughly 35 words maximum): "
                    "identified title/subject, asset type, and whether gameplay is actually present. "
                    "Example, only if supported: 'Concord announcement trailer. Cinematic concept trailer; no gameplay shown.' "
                    "Do not describe mood, polish, color, incidental decor, or imagined editing uses. "
                    "For images, identify the subject and asset type with the same brevity. "
                    "For video, produce broad B-roll usage sections, not a shot list or object inventory. "
                    "Default to one section for continuous footage of the same usable type. Split only when an editor "
                    "would select the next section for a materially different purpose: gameplay versus cinematic, "
                    "gameplay: traversal versus gameplay: boss battle, presenter versus clean footage, or an ending card. "
                    "Within gameplay, individual dodges, attacks, pickups, rooms, and camera changes are not new sections. "
                    "Within a cinematic trailer, scenery, props, burgers, storage compartments, and camera cuts are "
                    "all part of the same cinematic trailer section, not separate labels, descriptions, or tags. "
                    "Group consecutive rating, publisher, and studio logos as opening cards. Separate an ending card "
                    "when it establishes a title, release date, or supported platforms; put those facts in its description. "
                    "observed_label must name the broad usable section, for example 'Cinematic trailer', "
                    "'Gameplay', 'Gameplay: traversal', 'Gameplay: boss battle', 'In-game cinematic', or 'Release/platform card'. "
                    "Use a subtype only when supported by sustained activity; otherwise use 'Gameplay'. "
                    "description adds at most one short factual sentence (usually under 15 words) that changes selection. "
                    "Leave it empty if the label suffices. Omit incidental objects, decorative detail, and repeated labels. "
                    "Tags likewise describe game identity, platforms, broad footage type or sustained activity, not props "
                    "or momentary actions. Suitability is a brief selection constraint (e.g. presenter overlay) or empty. "
                    f"Use at most {max_ranges} ranges; this is a ceiling, never a target. A short cinematic announcement "
                    "may need only opening cards, cinematic trailer, and ending card. Continuous gameplay can be one range. "
                    "Changing shots or elapsed time alone must never force a split. "
                    "Cover the sampled timeline in chronological order. Leave ownership and usage rights "
                    "unassessed. Set handoff_required=false and handoff_reason to an empty string; downstream "
                    "editorial handoff is reserved for the long-form editorial provider. Completion means every "
                    "sample index is covered exactly once by the ordered "
                    "ranges, the overall summary reflects the complete asset, and the response matches the "
                    "provided schema. "
                    f"Media kind: {media_kind}. Filename title: {title}. "
                    + (
                        f"Project/game context: {self.editorial_context}. "
                        if self.editorial_context
                        else ""
                    )
                    + output_language_instruction(self.output_locale)
                    + " Each following image is labeled with its sample index and timestamp."
        )

    def refine_boundaries(
        self,
        probes: Sequence[BoundaryProbe],
    ) -> tuple[dict[tuple[int, int], BoundaryClassification], int, int]:
        content: list[dict[str, Any]] = [
            {
                "type": "input_text",
                "text": self._boundary_instruction(),
            }
        ]
        for probe in probes:
            encoded = base64.b64encode(probe.jpeg_path.read_bytes()).decode("ascii")
            content.append(
                {
                    "type": "input_text",
                    "text": (
                        f"Boundary {probe.boundary_index}, probe {probe.probe_position} at "
                        f"{probe.timestamp_sec:.3f}s. "
                        f"LEFT [{probe.left_category}]: {probe.left_description}. "
                        f"RIGHT [{probe.right_category}]: {probe.right_description}."
                    ),
                }
            )
            content.append(
                {
                    "type": "input_image",
                    "image_url": f"data:image/jpeg;base64,{encoded}",
                    "detail": "low",
                }
            )
        data = request_json(
            "POST",
            "https://api.openai.com/v1/responses",
            {
                "model": self.model,
                "instructions": MEDIA_BOUNDARY_SYSTEM_PROMPT,
                "reasoning": {"effort": self.reasoning_effort},
                "input": [{"role": "user", "content": content}],
                "max_output_tokens": BOUNDARY_ANALYSIS_MAX_OUTPUT_TOKENS,
                "text": {
                    "format": {
                        "type": "json_schema",
                        "name": "media_boundaries",
                        "strict": True,
                        "schema": BOUNDARY_ANALYSIS_RESPONSE_SCHEMA,
                    }
                },
            },
            ModelLoadError,
            "OpenAI boundary refinement failed",
            headers={"Authorization": f"Bearer {self.api_key}", "Content-Type": "application/json"},
            timeout_sec=300.0,
        )
        response_text = _response_text(data)
        self._record_response("boundary_refinement", data, response_text)
        response_text = _structured_response_text(data, "Media boundary refinement")
        parsed = _json_object(response_text)
        decisions: dict[tuple[int, int], BoundaryClassification] = {}
        valid_probes = {(probe.boundary_index, probe.probe_position) for probe in probes}
        raw_decisions = parsed.get("decisions")
        if isinstance(raw_decisions, list):
            for item in raw_decisions:
                if not isinstance(item, dict):
                    continue
                try:
                    boundary_index = int(item.get("boundary_index"))
                    probe_position = int(item.get("probe_position"))
                except (TypeError, ValueError):
                    continue
                key = (boundary_index, probe_position)
                scene = str(item.get("scene") or "").strip().lower()
                if key not in valid_probes or scene not in {"left", "right", "new"}:
                    continue
                decisions[key] = BoundaryClassification(
                    scene=scene,
                    scene_id=str(item.get("scene_id") or "").strip()[:80],
                    description=str(item.get("description") or "").strip()[:1000],
                    tags=tuple(_tags(item.get("tags"))),
                    confidence=_unit_float(item.get("confidence")) or 0.7,
                    motion_level=_optional_unit_float(item.get("motion_level")),
                    visual_category=str(item.get("visual_category") or "other").strip()[:80],
                    suitability=str(item.get("suitability") or "").strip()[:1000],
                    observed_label=str(item.get("observed_label") or "").strip()[:80],
                )
        usage = data.get("usage") or {}
        return (
            decisions,
            int(usage.get("input_tokens") or 0),
            int(usage.get("output_tokens") or 0),
        )

    def _record_response(self, operation: str, data: dict[str, Any], content: str) -> None:
        if self.diagnostics_path is None:
            return
        record = {
            "recorded_at_utc": datetime.now(timezone.utc).isoformat(),
            "operation": operation,
            "model": self.model,
            "status": data.get("status"),
            "incomplete_details": data.get("incomplete_details"),
            "usage": data.get("usage"),
            "response_content": content,
        }
        self.diagnostics_path.parent.mkdir(parents=True, exist_ok=True)
        with _DIAGNOSTIC_WRITE_LOCK, self.diagnostics_path.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(record, ensure_ascii=False) + "\n")

    def _boundary_instruction(self) -> str:
        return (
            "Task: refine boundaries between broad B-roll usage sections, never individual shots. "
            "Classify every ordered probe as left, right, or new by usable footage type or sustained gameplay activity. "
            "Camera cuts, props, scenery, individual actions, and individual opening logos do not create a new section. "
            "A new section requires a materially different selection purpose, such as gameplay: traversal becoming "
            "gameplay: boss battle, a cinematic becoming gameplay, or an ending release/platform card. "
            "Reuse the same short scene_id for probes in the same new section. "
            "Use a broad observed_label such as 'Cinematic trailer' or 'Gameplay: traversal'. "
            "description is at most one short factual selection detail, or empty if the label suffices. "
            "Do not inventory objects or momentary actions in descriptions or tags. Suitability is a concrete "
            "selection constraint or empty. Cover every probe and return the provided schema. "
            + output_language_instruction(self.output_locale)
        )



def analyze_media(
    *,
    media_path: Path,
    media_kind: Literal["video", "image"],
    duration_sec: float | None,
    detail: str = "simple",
    ffmpeg: str,
    provider: MediaAnalysisProvider,
    start_sec: float = 0.0,
    end_sec: float | None = None,
    sampling_scale: float = 1.0,
    max_ranges: int | None = None,
    include_frame_differences: bool = True,
) -> MediaAnalysisResult:
    if not media_path.is_file():
        raise SubtitlerError(f"Media asset no longer exists: {media_path}")
    analysis_start, analysis_end = _analysis_bounds(duration_sec, start_sec, end_sec, media_kind)
    analysis_duration = analysis_end - analysis_start if media_kind == "video" else duration_sec
    with tempfile.TemporaryDirectory(prefix="subutl_analysis_") as temp_name:
        output_dir = Path(temp_name)
        plan = _sampling_plan(analysis_duration, detail, sampling_scale)
        samples = sample_media(
            media_path,
            media_kind=media_kind,
            duration_sec=duration_sec,
            detail=detail,
            ffmpeg=ffmpeg,
            output_dir=output_dir,
            start_sec=analysis_start,
            end_sec=analysis_end,
            sampling_scale=sampling_scale,
        )
        range_limit = max(1, int(max_ranges)) if max_ranges is not None else plan.max_boundaries + 1
        description, tags, ranges, input_tokens, output_tokens = provider.analyze(
            samples,
            media_kind,
            media_path.stem,
            range_limit,
        )
        frame_differences: list[dict[str, Any]] = []
        if include_frame_differences:
            try:
                frame_differences = compare_visual_samples(
                    samples, ffmpeg=ffmpeg, output_dir=output_dir
                )
            except (OSError, subprocess.SubprocessError, SubtitlerError) as exc:
                print(f"Warning: deterministic frame comparison was unavailable: {exc}", flush=True)
        if not description:
            raise SubtitlerError("Media analysis returned no overall description")
        # The requested count controls model granularity, not whether observed
        # events survive conversion. Truncating here loses the ending and makes
        # _segments_from_ranges extend an earlier scene over discarded evidence.
        # Parsed non-overlapping ranges are already bounded by the sample count.
        if len(ranges) > range_limit:
            print(f"Warning: visual analysis returned {len(ranges)} ranges for a requested "
                  f"limit of {range_limit}; preserving all observed ranges.", flush=True)
        refined_boundaries: list[RefinedBoundary] = []
        refined_sample_count = 0
        if media_kind == "video" and plan.adaptive and len(ranges) > 1:
            (
                refined_boundaries,
                refined_sample_count,
                refinement_input_tokens,
                refinement_output_tokens,
            ) = _refine_boundaries(
                media_path,
                samples=samples,
                ranges=ranges,
                plan=plan,
                ffmpeg=ffmpeg,
                output_dir=output_dir,
                provider=provider,
            )
            input_tokens += refinement_input_tokens
            output_tokens += refinement_output_tokens
        segments = (
            _segments_from_ranges(
                samples,
                ranges,
                analysis_end,
                refined_boundaries,
                timeline_start_sec=analysis_start,
            )
            if media_kind == "video"
            else []
        )
        return MediaAnalysisResult(
            description=description,
            tags=tags,
            segments=[replace(segment, evidence_spacing_sec=max(
                (right.timestamp_sec - left.timestamp_sec for left, right in zip(samples, samples[1:])),
                default=analysis_end - analysis_start,
            )) for segment in segments],
            provider=provider.provider,
            model=provider.model,
            prompt_version=getattr(provider, "prompt_version", PROMPT_VERSION),
            sample_count=len(samples) + refined_sample_count,
            input_tokens=input_tokens,
            output_tokens=output_tokens,
            cost_usd=token_cost(
                provider.provider,
                provider.model,
                input_tokens=input_tokens,
                output_tokens=output_tokens,
            ),
            frame_differences=frame_differences,
        )


def compare_visual_samples(
    samples: Sequence[VisualSample],
    *,
    ffmpeg: str,
    output_dir: Path,
) -> list[dict[str, Any]]:
    """Measure adjacent low-resolution luma changes as bounded transition evidence."""
    if len(samples) < 2:
        return []
    jobs = list(enumerate(samples))
    workers = min(MAX_FRAME_EXTRACTION_WORKERS, len(jobs))
    with ThreadPoolExecutor(max_workers=workers, thread_name_prefix="frame-compare") as pool:
        frames = list(
            pool.map(
                lambda job: _sample_luma(job[1], job[0], ffmpeg, output_dir),
                jobs,
            )
        )
    raw: list[tuple[float, float, float]] = []
    for left, right in zip(frames, frames[1:]):
        mad = float(np.mean(np.abs(right.astype(np.float32) - left.astype(np.float32))) / 255.0)
        left_hist = np.bincount(left, minlength=256).astype(np.float64)
        right_hist = np.bincount(right, minlength=256).astype(np.float64)
        histogram = float(np.sum(np.abs(left_hist - right_hist)) / (2.0 * left.size))
        raw.append((0.75 * mad + 0.25 * histogram, mad, histogram))
    scores = np.asarray([item[0] for item in raw], dtype=np.float64)
    median = float(np.median(scores))
    spread = max(0.01, float(np.median(np.abs(scores - median))) * 1.4826)
    result = []
    for index, ((combined, mad, histogram), left, right) in enumerate(
        zip(raw, samples, samples[1:])
    ):
        relative = max(0.0, (combined - median) / spread)
        result.append(
            {
                "index": index,
                "left_ms": round(left.timestamp_sec * 1000),
                "right_ms": round(right.timestamp_sec * 1000),
                "timestamp_ms": round((left.timestamp_sec + right.timestamp_sec) * 500),
                "pixel_difference": round(mad, 4),
                "histogram_difference": round(histogram, 4),
                "change_score": round(min(1.0, relative / 4.0), 3),
            }
        )
    return result


def _sample_luma(
    sample: VisualSample,
    index: int,
    ffmpeg: str,
    output_dir: Path,
) -> np.ndarray[Any, Any]:
    output = output_dir / f"luma-{index:03d}.raw"
    completed = subprocess.run(
        [
            ffmpeg,
            "-hide_banner",
            "-loglevel",
            "error",
            "-i",
            str(sample.jpeg_path),
            "-vf",
            "scale=64:36,format=gray",
            "-frames:v",
            "1",
            "-f",
            "rawvideo",
            "-y",
            str(output),
        ],
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )
    if completed.returncode != 0 or not output.is_file():
        raise SubtitlerError(f"Could not compare sampled frame: {completed.stderr.strip()}")
    data = np.frombuffer(output.read_bytes(), dtype=np.uint8)
    if data.size != 64 * 36:
        raise SubtitlerError("Sampled frame comparison returned an unexpected size")
    return data


def sample_media(
    media_path: Path,
    *,
    media_kind: Literal["video", "image"],
    duration_sec: float | None,
    detail: str = "simple",
    ffmpeg: str,
    output_dir: Path,
    start_sec: float = 0.0,
    end_sec: float | None = None,
    sampling_scale: float = 1.0,
) -> list[VisualSample]:
    output_dir.mkdir(parents=True, exist_ok=True)
    if media_kind == "image":
        timestamps = [0.0]
    else:
        bounded_end = end_sec if end_sec is not None else duration_sec
        window_duration = None if bounded_end is None else bounded_end - start_sec
        timestamps = [
            start_sec + timestamp
            for timestamp in _sample_timestamps(window_duration, detail, sampling_scale)
        ]
    return _extract_samples(
        media_path,
        media_kind=media_kind,
        timestamps=timestamps,
        ffmpeg=ffmpeg,
        output_dir=output_dir,
        prefix="sample",
        recover_final_frame=True,
    )


def _extract_samples(
    media_path: Path,
    *,
    media_kind: Literal["video", "image"],
    timestamps: Sequence[float],
    ffmpeg: str,
    output_dir: Path,
    prefix: str,
    recover_final_frame: bool = False,
) -> list[VisualSample]:
    jobs = list(enumerate(timestamps))
    if not jobs:
        return []
    # Keep independent input seeks: a full sequential decode is expensive for
    # sparse samples from long recordings. Share one process across four seeks
    # instead, bounding open decoders while reducing process startup overhead.
    samples = []
    for offset in range(0, len(jobs), MAX_FRAME_EXTRACTION_WORKERS):
        batch = jobs[offset:offset + MAX_FRAME_EXTRACTION_WORKERS]
        command = [ffmpeg, "-hide_banner", "-loglevel", "error"]
        for _index, timestamp in batch:
            if media_kind == "video":
                command.extend(["-ss", f"{timestamp:.3f}"])
            command.extend(["-i", str(media_path)])
        outputs = []
        for input_index, (index, timestamp) in enumerate(batch):
            output = output_dir / f"{prefix}-{index:03d}.jpg"
            command.extend([
                "-map", f"{input_index}:v:0", "-frames:v", "1",
                "-vf", "scale='min(768,iw)':-2:out_range=full,format=yuvj420p",
                "-q:v", "4", "-y", str(output),
            ])
            outputs.append(VisualSample(index, timestamp, output))
        completed = subprocess.run(command, capture_output=True, text=True, encoding="utf-8", errors="replace",
                                   timeout=60 * len(batch), check=False)
        missing = [sample for sample in outputs if not sample.jpeg_path.is_file() or not sample.jpeg_path.stat().st_size]
        # Container duration can include audio beyond the last decodable video
        # frame. Recover only a missing final sample, without relabelling an
        # earlier frame with the requested timestamp or crossing its neighbour.
        if (recover_final_frame and len(jobs) > 1 and completed.returncode == 0
                and media_kind == "video" and len(missing) == 1
                and missing[0].index == len(jobs) - 1):
            sample = missing[0]
            lower_bound = timestamps[sample.index - 1] if sample.index else 0.0
            for backoff in (0.25, 1.0, 3.0):
                timestamp = sample.timestamp_sec - backoff
                if timestamp < 0 or sample.index and timestamp <= lower_bound:
                    break
                try:
                    replacement = _extract_sample(media_path, media_kind=media_kind, index=sample.index,
                                                  timestamp=timestamp, ffmpeg=ffmpeg,
                                                  output_dir=output_dir, prefix=prefix)
                except SubtitlerError:
                    continue
                outputs[-1] = replacement
                missing = []
                break
        if completed.returncode != 0 or missing:
            failed_times = ", ".join(f"{sample.timestamp_sec:.3f}s" for sample in missing)
            detail = completed.stderr.strip() or "FFmpeg produced no image at the requested timestamp"
            raise SubtitlerError(f"Could not sample media at {failed_times or str(batch[0][1]) + 's'} "
                                 f"(FFmpeg exit {completed.returncode}): {detail}")
        samples.extend(outputs)
    return samples


def _extract_sample(
    media_path: Path,
    *,
    media_kind: Literal["video", "image"],
    index: int,
    timestamp: float,
    ffmpeg: str,
    output_dir: Path,
    prefix: str,
) -> VisualSample:
    output = output_dir / f"{prefix}-{index:03d}.jpg"
    command = [ffmpeg, "-hide_banner", "-loglevel", "error"]
    if media_kind == "video":
        command.extend(["-ss", f"{timestamp:.3f}"])
    command.extend(
        [
            "-i",
            str(media_path),
            "-frames:v",
            "1",
            "-vf",
            "scale='min(768,iw)':-2:out_range=full,format=yuvj420p",
            "-q:v",
            "4",
            "-y",
            str(output),
        ]
    )
    completed = subprocess.run(command, capture_output=True, text=True, encoding="utf-8", errors="replace",
                               timeout=60, check=False)
    if completed.returncode != 0 or not output.is_file() or not output.stat().st_size:
        raise SubtitlerError(
            f"Could not sample media at {timestamp:.3f}s: {completed.stderr.strip()}"
        )
    return VisualSample(index, timestamp, output)


def _sample_timestamps(
    duration_sec: float | None,
    detail: str = "simple",
    sampling_scale: float = 1.0,
) -> list[float]:
    if duration_sec is None or not math.isfinite(duration_sec) or duration_sec <= 0:
        return [0.0]
    count = _sampling_plan(duration_sec, detail, sampling_scale).coarse_count
    end = max(0.0, duration_sec - 0.1)
    if count == 1:
        return [0.0]
    return [end * index / (count - 1) for index in range(count)]


def _sampling_plan(
    duration_sec: float | None,
    detail: str = "simple",
    sampling_scale: float = 1.0,
) -> SamplingPlan:
    if duration_sec is None or not math.isfinite(duration_sec) or duration_sec <= 0:
        return SamplingPlan(1, False, None, 0, 0)
    scale = max(0.25, min(4.0, float(sampling_scale))) if math.isfinite(sampling_scale) else 1.0
    if detail != "probe":
        multiplier = DETAIL_MULTIPLIERS.get(detail, DETAIL_MULTIPLIERS["simple"])
        count = math.floor(_base_standard_frame_count(duration_sec) * multiplier * scale + 0.5)
        return SamplingPlan(max(1, count), False, None, 0, MIN_TRANSITION_BUDGET)
    coarse_count = max(2, math.floor(_probe_frame_count(duration_sec) * scale + 0.5))
    precision = min(3.0, max(0.25, duration_sec / 400.0))
    spacing = duration_sec / max(1, coarse_count - 1)
    rounds = max(0, math.ceil(math.log(spacing / precision, 3)))
    return SamplingPlan(coarse_count, True, precision, rounds, _transition_budget(duration_sec))


def _transition_budget(duration_sec: float) -> int:
    return min(
        MAX_TRANSITION_BUDGET,
        max(MIN_TRANSITION_BUDGET, math.ceil(duration_sec / SECONDS_PER_TRANSITION)),
    )


def _base_standard_frame_count(duration_sec: float) -> float:
    if duration_sec <= 2.0:
        return 1.0
    if duration_sec <= 120.0:
        return _interpolate(duration_sec, 2.0, 1.0, 120.0, 10.0)
    if duration_sec <= 1200.0:
        return _interpolate(duration_sec, 120.0, 10.0, 1200.0, 40.0)
    return 40.0 * duration_sec / 1200.0


def _probe_frame_count(duration_sec: float) -> int:
    if duration_sec <= 2.0:
        return 4
    if duration_sec <= 120.0:
        count = _interpolate(duration_sec, 2.0, 4.0, 120.0, 10.0)
    elif duration_sec <= 1200.0:
        count = _interpolate(duration_sec, 120.0, 10.0, 1200.0, 40.0)
    else:
        count = min(MAX_COARSE_PROBES, 40.0 * math.sqrt(duration_sec / 1200.0))
    return max(2, math.floor(count + 0.5))


def _interpolate(value: float, x1: float, y1: float, x2: float, y2: float) -> float:
    return y1 + (value - x1) / (x2 - x1) * (y2 - y1)


def _refine_boundaries(
    media_path: Path,
    *,
    samples: Sequence[VisualSample],
    ranges: Sequence[AnalyzedRange],
    plan: SamplingPlan,
    ffmpeg: str,
    output_dir: Path,
    provider: MediaAnalysisProvider,
) -> tuple[list[RefinedBoundary], int, int, int]:
    refiner = getattr(provider, "refine_boundaries", None)
    if not callable(refiner) or plan.breakpoint_precision_sec is None:
        return [], 0, 0, 0
    brackets: list[BoundaryBracket] = []
    next_boundary_index = 0
    for boundary_index, (left_range, right_range) in enumerate(zip(ranges, ranges[1:])):
        left_sec = samples[left_range.end_index].timestamp_sec
        right_sec = samples[right_range.start_index].timestamp_sec
        if right_sec <= left_sec:
            continue
        brackets.append(
            BoundaryBracket(
                boundary_index,
                next_boundary_index,
                left_sec,
                right_sec,
                left_range,
                right_range,
            )
        )
        next_boundary_index += 1
        if len(brackets) >= plan.max_boundaries:
            break
    total_samples = 0
    input_tokens = 0
    output_tokens = 0
    finalized: list[BoundaryBracket] = []
    new_scene_cache: dict[tuple[int, str], AnalyzedRange] = {}
    for round_index in range(plan.refinement_rounds):
        active: list[BoundaryBracket] = []
        for bracket in brackets:
            if bracket.right_sec - bracket.left_sec > plan.breakpoint_precision_sec:
                active.append(bracket)
            else:
                finalized.append(bracket)
        if not active:
            brackets = []
            break
        timestamps = [
            timestamp
            for bracket in active
            for timestamp in (
                bracket.left_sec + (bracket.right_sec - bracket.left_sec) / 3,
                bracket.left_sec + 2 * (bracket.right_sec - bracket.left_sec) / 3,
            )
        ]
        extracted = _extract_samples(
            media_path,
            media_kind="video",
            timestamps=timestamps,
            ffmpeg=ffmpeg,
            output_dir=output_dir,
            prefix=f"refine-{round_index}",
        )
        probes: list[BoundaryProbe] = []
        for bracket_index, bracket in enumerate(active):
            for probe_position in range(2):
                sample = extracted[bracket_index * 2 + probe_position]
                probes.append(
                    BoundaryProbe(
                        boundary_index=bracket.boundary_index,
                        probe_position=probe_position,
                        timestamp_sec=sample.timestamp_sec,
                        jpeg_path=sample.jpeg_path,
                        left_description=bracket.left_range.description,
                        left_category=bracket.left_range.visual_category,
                        right_description=bracket.right_range.description,
                        right_category=bracket.right_range.visual_category,
                    )
                )
        decisions, round_input_tokens, round_output_tokens = refiner(probes)
        total_samples += len(probes)
        input_tokens += round_input_tokens
        output_tokens += round_output_tokens
        next_brackets: list[BoundaryBracket] = []
        for active_index, bracket in enumerate(active):
            probe_times = timestamps[active_index * 2:active_index * 2 + 2]
            probe_ranges = [
                _range_for_classification(
                    decisions.get((bracket.boundary_index, probe_position)),
                    bracket,
                    new_scene_cache,
                    probe_position,
                )
                for probe_position in range(2)
            ]
            point_times = [bracket.left_sec, *probe_times, bracket.right_sec]
            point_ranges = [bracket.left_range, *probe_ranges, bracket.right_range]
            for point_index in range(3):
                left_range = point_ranges[point_index]
                right_range = point_ranges[point_index + 1]
                if _same_scene(left_range, right_range):
                    continue
                next_brackets.append(
                    BoundaryBracket(
                        coarse_boundary_index=bracket.coarse_boundary_index,
                        boundary_index=next_boundary_index,
                        left_sec=point_times[point_index],
                        right_sec=point_times[point_index + 1],
                        left_range=left_range,
                        right_range=right_range,
                    )
                )
                next_boundary_index += 1
                if len(finalized) + len(next_brackets) >= plan.max_boundaries:
                    break
            if len(finalized) + len(next_brackets) >= plan.max_boundaries:
                break
        brackets = next_brackets
    finalized.extend(brackets)
    return (
        [
            RefinedBoundary(
                coarse_boundary_index=bracket.coarse_boundary_index,
                timestamp_sec=(bracket.left_sec + bracket.right_sec) / 2,
                left_range=bracket.left_range,
                right_range=bracket.right_range,
            )
            for bracket in sorted(
                finalized[:plan.max_boundaries],
                key=lambda item: (item.coarse_boundary_index, item.left_sec),
            )
        ],
        total_samples,
        input_tokens,
        output_tokens,
    )


def _range_for_classification(
    classification: BoundaryClassification | None,
    bracket: BoundaryBracket,
    cache: dict[tuple[int, str], AnalyzedRange],
    probe_position: int,
) -> AnalyzedRange:
    if classification is None:
        return bracket.left_range if probe_position == 0 else bracket.right_range
    if classification.scene == "left":
        return bracket.left_range
    if classification.scene == "right":
        return bracket.right_range
    scene_id = classification.scene_id or f"probe-{bracket.boundary_index}-{probe_position}"
    key = (bracket.coarse_boundary_index, scene_id.casefold())
    existing = cache.get(key)
    if existing is not None:
        return existing
    category = classification.visual_category or "other"
    discovered = AnalyzedRange(
        start_index=0,
        end_index=0,
        description=classification.description or f"Intermediate {category.replace('_', ' ')} scene",
        tags=list(classification.tags),
        confidence=classification.confidence,
        motion_level=classification.motion_level,
        visual_category=category,
        suitability=classification.suitability,
        observed_label=(
            classification.observed_label
            or classification.description
            or category.replace("_", " ")
        )[:80],
    )
    cache[key] = discovered
    return discovered


def _same_scene(left: AnalyzedRange, right: AnalyzedRange) -> bool:
    if left is right:
        return True
    return (
        left.visual_category.casefold(),
        left.description.casefold(),
        left.observed_label.casefold(),
        left.suitability.casefold(),
        left.handoff_required,
        left.handoff_reason.casefold(),
    ) == (
        right.visual_category.casefold(),
        right.description.casefold(),
        right.observed_label.casefold(),
        right.suitability.casefold(),
        right.handoff_required,
        right.handoff_reason.casefold(),
    )


def _segments_from_ranges(
    samples: Sequence[VisualSample],
    ranges: Sequence[AnalyzedRange],
    duration_sec: float | None,
    refined_boundaries: Sequence[RefinedBoundary] | None = None,
    *,
    timeline_start_sec: float = 0.0,
) -> list[AnalysisSegment]:
    if not samples or not ranges:
        return []
    duration = max(samples[-1].timestamp_sec + 0.1, duration_sec or 0.0)
    grouped: dict[int, list[RefinedBoundary]] = {}
    for boundary in refined_boundaries or ():
        grouped.setdefault(boundary.coarse_boundary_index, []).append(boundary)
    timeline_ranges = [ranges[0]]
    boundary_times: list[float] = []
    for coarse_index, (left_range, right_range) in enumerate(zip(ranges, ranges[1:])):
        refinements = sorted(grouped.get(coarse_index, []), key=lambda item: item.timestamp_sec)
        if not refinements:
            refinements = [
                RefinedBoundary(
                    coarse_boundary_index=coarse_index,
                    timestamp_sec=(
                        samples[left_range.end_index].timestamp_sec
                        + samples[right_range.start_index].timestamp_sec
                    ) / 2,
                    left_range=left_range,
                    right_range=right_range,
                )
            ]
        for boundary in refinements:
            current = timeline_ranges[-1]
            if _same_scene(current, boundary.right_range):
                continue
            boundary_times.append(boundary.timestamp_sec)
            timeline_ranges.append(boundary.right_range)
        if not _same_scene(timeline_ranges[-1], right_range):
            boundary_times.append(refinements[-1].timestamp_sec)
            timeline_ranges.append(right_range)
    result: list[AnalysisSegment] = []
    for range_index, analyzed_range in enumerate(timeline_ranges):
        if not analyzed_range.description and not analyzed_range.observed_label:
            continue
        start = timeline_start_sec if range_index == 0 else boundary_times[range_index - 1]
        end = duration if range_index == len(timeline_ranges) - 1 else boundary_times[range_index]
        if end <= start:
            end = start + 0.1
        result.append(
            AnalysisSegment(
                start_ms=max(0, int(round(start * 1000))),
                end_ms=max(1, int(round(end * 1000))),
                description=analyzed_range.description,
                tags=analyzed_range.tags,
                confidence=analyzed_range.confidence,
                motion_level=analyzed_range.motion_level,
                visual_category=analyzed_range.visual_category,
                suitability=analyzed_range.suitability,
                observed_label=analyzed_range.observed_label,
                handoff_required=analyzed_range.handoff_required,
                handoff_reason=analyzed_range.handoff_reason,
            )
        )
    return result


def _analysis_bounds(
    duration_sec: float | None,
    start_sec: float,
    end_sec: float | None,
    media_kind: str,
) -> tuple[float, float]:
    if media_kind == "image":
        return 0.0, 0.0
    duration = duration_sec or 0.0
    effective_end = duration if end_sec is None else end_sec
    if (
        not math.isfinite(start_sec)
        or not math.isfinite(effective_end)
        or start_sec < 0
        or effective_end <= start_sec
        or (duration_sec is not None and effective_end > duration_sec + 0.001)
    ):
        raise SubtitlerError("Analysis range must be inside the video and have a positive duration")
    return start_sec, effective_end


def _parse_ranges(value: Any, sample_count: int) -> list[AnalyzedRange]:
    if not isinstance(value, list):
        return []
    result: list[AnalyzedRange] = []
    previous_end = -1
    for item in value:
        if not isinstance(item, dict):
            continue
        try:
            start_index = int(item.get("start_index"))
            end_index = int(item.get("end_index"))
        except (TypeError, ValueError):
            continue
        if (
            start_index < 0
            or end_index < start_index
            or end_index >= sample_count
            or start_index <= previous_end
        ):
            continue
        previous_end = end_index
        motion = _optional_unit_float(item.get("motion_level"))
        result.append(
            AnalyzedRange(
                start_index=start_index,
                end_index=end_index,
                description=str(item.get("description") or "").strip()[:2000],
                tags=_tags(item.get("tags")),
                confidence=_unit_float(item.get("confidence")),
                motion_level=motion,
                visual_category=str(item.get("visual_category") or "").strip()[:100],
                suitability=str(item.get("suitability") or "").strip()[:1000],
                observed_label=(
                    str(item.get("observed_label") or item.get("description") or "")
                    .strip()[:80]
                ),
                handoff_required=bool(item.get("handoff_required")),
                handoff_reason=str(item.get("handoff_reason") or "").strip()[:500],
            )
        )
    return result


def _response_text(data: dict[str, Any]) -> str:
    parts: list[str] = []
    for output in data.get("output") or []:
        if not isinstance(output, dict) or output.get("type") != "message":
            continue
        for content in output.get("content") or []:
            if isinstance(content, dict) and content.get("type") == "output_text":
                parts.append(str(content.get("text") or ""))
    return "".join(parts)


def _structured_response_text(data: dict[str, Any], operation: str) -> str:
    if data.get("status") == "incomplete":
        details = data.get("incomplete_details")
        reason = details.get("reason") if isinstance(details, dict) else "unknown"
        raise MediaAnalysisResponseError(f"{operation} returned incomplete output ({reason})")
    refusals = []
    for output in data.get("output") or []:
        if not isinstance(output, dict) or output.get("type") != "message":
            continue
        for content in output.get("content") or []:
            if isinstance(content, dict) and content.get("type") == "refusal":
                refusals.append(str(content.get("refusal") or "model refusal"))
    if refusals:
        raise MediaAnalysisResponseError(f"{operation} was refused: {' '.join(refusals)[:500]}")
    text = _response_text(data)
    if not text.strip():
        raise MediaAnalysisResponseError(f"{operation} returned no structured output")
    return text


def _json_object(raw: str) -> dict[str, Any]:
    value = raw.strip()
    if value.startswith("```"):
        value = value.split("\n", 1)[-1]
        if value.endswith("```"):
            value = value[:-3]
    try:
        parsed = json.loads(value.strip())
    except json.JSONDecodeError as exc:
        raise MediaAnalysisResponseError("Media analysis returned malformed JSON") from exc
    if not isinstance(parsed, dict):
        raise MediaAnalysisResponseError("Media analysis response must be a JSON object")
    return parsed


def _tags(value: Any) -> list[str]:
    if not isinstance(value, list):
        return []
    result: list[str] = []
    for item in value:
        text = str(item).strip()[:100]
        if text and text.casefold() not in {existing.casefold() for existing in result}:
            result.append(text)
        if len(result) >= 30:
            break
    return result


def _unit_float(value: Any) -> float:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return 0.0
    return min(1.0, max(0.0, number)) if math.isfinite(number) else 0.0


def _optional_unit_float(value: Any) -> float | None:
    return None if value is None else _unit_float(value)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--asset", required=True)
    parser.add_argument("--kind", required=True, choices=["video", "image"])
    parser.add_argument("--duration-sec", type=float)
    parser.add_argument("--start-sec", type=float, default=0.0)
    parser.add_argument("--end-sec", type=float)
    parser.add_argument("--ffmpeg", default="ffmpeg")
    parser.add_argument("--model", required=True)
    parser.add_argument("--detail", choices=DETAIL_OPTIONS, default="simple")
    parser.add_argument("--env-file", required=True)
    parser.add_argument("--progress-path")
    args = parser.parse_args()
    try:
        load_env_file(Path(args.env_file))
        if args.kind == "video":
            from .visual_analysis import analyze_visual_windows
            from .visual_evidence_store import evidence_directory, load_visual_evidence
            asset = Path(args.asset)
            start, end = _analysis_bounds(args.duration_sec, args.start_sec, args.end_sec, "video")
            plan = _sampling_plan(min(end - start, 720), args.detail)
            spacing = min(end - start, 720) / max(1, plan.coarse_count - 1)
            result = load_visual_evidence(asset, start_sec=start, end_sec=end, maximum_spacing_sec=spacing, model=args.model, profile="broll")
            if result is None:
                result = analyze_visual_windows(
                    media_path=asset, duration_sec=args.duration_sec, detail=args.detail, ffmpeg=args.ffmpeg,
                    sampling_scale=1, model=args.model, reasoning_effort="low", output_locale="en",
                    editorial_context="", start_sec=start, end_sec=end, profile="broll",
                    max_workers=1,
                    progress_path=Path(args.progress_path) if args.progress_path else evidence_directory(asset) / "broll-progress.json",
                    progress=lambda complete, total, ranges: print(
                        f"Visual analysis: {complete}/{total} windows, {ranges} scenes", flush=True),
                )
        else:
            result = analyze_media(
                media_path=Path(args.asset), media_kind=args.kind, duration_sec=args.duration_sec,
                detail=args.detail, ffmpeg=args.ffmpeg, provider=OpenAIMediaAnalysisProvider(args.model),
                start_sec=args.start_sec, end_sec=args.end_sec,
            )
        # Machine-readable output must survive Windows redirected CP932 stdout.
        # JSON escapes preserve all Unicode when the Electron parent parses it.
        print(RESULT_PREFIX + json.dumps(asdict(result), ensure_ascii=True, separators=(",", ":")))
        return 0
    except Exception as exc:
        print(RESULT_PREFIX + json.dumps({"error": str(exc)}, ensure_ascii=False, separators=(",", ":")))
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
