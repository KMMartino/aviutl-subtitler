"""Native black plateaus are handoffs inside a confirmed fade transition."""

from typing import Any


def black_handoffs(
    metrics: list[dict[str, Any]],
    *,
    confirmed_fade: bool,
    source_id: str,
    source_digest: str,
    fps: float,
    normal_ms: float,
) -> list[dict[str, Any]]:
    """Require native continuity, a bounded black plateau and visible image either side.

    Darkness alone never establishes a transition. The caller supplies a separately
    observed fade role and completed-gameplay frame. Pixel measurements only localize
    the black handoff; they do not make the editorial keep/remove decision.
    """
    if not source_id or len(source_digest) != 64 or fps <= 0:
        raise ValueError("Native fade measurements need source ownership")
    if not confirmed_fade:
        return []
    step = 1000 / fps
    if not metrics or any(abs(b["source_ms"] - a["source_ms"] - step) > 0.01 for a, b in zip(metrics, metrics[1:])):
        raise ValueError("Fade localization requires consecutive native frames")
    result = []
    i = 0
    while i < len(metrics):
        if not (metrics[i]["mean"] <= 5 and metrics[i]["p99"] <= 8):
            i += 1
            continue
        first = i
        while i < len(metrics) and metrics[i]["mean"] <= 5 and metrics[i]["p99"] <= 8:
            i += 1
        end = i
        if end - first < 3 or first == 0 or end == len(metrics):
            continue
        before = metrics[max(0, first - round(fps / 2)) : first]
        after = [m for m in metrics[end:] if m["source_ms"] <= normal_ms]
        if not before or not after or max(m["mean"] for m in before) < 12 or max(m["mean"] for m in after) < 12:
            continue
        if max(m["mean"] for m in metrics[first:end]) - min(m["mean"] for m in metrics[first:end]) > 1:
            continue
        if normal_ms < metrics[end]["source_ms"]:
            continue
        result.append(
            dict(
                source_id=source_id,
                source_digest=source_digest,
                start_ms=metrics[first]["source_ms"],
                end_ms=metrics[end]["source_ms"],
                native_frames=end - first,
                candidate_ms=metrics[(first + end) // 2]["source_ms"],
                normal_ms=normal_ms,
                timing_basis="native_black_plateau_in_confirmed_fade",
            )
        )
    return result


def protect_fade_sides(guards: list[dict[str, Any]], handoffs: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Replace an episode guard with protected fade sides around its safe black gap."""
    result = [dict(g) for g in guards]
    for h in handoffs:
        matches = [
            g
            for g in result
            if g["source_id"] == h["source_id"]
            and g["source_digest"] == h["source_digest"]
            and g["start_ms"] < h["start_ms"] < g["end_ms"]
        ]
        if len(matches) != 1:
            raise ValueError("Black handoff lacks one owning visual episode")
        g = matches[0]
        result.remove(g)
        result.extend(
            [
                dict(g, end_ms=h["start_ms"], open_end=False, timing_basis="confirmed_fade_out_to_black"),
                dict(
                    g,
                    start_ms=h["end_ms"],
                    end_ms=max(g["end_ms"], h["normal_ms"]),
                    open_start=False,
                    open_end=False,
                    timing_basis="confirmed_fade_back_to_gameplay",
                ),
            ]
        )
    return sorted(result, key=lambda g: g["start_ms"])
