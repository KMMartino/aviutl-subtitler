"""Preserved full-file harness: independent collection, shared story, local tasks."""

from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict
from pathlib import Path
import hashlib
import json
import math
import subprocess
from .preflight import ffmpeg_binary
import time
import soundfile as sf
from subtitler.config import load_workflow_config
from subtitler.artifact_io import write_json_artifact
from subtitler.decisions_inspection import validate_answers
from subtitler.api_usage import ApiUsageLedger
from subtitler.profiling import PipelineProfiler
from subtitler.transcription_backend import TranscriptionRequest
from subtitler.backends.existing_pipeline import ExistingPipelineBackend
from subtitler.codex_inspection import CodexInspectionProvider
from subtitler.model_request_budget import bind_transcription_budget
from subtitler.media_identity import fingerprint_source as fingerprint_source
from subtitler.media_layout import WideRecordingLayout
from subtitler.transcript_voice_recovery import transcribed_voice_activities, RECOVERY_VERSION
from subtitler.planner_speech_evidence import (
    planner_speech_evidence,
    speech_timing_context,
    SPEECH_TIMING_POLICY,
    reconcile_speech_timing,
)
from subtitler.planner_temporal_evidence import (
    refresh_semantic_projection,
    project_semantic_context,
    SEMANTIC_PROJECTION_VERSION,
)
from subtitler.alignment_region_context import restore_alignment_regions
from subtitler.planner_native_schema import bind_local_schema, derive_native_entry_ids, validate_native_readiness
from subtitler.game_dialogue_evidence import sampled_dialogue_guards
from subtitler.editorial_local_plan import validate_local_plan
from subtitler.editorial_unit_ledger import validate_unit_ledger
from subtitler.editorial_entry_pacing import validate_entry_pacing
from subtitler.models import ExoMarker
from subtitler.narration_passage_markers import cohesive_narration_markers
from subtitler.editorial_native_transition import add_scene_change
from subtitler.exo import write_exo
from subtitler.editorial_context_format import FORMAT_POLICY, prompt_records, compact_schema, compact_prompt_json
from . import canonical_runtime, review_media
from .preflight import resolve_codex_cli
from .verify_review import verify

VISUAL_PROMPT = (
    "Collect neutral chronological gameplay evidence. Return one observation per supplied image, in order. "
    "Distinguish ongoing state from actually visible instantaneous action; do not infer unseen actions, enemy "
    "identity or outcomes from pose. Read visible text. Commentary and hierarchy are fallible context, not "
    "proof. Describe a connected story. Request additional evidence only for a concrete ambiguity that can "
    "affect editing: missing execution/payoff, a scene transition, or a personal event visible only in "
    "facecam. Maximum three requests, each no more than30seconds, within the supplied scope. Use no requests "
    "if evidence is adequate; do not request facecam by default. Track game for dense gameplay inspection; "
    "facecam only for personal actions. Output the strict schema."
)
VISUAL_SCHEMA = {
    "type": "object",
    "properties": {
        "observations": {
            "type": "array",
            "minItems": 39,
            "maxItems": 39,
            "items": {
                "type": "object",
                "properties": {
                    "frame_id": {
                        "type": "string",
                        "enum": [
                            "new-passage-2773500",
                            "new-passage-2777000",
                            "new-passage-2780500",
                            "new-passage-2784000",
                            "new-passage-2787500",
                            "new-passage-2791000",
                            "new-passage-2794500",
                            "new-passage-2798000",
                            "new-passage-2801500",
                            "new-passage-2805000",
                            "new-passage-2808500",
                            "new-passage-2812000",
                            "new-passage-2815500",
                            "new-passage-2819000",
                            "new-passage-2822500",
                            "new-passage-2826000",
                            "new-passage-2829500",
                            "new-passage-2833000",
                            "new-passage-2836500",
                            "new-passage-2840000",
                            "new-passage-2843500",
                            "new-passage-2847000",
                            "new-passage-2850500",
                            "new-passage-2854000",
                            "new-passage-2857500",
                            "new-passage-2861000",
                            "new-passage-2864500",
                            "new-passage-2868000",
                            "new-passage-2871500",
                            "new-passage-2875000",
                            "new-passage-2878500",
                            "new-passage-2882000",
                            "new-passage-2885500",
                            "new-passage-2889000",
                            "new-passage-2892500",
                            "new-passage-2896000",
                            "new-passage-2899500",
                            "new-passage-2903000",
                            "new-passage-2905499",
                        ],
                    },
                    "activity": {
                        "type": "string",
                        "enum": ["menu", "traversal", "combat", "scripted_sequence", "uncertain"],
                    },
                    "ongoing_state_ja": {"type": "string"},
                    "instant_event_ja": {"type": "string"},
                    "screen_text_ja": {"type": "string"},
                    "dialogue_role": {"type": "string", "enum": ["character_subtitle", "ui", "none", "uncertain"]},
                    "transition_state": {"type": "string", "enum": ["stable", "in_progress", "black", "uncertain"]},
                },
                "required": [
                    "frame_id",
                    "activity",
                    "ongoing_state_ja",
                    "instant_event_ja",
                    "screen_text_ja",
                    "dialogue_role",
                    "transition_state",
                ],
                "additionalProperties": False,
            },
        },
        "connected_story_ja": {"type": "string"},
        "evidence_requests": {
            "type": "array",
            "maxItems": 3,
            "items": {
                "type": "object",
                "additionalProperties": False,
                "required": ["track", "start_ms", "end_ms", "question_ja"],
                "properties": {
                    "track": {"type": "string", "enum": ["game", "facecam"]},
                    "start_ms": {"type": "integer"},
                    "end_ms": {"type": "integer"},
                    "question_ja": {"type": "string"},
                },
            },
        },
    },
    "required": ["observations", "connected_story_ja", "evidence_requests"],
    "additionalProperties": False,
}
PLAN_SCHEMA = {
    "type": "object",
    "properties": {
        "source_id": {"type": "string", "enum": ["source-0001-a5b66e264a43"]},
        "storyline": {"type": "string"},
        "sections": {
            "type": "array",
            "minItems": 1,
            "items": {
                "type": "object",
                "properties": {
                    "start_id": {
                        "type": "string",
                        "enum": [
                            "boundary-000",
                            "boundary-001",
                            "boundary-002",
                            "boundary-003",
                            "boundary-004",
                            "boundary-005",
                            "boundary-006",
                            "boundary-007",
                            "boundary-008",
                            "boundary-009",
                            "boundary-010",
                            "boundary-011",
                            "boundary-012",
                            "boundary-013",
                            "boundary-014",
                            "boundary-015",
                            "boundary-016",
                            "boundary-017",
                            "boundary-018",
                            "boundary-019",
                            "boundary-020",
                            "boundary-021",
                            "boundary-022",
                            "boundary-023",
                            "boundary-024",
                            "boundary-025",
                            "boundary-026",
                            "boundary-027",
                            "boundary-028",
                            "boundary-029",
                            "boundary-030",
                            "boundary-031",
                            "boundary-032",
                            "boundary-033",
                            "boundary-034",
                            "boundary-035",
                            "boundary-036",
                            "boundary-037",
                            "boundary-038",
                            "boundary-039",
                            "boundary-040",
                            "boundary-041",
                            "boundary-042",
                        ],
                    },
                    "end_id": {
                        "type": "string",
                        "enum": [
                            "boundary-000",
                            "boundary-001",
                            "boundary-002",
                            "boundary-003",
                            "boundary-004",
                            "boundary-005",
                            "boundary-006",
                            "boundary-007",
                            "boundary-008",
                            "boundary-009",
                            "boundary-010",
                            "boundary-011",
                            "boundary-012",
                            "boundary-013",
                            "boundary-014",
                            "boundary-015",
                            "boundary-016",
                            "boundary-017",
                            "boundary-018",
                            "boundary-019",
                            "boundary-020",
                            "boundary-021",
                            "boundary-022",
                            "boundary-023",
                            "boundary-024",
                            "boundary-025",
                            "boundary-026",
                            "boundary-027",
                            "boundary-028",
                            "boundary-029",
                            "boundary-030",
                            "boundary-031",
                            "boundary-032",
                            "boundary-033",
                            "boundary-034",
                            "boundary-035",
                            "boundary-036",
                            "boundary-037",
                            "boundary-038",
                            "boundary-039",
                            "boundary-040",
                            "boundary-041",
                            "boundary-042",
                        ],
                    },
                    "treatment": {"type": "string", "enum": ["keep", "remove", "narrate"]},
                    "reason": {"type": "string"},
                    "evidence_ids": {
                        "type": "array",
                        "minItems": 1,
                        "items": {
                            "type": "string",
                            "enum": [
                                "new-passage-2773500",
                                "new-passage-2777000",
                                "new-passage-2780500",
                                "new-passage-2784000",
                                "new-passage-2787500",
                                "new-passage-2791000",
                                "new-passage-2794500",
                                "new-passage-2798000",
                                "new-passage-2801500",
                                "new-passage-2805000",
                                "new-passage-2808500",
                                "new-passage-2812000",
                                "new-passage-2815500",
                                "new-passage-2819000",
                                "new-passage-2822500",
                                "new-passage-2826000",
                                "new-passage-2829500",
                                "new-passage-2833000",
                                "new-passage-2836500",
                                "new-passage-2840000",
                                "new-passage-2843500",
                                "new-passage-2847000",
                                "new-passage-2850500",
                                "new-passage-2854000",
                                "new-passage-2857500",
                                "new-passage-2861000",
                                "new-passage-2864500",
                                "new-passage-2868000",
                                "new-passage-2871500",
                                "new-passage-2875000",
                                "new-passage-2878500",
                                "new-passage-2882000",
                                "new-passage-2885500",
                                "new-passage-2889000",
                                "new-passage-2892500",
                                "new-passage-2896000",
                                "new-passage-2899500",
                                "new-passage-2903000",
                                "new-passage-2905499",
                                "meaning-000",
                                "meaning-001",
                                "meaning-002",
                            ],
                        },
                    },
                    "facts": {
                        "type": "array",
                        "items": {
                            "type": "object",
                            "properties": {
                                "statement": {"type": "string"},
                                "evidence_ids": {
                                    "type": "array",
                                    "minItems": 1,
                                    "items": {
                                        "type": "string",
                                        "enum": [
                                            "new-passage-2773500",
                                            "new-passage-2777000",
                                            "new-passage-2780500",
                                            "new-passage-2784000",
                                            "new-passage-2787500",
                                            "new-passage-2791000",
                                            "new-passage-2794500",
                                            "new-passage-2798000",
                                            "new-passage-2801500",
                                            "new-passage-2805000",
                                            "new-passage-2808500",
                                            "new-passage-2812000",
                                            "new-passage-2815500",
                                            "new-passage-2819000",
                                            "new-passage-2822500",
                                            "new-passage-2826000",
                                            "new-passage-2829500",
                                            "new-passage-2833000",
                                            "new-passage-2836500",
                                            "new-passage-2840000",
                                            "new-passage-2843500",
                                            "new-passage-2847000",
                                            "new-passage-2850500",
                                            "new-passage-2854000",
                                            "new-passage-2857500",
                                            "new-passage-2861000",
                                            "new-passage-2864500",
                                            "new-passage-2868000",
                                            "new-passage-2871500",
                                            "new-passage-2875000",
                                            "new-passage-2878500",
                                            "new-passage-2882000",
                                            "new-passage-2885500",
                                            "new-passage-2889000",
                                            "new-passage-2892500",
                                            "new-passage-2896000",
                                            "new-passage-2899500",
                                            "new-passage-2903000",
                                            "new-passage-2905499",
                                            "meaning-000",
                                            "meaning-001",
                                            "meaning-002",
                                        ],
                                    },
                                },
                                "anchor_frame_id": {
                                    "type": "string",
                                    "enum": [
                                        "new-passage-2773500",
                                        "new-passage-2777000",
                                        "new-passage-2780500",
                                        "new-passage-2784000",
                                        "new-passage-2787500",
                                        "new-passage-2791000",
                                        "new-passage-2794500",
                                        "new-passage-2798000",
                                        "new-passage-2801500",
                                        "new-passage-2805000",
                                        "new-passage-2808500",
                                        "new-passage-2812000",
                                        "new-passage-2815500",
                                        "new-passage-2819000",
                                        "new-passage-2822500",
                                        "new-passage-2826000",
                                        "new-passage-2829500",
                                        "new-passage-2833000",
                                        "new-passage-2836500",
                                        "new-passage-2840000",
                                        "new-passage-2843500",
                                        "new-passage-2847000",
                                        "new-passage-2850500",
                                        "new-passage-2854000",
                                        "new-passage-2857500",
                                        "new-passage-2861000",
                                        "new-passage-2864500",
                                        "new-passage-2868000",
                                        "new-passage-2871500",
                                        "new-passage-2875000",
                                        "new-passage-2878500",
                                        "new-passage-2882000",
                                        "new-passage-2885500",
                                        "new-passage-2889000",
                                        "new-passage-2892500",
                                        "new-passage-2896000",
                                        "new-passage-2899500",
                                        "new-passage-2903000",
                                        "new-passage-2905499",
                                        "meaning-000",
                                        "meaning-001",
                                        "meaning-002",
                                    ],
                                },
                            },
                            "required": ["statement", "evidence_ids", "anchor_frame_id"],
                            "additionalProperties": False,
                        },
                    },
                    "relation": {"type": "string", "enum": ["continuous", "time_skip", "scene_change", "motion_match"]},
                    "transition": {"type": "string", "enum": ["hard", "crossfade"]},
                    "duration_frames": {"type": "integer", "minimum": 0, "maximum": 120},
                    "narration_purpose": {"type": "string"},
                },
                "required": [
                    "start_id",
                    "end_id",
                    "treatment",
                    "reason",
                    "evidence_ids",
                    "facts",
                    "relation",
                    "transition",
                    "duration_frames",
                    "narration_purpose",
                ],
                "additionalProperties": False,
            },
        },
        "continuation_status": {"type": "string", "enum": ["sufficient_context", "needs_more_context"]},
        "unit_ledger": {
            "type": "array",
            "minItems": 1,
            "maxItems": 20,
            "items": {
                "type": "object",
                "additionalProperties": False,
                "required": ["id", "meaning_ja", "setup_ids", "outcome_ids", "selection"],
                "properties": {
                    "id": {"type": "string"},
                    "meaning_ja": {"type": "string"},
                    "setup_ids": {
                        "type": "array",
                        "minItems": 1,
                        "items": {
                            "type": "string",
                            "enum": [
                                "new-passage-2773500",
                                "new-passage-2777000",
                                "new-passage-2780500",
                                "new-passage-2784000",
                                "new-passage-2787500",
                                "new-passage-2791000",
                                "new-passage-2794500",
                                "new-passage-2798000",
                                "new-passage-2801500",
                                "new-passage-2805000",
                                "new-passage-2808500",
                                "new-passage-2812000",
                                "new-passage-2815500",
                                "new-passage-2819000",
                                "new-passage-2822500",
                                "new-passage-2826000",
                                "new-passage-2829500",
                                "new-passage-2833000",
                                "new-passage-2836500",
                                "new-passage-2840000",
                                "new-passage-2843500",
                                "new-passage-2847000",
                                "new-passage-2850500",
                                "new-passage-2854000",
                                "new-passage-2857500",
                                "new-passage-2861000",
                                "new-passage-2864500",
                                "new-passage-2868000",
                                "new-passage-2871500",
                                "new-passage-2875000",
                                "new-passage-2878500",
                                "new-passage-2882000",
                                "new-passage-2885500",
                                "new-passage-2889000",
                                "new-passage-2892500",
                                "new-passage-2896000",
                                "new-passage-2899500",
                                "new-passage-2903000",
                                "new-passage-2905499",
                                "meaning-000",
                                "meaning-001",
                                "meaning-002",
                            ],
                        },
                    },
                    "outcome_ids": {
                        "type": "array",
                        "items": {
                            "type": "string",
                            "enum": [
                                "new-passage-2773500",
                                "new-passage-2777000",
                                "new-passage-2780500",
                                "new-passage-2784000",
                                "new-passage-2787500",
                                "new-passage-2791000",
                                "new-passage-2794500",
                                "new-passage-2798000",
                                "new-passage-2801500",
                                "new-passage-2805000",
                                "new-passage-2808500",
                                "new-passage-2812000",
                                "new-passage-2815500",
                                "new-passage-2819000",
                                "new-passage-2822500",
                                "new-passage-2826000",
                                "new-passage-2829500",
                                "new-passage-2833000",
                                "new-passage-2836500",
                                "new-passage-2840000",
                                "new-passage-2843500",
                                "new-passage-2847000",
                                "new-passage-2850500",
                                "new-passage-2854000",
                                "new-passage-2857500",
                                "new-passage-2861000",
                                "new-passage-2864500",
                                "new-passage-2868000",
                                "new-passage-2871500",
                                "new-passage-2875000",
                                "new-passage-2878500",
                                "new-passage-2882000",
                                "new-passage-2885500",
                                "new-passage-2889000",
                                "new-passage-2892500",
                                "new-passage-2896000",
                                "new-passage-2899500",
                                "new-passage-2903000",
                                "new-passage-2905499",
                                "meaning-000",
                                "meaning-001",
                                "meaning-002",
                            ],
                        },
                    },
                    "selection": {
                        "type": "string",
                        "enum": [
                            "keep_setup_and_outcome",
                            "omit_setup_and_outcome",
                            "outcome_only",
                            "unresolved_uncut",
                        ],
                    },
                },
            },
        },
        "entry_context_audits": {
            "type": "array",
            "items": {
                "type": "object",
                "additionalProperties": False,
                "required": [
                    "start_id",
                    "incoming_speech_id",
                    "status",
                    "antecedent_frame_ids",
                    "reason",
                    "entry_value",
                ],
                "properties": {
                    "start_id": {
                        "type": "string",
                        "enum": [
                            "boundary-000",
                            "boundary-001",
                            "boundary-002",
                            "boundary-003",
                            "boundary-004",
                            "boundary-005",
                            "boundary-006",
                            "boundary-007",
                            "boundary-008",
                            "boundary-009",
                            "boundary-010",
                            "boundary-011",
                            "boundary-012",
                            "boundary-013",
                            "boundary-014",
                            "boundary-015",
                            "boundary-016",
                            "boundary-017",
                            "boundary-018",
                            "boundary-019",
                            "boundary-020",
                            "boundary-021",
                            "boundary-022",
                            "boundary-023",
                            "boundary-024",
                            "boundary-025",
                            "boundary-026",
                            "boundary-027",
                            "boundary-028",
                            "boundary-029",
                            "boundary-030",
                            "boundary-031",
                            "boundary-032",
                            "boundary-033",
                            "boundary-034",
                            "boundary-035",
                            "boundary-036",
                            "boundary-037",
                            "boundary-038",
                            "boundary-039",
                            "boundary-040",
                            "boundary-041",
                            "boundary-042",
                        ],
                    },
                    "incoming_speech_id": {
                        "type": "string",
                        "enum": [
                            "none",
                            "s0155",
                            "s0156",
                            "s0157",
                            "s0158",
                            "s0159",
                            "s0160",
                            "s0161",
                            "s0162",
                            "s0163",
                            "s0164",
                            "s0165",
                            "s0166",
                            "s0167",
                            "s0168",
                            "s0169",
                            "s0170",
                            "s0171",
                            "s0172",
                            "s0173",
                            "s0174",
                            "s0176",
                            "s0177",
                            "s0178",
                            "s0179",
                            "s0180",
                            "s0181",
                            "s0182",
                            "s0183",
                            "s0184",
                            "s0185",
                            "s0186",
                            "s0187",
                        ],
                    },
                    "status": {
                        "type": "string",
                        "enum": ["source_setup_preserved", "self_contained", "no_spoken_entry"],
                    },
                    "antecedent_frame_ids": {
                        "type": "array",
                        "items": {
                            "type": "string",
                            "enum": [
                                "new-passage-2773500",
                                "new-passage-2777000",
                                "new-passage-2780500",
                                "new-passage-2784000",
                                "new-passage-2787500",
                                "new-passage-2791000",
                                "new-passage-2794500",
                                "new-passage-2798000",
                                "new-passage-2801500",
                                "new-passage-2805000",
                                "new-passage-2808500",
                                "new-passage-2812000",
                                "new-passage-2815500",
                                "new-passage-2819000",
                                "new-passage-2822500",
                                "new-passage-2826000",
                                "new-passage-2829500",
                                "new-passage-2833000",
                                "new-passage-2836500",
                                "new-passage-2840000",
                                "new-passage-2843500",
                                "new-passage-2847000",
                                "new-passage-2850500",
                                "new-passage-2854000",
                                "new-passage-2857500",
                                "new-passage-2861000",
                                "new-passage-2864500",
                                "new-passage-2868000",
                                "new-passage-2871500",
                                "new-passage-2875000",
                                "new-passage-2878500",
                                "new-passage-2882000",
                                "new-passage-2885500",
                                "new-passage-2889000",
                                "new-passage-2892500",
                                "new-passage-2896000",
                                "new-passage-2899500",
                                "new-passage-2903000",
                                "new-passage-2905499",
                                "meaning-000",
                                "meaning-001",
                                "meaning-002",
                            ],
                        },
                    },
                    "reason": {"type": "string"},
                    "entry_value": {
                        "type": "object",
                        "additionalProperties": False,
                        "required": ["mode", "event_frame_id", "reason"],
                        "properties": {
                            "mode": {
                                "type": "string",
                                "enum": [
                                    "punctual_event",
                                    "essential_establishing",
                                    "active_buildup",
                                    "motion_continuity",
                                ],
                            },
                            "event_frame_id": {
                                "type": "string",
                                "enum": [
                                    "new-passage-2773500",
                                    "new-passage-2777000",
                                    "new-passage-2780500",
                                    "new-passage-2784000",
                                    "new-passage-2787500",
                                    "new-passage-2791000",
                                    "new-passage-2794500",
                                    "new-passage-2798000",
                                    "new-passage-2801500",
                                    "new-passage-2805000",
                                    "new-passage-2808500",
                                    "new-passage-2812000",
                                    "new-passage-2815500",
                                    "new-passage-2819000",
                                    "new-passage-2822500",
                                    "new-passage-2826000",
                                    "new-passage-2829500",
                                    "new-passage-2833000",
                                    "new-passage-2836500",
                                    "new-passage-2840000",
                                    "new-passage-2843500",
                                    "new-passage-2847000",
                                    "new-passage-2850500",
                                    "new-passage-2854000",
                                    "new-passage-2857500",
                                    "new-passage-2861000",
                                    "new-passage-2864500",
                                    "new-passage-2868000",
                                    "new-passage-2871500",
                                    "new-passage-2875000",
                                    "new-passage-2878500",
                                    "new-passage-2882000",
                                    "new-passage-2885500",
                                    "new-passage-2889000",
                                    "new-passage-2892500",
                                    "new-passage-2896000",
                                    "new-passage-2899500",
                                    "new-passage-2903000",
                                    "new-passage-2905499",
                                    "meaning-000",
                                    "meaning-001",
                                    "meaning-002",
                                ],
                            },
                            "reason": {"type": "string"},
                        },
                    },
                },
            },
        },
    },
    "required": ["source_id", "storyline", "sections", "continuation_status", "unit_ledger", "entry_context_audits"],
    "additionalProperties": False,
}


WIDE_LAYOUT: WideRecordingLayout | None = None


def bind(root, config, state):
    global ROOT, REPO, CONFIG, STATE, GAME, MIC, DURATION, SID, START, MIC_AUDIO_TRACK, GAME_AUDIO_TRACK
    global BUDGET, IO, WRITE, FRAME_CACHE, INVOCATION_ID, WIDE_LAYOUT
    from subtitler.config import project_root

    ROOT, REPO, CONFIG, STATE = root, project_root(), config, state
    GAME, MIC = Path(config["game"]), Path(config["facecam"])
    layout = config.get("wide_layout")
    WIDE_LAYOUT = WideRecordingLayout(**layout) if layout is not None else None
    MIC_AUDIO_TRACK = int(config.get("mic_audio_track", 0))
    GAME_AUDIO_TRACK = int(config.get("game_audio_track", 0))
    DURATION, SID = config["duration_ms"], config["source_id"]
    START = time.monotonic()
    BUDGET, IO, WRITE, FRAME_CACHE, INVOCATION_ID = canonical_runtime.resources(root, config)


def inspection_provider(folder, **options):
    return CodexInspectionProvider(folder, executable=resolve_codex_cli(), **options)


def load(p):
    return json.loads(Path(p).read_text(encoding="utf-8"))


def save(path, value):
    write_json_artifact(Path(path), value, indent=2)


DECISION_MODEL = "gpt-6-luna"
ALLOWED_DECISION_MODELS = (DECISION_MODEL, "pplx-decider-v1.2", "pplx-decider-flash-v1.2", "pplx-decider-v1.3")


def classify(folder, frames, questions, context, *, budget, model=DECISION_MODEL, repo=None):
    """Apply the typed Decisions contract using the subscription transport."""
    if model not in ALLOWED_DECISION_MODELS:
        raise ValueError("Auto-edit decisions require Codex Luna")
    effective_model = DECISION_MODEL
    properties = {}
    for question in questions:
        fields = {"type": {"type": "string", "enum": [question["type"]]}}
        if question["type"] == "predicate":
            fields["probability"] = {"type": "number", "minimum": 0, "maximum": 1}
        else:
            fields["confidence"] = {"type": "number", "minimum": 0, "maximum": 1}
            if question["type"] == "choice":
                choices = [option["value"] for option in question["choices"]]
                types = {str: "string", int: "integer", float: "number", bool: "boolean"}
                fields["choice"] = {"enum": choices}
                if len({type(choice) for choice in choices}) == 1:
                    fields["choice"]["type"] = types[type(choices[0])]
            else:
                fields["score"] = {"type": "integer", "minimum": 0, "maximum": len(question["levels"]) - 1}
        answer = {"type": "object", "properties": fields, "required": list(fields), "additionalProperties": False}
        refusal = {
            "type": "object",
            "properties": {"type": {"type": "string", "enum": ["refusal"]}},
            "required": ["type"],
            "additionalProperties": False,
        }
        properties[question["name"]] = {"anyOf": [answer, refusal]}
    schema = {"type": "object", "properties": properties, "required": list(properties), "additionalProperties": False}
    evidence = [dict(id=frame["id"], source_ms=frame["source_ms"]) for frame in frames]
    result = inspect(
        dict(
            operation="typed-decisions",
            model=effective_model,
            reasoning_effort="high",
            schema=schema,
            images=[frame["path"] for frame in frames],
            prompt="Answer the named questions using only the supplied evidence. Refuse if unsupported.\n"
            + json.dumps(dict(context=context, frames=evidence, questions=questions), ensure_ascii=False),
        ),
        folder,
        budget=budget,
    )
    answers = dict(answers=[dict(result[q["name"]], name=q["name"]) for q in questions])
    validate_answers(answers, questions)
    return answers


def speech_config(workers):
    return {
        "backend": {
            "transcriber": "dashscope",
            "transcription_model": "qwen-audio-3.1-asr-flash",
            "auto_select_hosted_models": False,
            "language": "ja",
            "transcription_workers": workers,
            "audio_prep_workers": 2,
            "fallback_transcriber": "",
            "fallback_transcription_model": "",
        },
        "alignment": {
            "model": CONFIG["alignment_model"],
            "offline_model_cache": CONFIG["alignment_offline"],
            "device": "auto",
            "max_split_depth": 4,
            "workers": 1,
            "emission_batch_size": 1,
            "torch_threads": 8,
        },
        "cleanup": {"backend": "none"},
        "vad": {"max_chunk_sec": 30.0, "min_speech_sec": 0.25, "min_silence_ms": 400, "speech_pad_ms": 200},
        "workflow": {"mode": "long-stream", "long_stream_min_chunks": 1, "transcription_scope": "all"},
    }


def record(stage, status, **kwargs):
    with WRITE:
        STATE["stages"][stage] = dict(status=status, elapsed_total_sec=time.monotonic() - START, **kwargs)
        STATE["budget"] = BUDGET.snapshot()
        save(ROOT / "run-state.json", STATE)
    print(json.dumps(dict(stage=stage, status=status, **kwargs), ensure_ascii=True), flush=True)


def model_values(value):
    if isinstance(value, dict):
        return {k: model_values(v) for k, v in value.items() if k not in {"path", "sha256", "_editor_source_facts"}}
    if isinstance(value, list):
        return [model_values(v) for v in value]
    return value


def editorial_payload(value):
    return prompt_records(model_values(value))


def planner_payload(value):
    from subtitler.editorial_context_format import planner_records
    from subtitler.editorial_prompt_projection import project

    return planner_records(project(model_values(value)))


def inspect(job, folder, *, retry_timeout=True, output_root=None, budget=None):
    job = dict(
        job, schema=compact_schema(job["schema"]), prompt=FORMAT_POLICY + "\n" + compact_prompt_json(job["prompt"])
    )
    return inspect_prepared(job, folder, retry_timeout=retry_timeout, output_root=output_root, budget=budget)


def inspect_prepared(job, folder, *, retry_timeout=True, output_root=None, budget=None):
    output_root = output_root or ROOT
    save(folder / "job.json", job)
    arguments = dict(job, images=[Path(p) for p in job.get("images", [])])
    timeout = arguments.pop("timeout_sec", 180)
    provider = inspection_provider(
        folder / "requests", request_budget=budget or BUDGET, timeout_sec=timeout, retry_timeout=retry_timeout
    )
    disposition = "cache_hit"

    def submit():
        nonlocal disposition
        result = provider.recover_completed(
            **dict(arguments, reasoning_effort=arguments.get("reasoning_effort", "low"))
        )
        if result is not None:
            disposition = "recovered"
            return result
        disposition = "submitted"
        return provider.inspect(**arguments)

    from subtitler.editorial_inspection_cache import reuse_or_inspect

    source = dict(source_id=SID, game_fingerprint=STATE["game_fingerprint"], mic_fingerprint=STATE["mic_fingerprint"])
    from subtitler.artifact_io import write_json_artifact
    from subtitler.editorial_run_metrics import measure

    with measure(
        output_root,
        INVOCATION_ID,
        "inspection",
        operation=job["operation"],
        model=job["model"],
        destination=str(folder),
    ) as timing:
        result, reuse = reuse_or_inspect(output_root / "inspection-cache", job, source, submit)
        timing.update(reuse, disposition=disposition)
        write_json_artifact(folder / "inspection-reuse.json", reuse)
        write_json_artifact(folder / "result.json", result)
        return result


def analysis_image(path, t, role="game", *, output_root=None):
    plan_path = ROOT / "recording-overlays/plan.json"
    if role != "game" or not plan_path.exists():
        return Path(path)
    from subtitler.recording_overlays import filter_image

    return filter_image(
        Path(path),
        (output_root or ROOT) / "overlay-filtered-images",
        load(plan_path),
        source_id=SID,
        source_digest=STATE["game_fingerprint"]["digest"],
        source_ms=t,
    )


RAW_FRAME_RECIPE_VERSION = 1
RAW_FRAME_RATE = 60


def game_crop_filter() -> str:
    layout = WIDE_LAYOUT
    return f"crop={layout.gameplay_width}:{layout.source_height}:0:0" if layout else ""


def face_crop_filter() -> str:
    layout = WIDE_LAYOUT
    if layout is None:
        return ""
    return f"crop={layout.source_width - layout.facecam_left}:{layout.facecam_bottom}:{layout.facecam_left}:0"


def has_facecam() -> bool:
    return GAME != MIC or WIDE_LAYOUT is not None


def frame(t, role="game", prefix="frames", *, suppress_overlays=True, output_root=None):
    from subtitler.editorial_frame_schedule import source_frame_seek_ms

    caller_root = Path(output_root or ROOT).resolve()
    path = caller_root / prefix / role / f"{t:09}.jpg"
    track = "game" if role == "game" else "mic"
    crop = game_crop_filter() if role == "game" else face_crop_filter()
    seek = source_frame_seek_ms(t, DURATION, RAW_FRAME_RATE)
    key = dict(
        digest=STATE[f"{track}_fingerprint"]["digest"],
        role=role,
        requested_ms=t,
        seek_ms=seek,
        duration_ms=DURATION,
        rate=RAW_FRAME_RATE,
        recipe=RAW_FRAME_RECIPE_VERSION,
    )
    if crop:
        key["crop"] = crop
    digest = hashlib.sha256(json.dumps(key, sort_keys=True).encode()).hexdigest()
    canonical = ROOT / "raw-frame-cache" / digest[:2] / f"{digest}.jpg"

    def extract(temporary):
        vf = ",".join(filter(None, (crop, "scale=960:-2")))
        source_path = str(GAME if role == "game" else MIC)
        with IO:
            for backoff_ms in (0, 50, 150, 500):
                probe_seek = max(0.0, seek - backoff_ms)
                subprocess.run(
                    [
                        ffmpeg_binary(),
                        "-v",
                        "error",
                        "-nostdin",
                        "-ss",
                        str(probe_seek / 1000),
                        "-i",
                        source_path,
                        "-frames:v",
                        "1",
                        "-vf",
                        vf,
                        "-strict",
                        "unofficial",
                        "-y",
                        str(temporary),
                    ],
                    check=True,
                )
                if temporary.exists() and temporary.stat().st_size > 0:
                    return
                if seek == 0:
                    break

    with FRAME_CACHE.raw_frame(canonical, path, extract, caller_root, prefix):
        if suppress_overlays:
            path = analysis_image(path, t, role, output_root=output_root)
        return dict(
            id=f"{role}-frame-{t}", source_ms=t, path=str(path), sha256=hashlib.sha256(path.read_bytes()).hexdigest()
        )


def collect_frames(frames, scope_ms, index, prefix="visual", context=None):
    from subtitler.editorial_visual_batches import frame_schema, project_observations

    folder = ROOT / prefix / f"{index:03}"
    packet = dict(source_id=SID, scope_ms=scope_ms, frames=frames, context=context or {})
    projected_path = folder / "projected.json"
    if projected_path.exists() and (folder / "packet.json").exists():
        stored = load(folder / "packet.json")
        if (
            [f["id"] for f in stored["frames"]] != [f["id"] for f in frames]
            or stored["scope_ms"] != scope_ms
            or stored.get("context", {}) != (context or {})
        ):
            raise ValueError("Visual batch cache differs from source ownership")
        return stored, load(projected_path)
    schema = frame_schema(VISUAL_SCHEMA, [f["id"] for f in frames])
    job = dict(
        operation=f"{prefix}-{index:03}",
        model="gpt-6-luna",
        reasoning_effort="high",
        images=[f["path"] for f in frames],
        schema=schema,
        prompt=VISUAL_PROMPT
        + "\nGame title: "
        + CONFIG["title"]
        + "\nCollect neutral evidence only. Use Japanese text. Do not infer unseen outcomes. Each required frame-ID key owns its corresponding image. Native scope below.\n"
        + json.dumps(editorial_payload(packet), ensure_ascii=False),
    )
    save(folder / "packet.json", packet)
    result = project_observations(inspect(job, folder), [f["id"] for f in frames])
    save(projected_path, result)
    return packet, result


def collect_window(a, b, index, role="game", step=3500, prefix="visual", context=None):
    folder = ROOT / prefix / f"{index:03}"
    if (folder / "result.json").exists() and (folder / "packet.json").exists():
        stored = load(folder / "packet.json")
        if (
            stored.get("scope_ms") == [a, b]
            and stored.get("sample_interval_ms") == step
            and stored.get("role", role) == role
            and stored.get("context", {}) == (context or {})
        ):
            return stored, load(folder / "result.json")
    stamps = sorted(set(list(range(a, b, step)) + [max(a, b - math.ceil(1000 / 60))]))
    with ThreadPoolExecutor(max_workers=2) as pool:
        frames = list(pool.map(lambda t: frame(t, role), stamps))
    packet = dict(
        source_id=SID, scope_ms=[a, b], sample_interval_ms=step, role=role, frames=frames, context=context or {}
    )
    rows = []
    requests = []

    def batch(item):
        part, first = item
        owned = frames[first : first + 20]
        end = frames[first + 20]["source_ms"] if first + 20 < len(frames) else b
        return collect_frames(
            owned, [owned[0]["source_ms"], end], part, prefix=f"{prefix}/{index:03}/batches", context=context
        )[1]

    with ThreadPoolExecutor(max_workers=BUDGET.luna_limit) as pool:
        results = list(pool.map(batch, enumerate(range(0, len(frames), 20))))
    for result in results:
        rows.extend(result["observations"])
        requests.extend(result["evidence_requests"])
    result = dict(observations=rows, evidence_requests=requests)
    save(folder / "packet.json", packet)
    save(folder / "result.json", result)
    record(f"{prefix}-{index:03}", "complete", scope_ms=[a, b], frames=len(frames), batches=math.ceil(len(frames) / 20))
    return packet, result


def audio(term_source=None):
    folder = ROOT / "audio"
    folder.mkdir(exist_ok=True)
    if (folder / "result.json").exists():
        previous = load(folder / "result.json")
        if previous["status"] == "ok":
            return previous
        attempt = folder / "attempts" / f"failed-{time.time_ns()}"
        attempt.mkdir(parents=True)
        for name in ["result.json", "usage.json"]:
            if (folder / name).exists():
                (folder / name).replace(attempt / name)
    wav = folder / "native.wav"
    if not wav.exists():
        pending = wav.with_name("native.partial.wav")
        with IO:
            subprocess.run(
                [
                    ffmpeg_binary(),
                    "-v",
                    "error",
                    "-nostdin",
                    "-i",
                    str(MIC),
                    "-map",
                    f"0:a:{MIC_AUDIO_TRACK}",
                    "-vn",
                    "-af",
                    "apad",
                    "-t",
                    str(DURATION / 1000),
                    "-ac",
                    "1",
                    "-ar",
                    "16000",
                    "-c:a",
                    "pcm_f32le",
                    "-y",
                    str(pending),
                ],
                check=True,
            )
        pending.replace(wav)
    pcm, sr = sf.read(wav, dtype="float32")
    if sr != 16000 or abs(len(pcm) / sr - DURATION / 1000) > 0.05:
        raise ValueError("Native audio duration mismatch")
    cfg = speech_config(4)
    save(folder / "config.json", cfg)
    config = load_workflow_config("hosted", folder / "config.json")
    usage = ApiUsageLedger()

    class BudgetBackend(ExistingPipelineBackend):
        def _build_transcriber(self, request, vad_session=None):
            adapter = super()._build_transcriber(request, vad_session)
            bind_transcription_budget(adapter, BUDGET)
            if term_source is not None:
                from subtitler.regional_terminology import ScopedTranscriber

                adapter.primary = ScopedTranscriber(adapter.primary, term_source, SID, folder / "scoped-requests")
                if adapter.fallback is not None:
                    raise ValueError("Regional vocabulary profile has no fallback transcriber")
            return adapter

    backend = BudgetBackend(config, usage, PipelineProfiler(False, None))
    request = TranscriptionRequest(
        input_path=MIC,
        wav_path=wav,
        duration_sec=DURATION / 1000,
        sample_rate=sr,
        language="ja",
        temp_dir=folder,
        sidecar_base=None,
        glossary=[],
        metadata=dict(samples=pcm),
    )
    result = asdict(backend.transcribe(request))
    save(folder / "result.json", result)
    save(folder / "usage.json", [asdict(r) for r in usage.rows])
    if result["status"] != "ok":
        raise RuntimeError("Hosted audio did not complete cleanly; result preserved")
    record("audio", "complete", segments=len(result["segments"]), cost_usd=usage.total_cost_usd)
    return result


def semantic_projection(result, semantic=None):
    diagnostics = {int(p.stem.rsplit("-", 1)[1]): load(p) for p in (ROOT / "audio").glob("alignment-vad-*.json")}
    segments = restore_alignment_regions(result["segments"], diagnostics)
    return refresh_semantic_projection(segments, semantic)


def voice_packet(result, *, semantic=None, vocal_observations=()):
    pcm, sr = sf.read(ROOT / "audio/native.wav", dtype="float32")
    observations = tuple(vocal_observations or ())
    activities, audit = transcribed_voice_activities(
        result, pcm=pcm, sample_rate=sr, duration_ms=DURATION, vocal_observations=observations
    )
    semantic = semantic_projection(result, semantic)
    out = planner_speech_evidence(activities, semantic, source_id=SID, scope_ms=(0, DURATION))
    save(ROOT / "audio/planner-evidence.json", out)
    save(
        ROOT / "audio/voice-recovery.json",
        dict(audit, input_signature=voice_input_signature(result, vocal_observations=observations)),
    )
    return out


def voice_input_signature(result, *, vocal_observations=()):
    wav = ROOT / "audio/native.wav"
    stat = wav.stat()
    observations = tuple(vocal_observations or ())
    return dict(
        version=RECOVERY_VERSION,
        source_id=SID,
        duration_ms=DURATION,
        semantic_projection_version=SEMANTIC_PROJECTION_VERSION,
        alignment_region_diagnostics={
            p.name: hashlib.sha256(p.read_bytes()).hexdigest()
            for p in sorted((ROOT / "audio").glob("alignment-vad-*.json"))
        },
        result_sha256=hashlib.sha256(json.dumps(result, sort_keys=True, ensure_ascii=False).encode("utf8")).hexdigest(),
        vocal_observations_sha256=hashlib.sha256(
            json.dumps(list(observations), sort_keys=True, ensure_ascii=False).encode("utf8")
        ).hexdigest(),
        native_size=stat.st_size,
        native_mtime_ns=stat.st_mtime_ns,
    )


def ensure_voice_packet(result, *, vocal_observations=None):
    path = ROOT / "audio/planner-evidence.json"
    audit = ROOT / "audio/voice-recovery.json"
    if vocal_observations is None and (ROOT / "features/combined.json").exists():
        vocal_observations = load(ROOT / "features/combined.json").get("vocal_observations", ())
    observations = tuple(vocal_observations or ())
    signature = voice_input_signature(result, vocal_observations=observations)
    if path.exists() and audit.exists():
        saved = load(audit)
        previous = saved.get("input_signature", {})
        if previous == signature:
            return load(path)
        native_keys = [
            "version",
            "source_id",
            "duration_ms",
            "result_sha256",
            "vocal_observations_sha256",
            "native_size",
            "native_mtime_ns",
        ]
        if all(previous.get(k) == signature[k] for k in native_keys):
            cached = load(path)
            cached["semantic_speech"] = semantic_projection(result, cached["semantic_speech"])
            out = reconcile_speech_timing(cached)
            save(path, out)
            save(audit, dict(saved, input_signature=signature))
            return out
    semantic = load(path)["semantic_speech"] if path.exists() else None
    return voice_packet(result, semantic=semantic, vocal_observations=observations)


def raw_packet(a, b, frames, observations, speech, shared):
    local_frames = [f for f in frames if a <= f["source_ms"] < b]
    protection = [v for v in speech["protected_audio"] if v["start_ms"] < b and v["end_ms"] > a]
    semantics, crossing = project_semantic_context(speech["semantic_speech"], scope_ms=(a, b))
    refs = [
        dict(id=f["id"], kind="native_frame", start_ms=f["source_ms"], end_ms=f["source_ms"] + 1) for f in local_frames
    ] + semantics
    stamps = sorted(
        set(
            [a, b]
            + [f["source_ms"] for f in local_frames]
            + [math.floor(v["start_ms"]) for v in protection]
            + [math.ceil(v["end_ms"]) for v in protection]
        )
    )
    stamps = [t for t in stamps if a <= t <= b and not any(v["start_ms"] < t < v["end_ms"] for v in protection)]
    if not stamps or stamps[0] != a or stamps[-1] != b:
        raise ValueError("Story-unit boundary splits voice")
    boundaries = [dict(id=f"b-{i:04}", source_ms=t) for i, t in enumerate(stamps)]
    roles = {"character_subtitle": "character_dialogue", "ui": "other_ui", "none": "none", "uncertain": "uncertain"}
    fm = {f["id"]: f for f in local_frames}
    obs = [o for o in observations if o["frame_id"] in fm]
    # Dialogue display envelopes are source-owned. Recomputing them from a local
    # crop would invent an open end even when its closure was already collected.
    source_frames = {f["id"]: f for f in frames}
    game_obs = [o for o in observations if o["frame_id"].startswith("game-")]
    all_guards = (
        sampled_dialogue_guards(
            [
                dict(
                    frame_id=o["frame_id"],
                    source_ms=source_frames[o["frame_id"]]["source_ms"],
                    text_role=roles[o["dialogue_role"]],
                )
                for o in game_obs
            ],
            source_id=SID,
            source_digest=STATE["game_fingerprint"]["digest"],
            max_sample_gap_ms=3500,
        )
        if game_obs
        else []
    )
    guards = [g for g in all_guards if g["start_ms"] <= b and g["end_ms"] >= a]
    return dict(
        source_id=SID,
        scope_ms=[a, b],
        export_rate=60,
        frames=local_frames,
        boundaries=boundaries,
        evidence=refs,
        protected_audio=protection,
        semantic_speech=semantics,
        crossing_transcript_context=crossing,
        speech_timing_policy=SPEECH_TIMING_POLICY,
        context_voice_owners=speech_timing_context(speech, semantics + crossing)["protected_audio"],
        local_words=[],
        protected_game_dialogue=guards,
        protected_visual_transitions=[],
        require_narration_purpose=True,
        exterior_game_audio_retained=True,
        connected_episode_observations=obs,
        shared_story=shared,
        limitations=[
            "Semantic text is approximate, not exact speech timing.",
            "Sparse visual samples cannot certify a moment between frames; keep uncertain transitions whole or request denser evidence.",
        ],
    )


def make_packet(a, b, frames, observations, speech, shared):
    from subtitler.editorial_feature_handoff import compose_feature_packet
    from subtitler.editorial_voice_cut_margin import voice_cut_envelopes
    from subtitler.game_dialogue_evidence import (
        assert_game_dialogue_boundary,
        cut_safe_dialogue_guards,
        read_native_dialogue_crop,
        refine_dialogue_display_edges,
        stationary_subtitle_predicate,
    )

    packet = raw_packet(
        a,
        b,
        frames,
        observations,
        speech,
        {k: v for k, v in shared.items() if k not in {"event_map", "gameplay_references"}},
    )
    if "event_map" in shared:
        from subtitler.editorial_event_relationships import event_context

        packet["event_context"] = event_context(shared["event_map"], [a, b])
    if "gameplay_references" in shared:
        from subtitler.editorial_gameplay_references import reference_context

        packet["gameplay_references"] = reference_context(shared["gameplay_references"], a, b)
    graph_file = ROOT / "visual/state-graph.json"
    if graph_file.exists():
        from .dense_visual_graph import graph_context

        packet["visual_state_graph"] = graph_context([a, b], load(graph_file))
    features = load(ROOT / "features/combined.json")
    voice_envelopes = voice_cut_envelopes(packet["protected_audio"], rate=60, duration_ms=DURATION)
    region_path = ROOT / "features/subtitle-crop-region.json"
    region = load(region_path).get("region") if region_path.exists() else None
    if region and STATE["game_fingerprint"]["digest"] == features["game_digest"] and features["source_id"] == SID:
        layout = WIDE_LAYOUT
        bounds = (0, 0, layout.gameplay_width, layout.source_height) if layout else None

        def read_crops(first, last):
            with IO:
                return read_native_dialogue_crop(GAME, region, first, last, RAW_FRAME_RATE, frame_bounds=bounds)

        choice_times = {r["source_ms"] for r in packet["boundaries"]}
        choice_times.update(
            r["candidate_ms"] for r in features.get("visual_cut_choices", []) if a < r["candidate_ms"] < b
        )
        choice_times.update(v["end_ms"] for v in voice_envelopes if a < v["end_ms"] < b)
        known = set(choice_times)
        for lane in ("protected_game_dialogue", "optional_game_dialogue"):
            overlay = []
            for guard in features.get(lane, []):
                start, end = guard["start_ms"], guard["end_ms"]
                refined = guard
                if (
                    guard["source_id"] == SID
                    and guard["source_digest"] == features["game_digest"]
                    and start < b
                    and end > a
                    and 0 <= start < end < DURATION
                    and not guard.get("open_start")
                    and not guard.get("open_end")
                ):
                    ids = guard["evidence_frame_ids"]
                    if ids and all(key.startswith("game-frame-") and key[11:].isdigit() for key in ids):
                        positives = [int(key[11:]) for key in ids]
                        refined = refine_dialogue_display_edges(
                            guard,
                            (min(positives), max(positives)),
                            read_frames=read_crops,
                            same_subtitle=stationary_subtitle_predicate,
                            rate=RAW_FRAME_RATE,
                        )
                overlay.append(refined)
                if refined is not guard:
                    for t in (refined["start_ms"], refined["end_ms"]):
                        if a < t < b and t not in known:
                            packet["boundaries"].append(dict(id=f"dialogue-display-edge-{t}", source_ms=t))
                            known.add(t)
            features[lane] = overlay
    packet = compose_feature_packet(packet, features)
    packet["voice_cut_envelopes"] = voice_envelopes
    dialogue = cut_safe_dialogue_guards(packet)
    for v in packet["voice_cut_envelopes"]:
        t = v["end_ms"]
        if not a < t < b or any(g["start_ms"] < t < g["end_ms"] for g in packet["protected_visual_transitions"]):
            continue
        try:
            assert_game_dialogue_boundary(t, dialogue)
        except ValueError:
            continue
        if not any(x["source_ms"] == t for x in packet["boundaries"]):
            packet["boundaries"].append(dict(id="tail-" + v["id"], source_ms=t))
    packet["boundaries"] = [
        x
        for x in packet["boundaries"]
        if x["source_ms"] in [a, b]
        or not any(v["start_ms"] < x["source_ms"] < v["end_ms"] for v in packet["voice_cut_envelopes"])
    ]
    packet["boundaries"].sort(key=lambda x: x["source_ms"])
    return packet


def structure(frames, observations, speech):
    from types import SimpleNamespace
    from subtitler.editorial_split_structure import build_structure

    return build_structure(SimpleNamespace(**globals()), frames, observations, speech)


def structure_combined(frames, observations, speech):
    """Preserved monolithic comparator; canonical structure uses independent contracts."""
    from subtitler.editorial_context_format import TABLE_POLICY
    from subtitler.editorial_source_structure import source_unit_capacity, resolve_source_units
    from subtitler.editorial_event_relationships import EVENT_POLICY, event_map_schema, resolve_event_map

    packet = make_packet(0, DURATION, frames, observations, speech, {})
    ids = [b["id"] for b in packet["boundaries"]]
    item = dict(
        type="object",
        properties=dict(
            id=dict(type="string"),
            start_id=dict(type="string", enum=ids),
            end_id=dict(type="string", enum=ids),
            kind=dict(type="string", enum=["ordinary", "wave_retries", "boss_retries"]),
            purpose_ja=dict(type="string"),
        ),
        required=["id", "start_id", "end_id", "kind", "purpose_ja"],
        additionalProperties=False,
    )
    schema = dict(
        type="object",
        properties=dict(
            story_ja=dict(type="string"),
            units=dict(type="array", minItems=1, maxItems=source_unit_capacity(DURATION), items=item),
        ),
        required=["story_ja", "units"],
        additionalProperties=False,
    )
    schema["properties"]["event_map"] = event_map_schema([f["id"] for f in frames], source_unit_capacity(DURATION) * 4)
    schema["required"].append("event_map")
    # Root partitioning needs the complete chronological evidence, not duplicated fine-plan catalogs.
    root_context = dict(
        source_id=SID,
        scope_ms=packet["scope_ms"],
        boundaries=packet["boundaries"],
        frames=[dict(id=f["id"], source_ms=f["source_ms"]) for f in packet["frames"]],
        observations=packet["connected_episode_observations"],
        semantic_speech=packet["semantic_speech"],
        protected_audio=packet["protected_audio"],
        voice_cut_envelopes=packet["voice_cut_envelopes"],
        speech_timing_policy=SPEECH_TIMING_POLICY,
        vocal_observations=packet["vocal_observations"],
        vocal_inspection_unknowns=packet["vocal_inspection_unknowns"],
        protected_visual_transitions=packet["protected_visual_transitions"],
        protected_game_dialogue=packet["protected_game_dialogue"],
        reference_facts=packet.get("reference_facts", []),
        limitations=packet["limitations"]
        + [
            "Supplied root boundary choices already obey native voice/tail and visual protection. Transcript text is approximate. Full provenance and fine-plan catalogs remain in preserved source packets."
        ],
    )
    if "visual_state_graph" in packet:
        root_context["visual_state_graph"] = packet["visual_state_graph"]
    if (ROOT / "meaning/validated.json").exists():
        from subtitler.editorial_thought_context import validate_thoughts

        root_context["connected_thoughts"] = validate_thoughts(
            load(ROOT / "meaning/validated.json"), speech["semantic_speech"]
        )
    job = dict(
        operation="whole-source-structure",
        model="gpt-6.1-sol",
        reasoning_effort="low",
        timeout_sec=600,
        schema=schema,
        images=[],
        prompt="Build coherent top-down editing units across this complete source, not cuts. Partition all source time with exact provided boundary IDs, ordered and gap-free. Prefer unit edges between complete connected thoughts, not acoustic pauses inside them; when ownership crosses a thought, keep its dependency visible in the purpose. Choose natural connected activities and story/encounter units; do not impose equal-time windows. Repeated-encounter routing requires visible or spoken evidence of actual retries, not merely action genre. Keep each whole repeated encounter owned together. Use Japanese. No target duration. Keep the output concise.\n"
        + TABLE_POLICY
        + "\n"
        + json.dumps(planner_payload(root_context), ensure_ascii=False, separators=(",", ":")),
    )
    job["prompt"] += "\n" + EVENT_POLICY
    job["prompt"] += (
        "\nCoverage contract: first start_id must be "
        + packet["boundaries"][0]["id"]
        + " at 0ms; last end_id must be "
        + packet["boundaries"][-1]["id"]
        + " at "
        + str(DURATION)
        + "ms. Use as many natural units as needed within the runtime-scaled ceiling; never omit a source tail."
    )
    feedback = ""
    for attempt in range(3):
        folder = ROOT / "structure" if not attempt else ROOT / "structure" / f"contract-{attempt}"
        candidate = inspect(dict(job, prompt=job["prompt"] + feedback), folder)
        try:
            result = resolve_source_units(candidate, packet["boundaries"], DURATION)
            result["event_map"] = resolve_event_map(candidate["event_map"], frames)
            break
        except ValueError as error:
            if attempt == 2:
                raise
            feedback = (
                "\nThe previous partition failed ownership validation: "
                + str(error)
                + ". Return a fresh complete partition, with unique unit identities and the required final boundary."
            )
    save(ROOT / "structure/validated.json", result)
    return result


def planning_prompt():
    from subtitler.editorial_planner_guidance import PLANNER_CONTRACT
    from subtitler.editorial_context_format import TABLE_POLICY

    return PLANNER_CONTRACT + "\n" + TABLE_POLICY


def local(unit, index, frames, observations, speech, shared):
    folder = ROOT / "local" / f"{index:03}"
    packet = make_packet(unit["start_ms"], unit["end_ms"], frames, observations, speech, shared)
    schema = bind_local_schema(PLAN_SCHEMA, packet)
    chosen = packet["frames"]

    prompt = (
        planning_prompt()
        + "\nThis is a new full-file test. Shared story structure is context, not a demanded edit. Your assigned unit is "
        + json.dumps(unit, ensure_ascii=False)
        + ". All other units are handled separately. Unverified transcript spans are approximate context; do not treat their long envelopes as protected voice. For boundary uncertainty use the nearest evidenced whole event or retain continuously. No mandatory edit count or runtime target.\n"
        + json.dumps(editorial_payload(packet), ensure_ascii=False)
    )
    if unit["kind"] == "ordinary":
        prompt += "\nOrdinary passage: do not apply repeated-attempt rules unless retries are evidenced."
    else:
        prompt += "\nRepeated encounter: preserve meaningful new progress and distinct reactions; avoid repeating preprogrammed setup. Wave retries may be assembled from demonstrated progress; a single multiphase boss favors one complete winning attempt."
    save(folder / "packet.json", packet)
    value = inspect(
        dict(
            operation=f"local-{index:03}",
            model="gpt-6.1-sol",
            reasoning_effort="low",
            images=[f["path"] for f in chosen],
            schema=schema,
            prompt=prompt,
        ),
        folder,
    )
    if value["continuation_status"] != "sufficient_context":
        raise ValueError("Planner explicitly requires more evidence before export")
    plan = validate_local_plan(value, packet)
    validate_unit_ledger(plan["unit_ledger"], plan["sections"], packet["evidence"])
    validate_entry_pacing(plan["entry_context_audits"], plan, packet)
    validate_native_readiness(plan, packet)
    plan = derive_native_entry_ids(plan, packet)
    save(folder / "validated.json", plan)
    record(f"local-{index:03}", "complete", scope_ms=packet["scope_ms"], sections=len(plan["sections"]))
    return plan


def export(plans, speech):
    from subtitler.editorial_boundary_compile import assert_export_fades, project_export
    from subtitler.planner_speech_evidence import validate_voice_marker_agreement

    owners = [(i, plan, load(ROOT / "local" / f"{i:03}" / "packet.json")) for i, plan in enumerate(plans)]
    validate_voice_marker_agreement(speech, [packet for _, _, packet in owners])
    all_sections = [s for p in plans for s in p["sections"]]
    cursor = 0
    for s in all_sections:
        if s["start_ms"] != cursor:
            raise ValueError("Full export source coverage gap")
        cursor = s["end_ms"]
    if cursor != DURATION:
        raise ValueError("Full export source tail missing")
    clips, joins = project_export(owners)
    assert_export_fades(owners, joins)
    rows = [clip.section for clip in clips]
    if not rows:
        summary = dict(
            status="zero_retained",
            artifact=None,
            source_seconds=DURATION / 1000,
            output_seconds=0,
            cuts=0,
            narrations=0,
        )
        save(ROOT / "summary.json", summary)
        return summary
    from subtitler.narration_consolidation_markers import consolidation_markers

    parents = [parent for _, _, packet in owners for parent in packet.get("narration_consolidations", [])]
    anchor_frames = {f["id"]: f for _, _, packet in owners for f in packet["frames"]}
    thoughts = list({g["id"]: g for _, _, packet in owners for g in packet.get("speech_thoughts", [])}.values())
    sections = []
    cuts = []
    voices = []
    narrations = []
    narration_owners = []
    facts = []
    topics = []
    transitions = []
    cursor = 0
    for join in joins:
        out_ms, in_ms = join.edges
        start = (join.right.first_output_frame - 1) / 60
        cuts.append(
            ExoMarker(
                start,
                min(start + 2, join.right.last_output_frame / 60),
                f"カット{len(cuts) + 1}：{(in_ms - out_ms) / 1000:.1f}秒省略",
            )
        )
        if fade_range := join.fade_output_range:
            first, last = fade_range
            transitions.append((first, last - first + 1, join.right.section["transition"]))
    for clip in clips:
        s = clip.section
        a, b = s["start_ms"], s["end_ms"]
        cursor = (clip.first_output_frame - 1) / 60
        duration = (clip.last_output_frame - clip.first_output_frame + 1) / 60
        if s["treatment"] == "narrate":
            narrations.append(ExoMarker(cursor, cursor + duration, "ナレーション：" + s["narration_purpose"]))
            narration_owners.append(s["narration_owner"])
            for f in s["facts"]:
                anchor = anchor_frames[f["anchor_frame_id"]]
                when = cursor + (anchor["source_ms"] - a) / 1000
                facts.append(ExoMarker(when, min(when + 3, cursor + duration), f["statement"]))
        else:
            for g in thoughts:
                lo, hi = max(a, g["start_ms"]), min(b, g["end_ms"])
                if lo < hi:
                    topics.append(
                        ExoMarker(cursor + (lo - a) / 1000, cursor + (hi - a) / 1000, "話題：" + g["meaning_ja"])
                    )
            for v in speech["protected_audio"]:
                lo, hi = max(a, v["start_ms"]), min(b, v["end_ms"])
                if lo < hi:
                    voices.append(ExoMarker(cursor + (lo - a) / 1000, cursor + (hi - a) / 1000, v["id"]))
        sections.append((a, b, ""))
    cursor = clips[-1].last_output_frame / 60
    narrations = cohesive_narration_markers(narrations, narration_owners)
    broad, inserts = consolidation_markers(rows, parents)
    if parents:
        narrations = [
            m
            for m in narrations
            if not any(p.start_time <= m.start_time and m.end_time <= p.end_time + 0.02 for p in broad)
        ] + broad
        voices = [
            m
            for m in voices
            if not any(p.start_time <= m.start_time and m.end_time <= p.end_time + 0.02 for p in broad)
        ]
    from subtitler.editorial_cutscene_policy import cutscene_markers

    structure_path = ROOT / "structure/validated.json"
    fixed_scenes = []
    if structure_path.exists():
        for unit in load(structure_path)["units"]:
            if unit["kind"] == "cutscene":
                scene = unit["fixed_passage"]
                for visual in [scene, *scene.get("shared_voice_members", [])]:
                    fixed_scenes.append(dict(start_ms=visual["visual_start_ms"], end_ms=visual["visual_end_ms"],
                                             provisional=(visual.get("visual_confirmation") or {}).get("exit_status")
                                             == "provisional"))
    scenes = cutscene_markers(rows, fixed_scenes)
    scenes = [
        ExoMarker(marker.start_time, marker.end_time, marker.text + "（終了未確認）") if scene["provisional"] else marker
        for scene, marker in zip(fixed_scenes, scenes, strict=True)
    ]
    from subtitler.exo import time_to_frame
    from subtitler.narration_consolidation_markers import coincident_fact_markers

    def _non_overlapping_markers(markers):
        ordered = sorted(markers, key=lambda m: (m.start_time, m.end_time))
        cleaned = []
        prev_end_frame = 0
        for m in ordered:
            start_frame = max(time_to_frame(m.start_time, 60), prev_end_frame + 1)
            end_frame = time_to_frame(m.end_time, 60) - 1
            if end_frame < start_frame:
                continue
            cleaned.append(ExoMarker((start_frame - 1) / 60, end_frame / 60, m.text))
            prev_end_frame = end_frame
        return cleaned

    facts = _non_overlapping_markers(coincident_fact_markers(facts))
    cuts = _non_overlapping_markers(cuts)
    voices = _non_overlapping_markers(voices)
    narrations = _non_overlapping_markers(narrations)
    topics = _non_overlapping_markers(topics)
    # Preserve overlapping provisional and verified scene markers; review_media allocates layers.
    path = review_media.review(
        ROOT,
        load(ROOT / "source.json"),
        "canonical-full-integrated-edit",
        sections,
        [cuts, voices, narrations, facts, topics, inserts, scenes],
        show_labels=False,
    )
    has_overlay = has_facecam()
    if transitions:
        from subtitler.editorial_native_transition import NATIVE_TRANSITION_TYPES

        text = path.read_text(encoding="cp932")
        ref = review_media.CROSSFADE.read_text(encoding="cp932")
        for frame_index, count, transition_kind in transitions:
            text = add_scene_change(
                text,
                ref,
                incoming_frame=frame_index,
                duration_frames=count,
                media_layers=4 if has_overlay else 2,
                transition_type=NATIVE_TRANSITION_TYPES[transition_kind],
            )
        write_exo(path, text)
    integrity = verify(path, paired=has_overlay)
    summary = dict(
        artifact=str(path),
        integrity=integrity,
        source_seconds=DURATION / 1000,
        output_seconds=cursor,
        cutscenes=len(scenes),
        cuts=len(cuts),
        cut_locations_sec=[m.start_time for m in cuts],
        narrations=len(narrations),
        narration_reference_sections=sum(s["treatment"] == "narrate" for s in rows),
        runner_elapsed_sec=time.monotonic() - START,
        runtime_measurement="elapsed since this process started; may reuse checkpoints, not a full clean-run benchmark",
        budget=BUDGET.snapshot(),
    )
    save(ROOT / "summary.json", summary)
    return summary
