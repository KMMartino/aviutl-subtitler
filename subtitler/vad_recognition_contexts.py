"""Use native speech islands to bound recognition before word alignment."""
from typing import Any


def recognition_contexts(intervals: list[dict[str, Any]], *, duration_ms: int,
                         gap_ms: int = 1500, max_group_ms: int = 20000, pad_ms: int = 200) -> list[dict[str, int]]:
    if type(duration_ms) is not int or duration_ms <= 0 or not 0 <= gap_ms <= 3000 or not 0 <= pad_ms <= 500 or max_group_ms <= 0:
        raise ValueError("Invalid native recognition context configuration")
    groups: list[list[int]] = []
    for r in intervals:
        a, b = r["start_ms"], r["end_ms"]
        if not 0 <= a < b <= duration_ms or (groups and a < groups[-1][1]):
            raise ValueError("Native speech intervals must be ordered and nonoverlapping")
        if groups and a - groups[-1][1] <= gap_ms and b - groups[-1][0] <= max_group_ms:
            groups[-1][1] = b
        else:
            groups.append([a, b])
    output = []
    for i, (a, b) in enumerate(groups):
        lo, hi = max(0, a - pad_ms), min(duration_ms, b + pad_ms)
        if i:
            lo = max(lo, (groups[i-1][1] + a) // 2)
        if i + 1 < len(groups):
            hi = min(hi, (b + groups[i+1][0]) // 2)
        output.append(dict(start_ms=lo, end_ms=hi, speech_start_ms=a, speech_end_ms=b))
    return output
