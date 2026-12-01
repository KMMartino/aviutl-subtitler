"""Runtime-scaled source ownership and atomic validation of root units."""
from typing import Any


def source_unit_capacity(duration_ms: int) -> int:
    if duration_ms <= 0:
        raise ValueError('Source duration must be positive')
    # A ceiling on natural units, not a prescribed duration or unit count.
    return max(24, (duration_ms + 89999) // 90000)


def resolve_source_units(candidate: dict[str, Any], boundaries: list[dict[str, Any]],
                         duration_ms: int) -> dict[str, Any]:
    points = {row['id']: row['source_ms'] for row in boundaries}
    units = candidate['units']
    if not units or len({row['id'] for row in units}) != len(units):
        raise ValueError('Source units must have unique identities')
    resolved = []
    cursor: float = 0
    for row in units:
        if row['start_id'] not in points or row['end_id'] not in points:
            raise ValueError('Source unit refers to an unknown boundary')
        a, b = points[row['start_id']], points[row['end_id']]
        if a != cursor or b <= a or b > duration_ms:
            raise ValueError(f'Source units must be contiguous and increasing: expected {cursor}, got {a}..{b}')
        resolved.append(dict(row, start_ms=a, end_ms=b))
        cursor = b
    if cursor != duration_ms:
        raise ValueError(f'Source coverage incomplete: stops at {cursor}, required end {duration_ms}')
    return dict(candidate, units=resolved)
