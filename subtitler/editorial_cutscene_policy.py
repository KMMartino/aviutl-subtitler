"""Deterministic whole-footage cutscene preservation and review markers."""
from typing import Any

from .editorial_local_plan import evidence_owned
from .exo import time_to_frame
from .models import ExoMarker

CUTSCENE_POLICY = (
    "Cutscene: preserve the full original scene, its dialogue and visual progression. "
    "Use a single continuous keep with original audio, without internal cuts, added fades, "
    "or narration. The output flags this range so the user can decide whether to shorten it."
)
LABEL = "カットシーン検出"


def preserved_scene_plan(packet: dict[str, Any]) -> dict[str, Any]:
    return continuous_keep_plan(packet, packet["fixed_passage"]["purpose_ja"], "cutscene")


def continuous_keep_plan(packet: dict[str, Any], reason: str, ledger_id: str) -> dict[str, Any]:
    a, b = packet["scope_ms"]
    ids = {p["source_ms"]: p["id"] for p in packet["boundaries"]}
    refs = [r for r in packet["evidence"] if evidence_owned(r, a, b, packet["export_rate"])]
    full = [r for r in refs if a <= r["start_ms"] < r["end_ms"] <= b]
    if not full:
        raise ValueError("A continuous keep needs owned source evidence")
    ref = next((r["id"] for r in full if r["kind"] == "native_frame"), full[0]["id"])
    end_ref = next((r["id"] for r in reversed(full) if r["kind"] == "native_frame"), ref)
    return dict(source_id=packet["source_id"], storyline=reason,
                continuation_status="sufficient_context", missing_context=[], entry_context_audits=[],
                routing_deviation_ja="", sections=[dict(start_id=ids[a], end_id=ids[b],
                    treatment="keep", reason=reason, evidence_ids=[ref], facts=[],
                    relation="continuous", transition="hard", duration_frames=0, narration_purpose="")],
                unit_ledger=[dict(id=ledger_id, meaning_ja=reason, setup_ids=[ref],
                                  outcome_ids=[end_ref], selection="keep_setup_and_outcome")])


def cutscene_markers(rows: list[dict[str, Any]], scenes: list[dict[str, Any]],
                     rate: int = 60) -> list[ExoMarker]:
    offsets = []
    cursor = 0
    def frame(ms: float) -> int:
        return time_to_frame(ms/1000, rate)
    for row in rows:
        a, b = row["start_ms"], row["end_ms"]
        offsets.append((row, cursor))
        cursor += frame(b) - frame(a)
    result = []
    for scene in scenes:
        a, b = scene["start_ms"], scene["end_ms"]
        for row, offset in offsets:
            lo, hi = row["start_ms"], row["end_ms"]
            if row["treatment"] == "keep" and lo <= a < b <= hi:
                result.append(ExoMarker((offset + frame(a) - frame(lo))/rate,
                                        (offset + frame(b) - frame(lo))/rate, LABEL))
                break
        else:
            raise ValueError("A locked cutscene is missing or discontinuous in the export")
    return result
