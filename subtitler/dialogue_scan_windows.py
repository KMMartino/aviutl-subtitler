"""Source-time bounded, non-overlapping scans of coarse subtitle candidates."""
from collections.abc import Iterable


def dialogue_scan_windows(
    positive_ms: Iterable[int], duration_ms: int, *, padding_ms: int = 3500,
    sample_interval_ms: int = 500, max_frames: int = 28,
) -> list[tuple[int, int]]:
    if (duration_ms <= 0 or padding_ms <= 0 or sample_interval_ms <= 0
            or max_frames <= 0):
        raise ValueError('Dialogue scan limits must be positive')
    windows: list[tuple[int, int]] = []
    for stamp in sorted(set(positive_ms)):
        if type(stamp) is not int or not 0 <= stamp < duration_ms:
            raise ValueError('Subtitle candidate is outside its source')
        a, b = max(0, stamp-padding_ms), min(duration_ms, stamp+padding_ms)
        if windows and a <= windows[-1][1]:
            windows[-1] = (windows[-1][0], max(b, windows[-1][1]))
        else:
            windows.append((a, b))
    limit_ms = sample_interval_ms * max_frames
    return [(start, min(start+limit_ms, b))
            for a, b in windows for start in range(a, b, limit_ms)]
