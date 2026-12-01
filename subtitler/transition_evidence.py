"""Protect short interaction/transition episodes through observed completion."""

from typing import Any


def transition_guards(
    observations: list[dict[str, Any]],
    *,
    source_id: str,
    source_digest: str,
    event_kind: str,
    max_sample_gap_ms: int = 500,
) -> list[dict[str, Any]]:
    if not source_id or len(source_digest) != 64 or max_sample_gap_ms <= 0:
        raise ValueError("Transition evidence needs source ownership")
    if event_kind not in {"interaction", "scripted_transition", "player_action", "uncertain"}:
        raise ValueError("Unknown transition evidence kind")
    rows = sorted(observations, key=lambda r: r["source_ms"])
    if (
        len({r["source_ms"] for r in rows}) != len(rows)
        or any(r["phase"] not in {"active", "settled", "uncertain"} for r in rows)
        or any(b["source_ms"] - a["source_ms"] > max_sample_gap_ms for a, b in zip(rows, rows[1:]))
    ):
        raise ValueError("Transition evidence must be dense, unique and classified")
    if event_kind not in {"interaction", "scripted_transition"}:
        return []
    result = []
    start = None
    for i, row in enumerate(rows):
        if start is None and row["phase"] in {"active", "uncertain"}:
            start = i
        if start is not None and row["phase"] == "settled" and i + 1 < len(rows) and rows[i + 1]["phase"] == "settled":
            result.append(
                dict(
                    source_id=source_id,
                    source_digest=source_digest,
                    start_ms=rows[start]["source_ms"],
                    end_ms=row["source_ms"],
                    open_start=start == 0,
                    open_end=False,
                    evidence_frame_ids=[r["frame_id"] for r in rows[start : i + 2]],
                    timing_basis="dense_transition_until_confirmed_settling",
                    exact_event_timing_verified=False,
                )
            )
            start = None
    if start is not None:
        result.append(
            dict(
                source_id=source_id,
                source_digest=source_digest,
                start_ms=rows[start]["source_ms"],
                end_ms=rows[-1]["source_ms"],
                open_start=start == 0,
                open_end=True,
                evidence_frame_ids=[r["frame_id"] for r in rows[start:]],
                timing_basis="dense_transition_without_confirmed_completion",
                exact_event_timing_verified=False,
            )
        )
    return result


def assert_transition_boundary(point_ms: float, guards: list[dict[str, Any]]) -> None:
    if any(
        g["start_ms"] < point_ms < g["end_ms"]
        or (g["open_end"] and point_ms >= g["start_ms"] and point_ms == g["end_ms"])
        for g in guards
    ):
        raise ValueError("Media cut splits an unfinished visual transition")
