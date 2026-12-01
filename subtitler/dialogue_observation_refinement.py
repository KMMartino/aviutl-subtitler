"""Replace overlapping coarse observations with a complete source-bound scan."""
from typing import Any


def refine_dialogue_observations(
    coarse: list[dict[str, Any]], dense: list[dict[str, Any]], *,
    source_id: str, dense_source_id: str,
    source_digest: str, dense_source_digest: str,
    scope_ms: tuple[int, int], sample_interval_ms: int,
) -> list[dict[str, Any]]:
    a, b = scope_ms
    if not source_id or source_id != dense_source_id or not source_digest or source_digest != dense_source_digest:
        raise ValueError("Dialogue refinement belongs to a different source")
    if not 0 <= a < b or type(sample_interval_ms) is not int or sample_interval_ms <= 0:
        raise ValueError("Invalid dense observation coverage")
    stamps = [r["source_ms"] for r in dense]
    if (
        not stamps or stamps != sorted(set(stamps)) or stamps[0] != a
        or not b - sample_interval_ms <= stamps[-1] < b
        or any(y - x > sample_interval_ms for x, y in zip(stamps, stamps[1:]))
    ):
        raise ValueError("Incomplete dense scan cannot replace coarse protection")
    # A complete sample schedule is not continuous frame coverage. Retain
    # valid coarse observations between dense timestamps, including brief text.
    merged = {r["source_ms"]: dict(r) for r in coarse}
    for row in dense:
        stamp = row["source_ms"]
        prior = merged.get(stamp)
        current = dict(row)
        if prior and prior["text_role"] != current["text_role"]:
            current["text_role"] = "uncertain"
        merged[stamp] = current
    return [merged[stamp] for stamp in sorted(merged)]
