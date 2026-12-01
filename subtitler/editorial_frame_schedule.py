"""Integer millisecond frame samples owned by a possibly fractional scope."""
from math import ceil, floor, isfinite


def frame_sample_range(start_ms: float, end_ms: float, interval_ms: int) -> range:
    if not isfinite(start_ms) or not isfinite(end_ms) or start_ms < 0 or end_ms < start_ms:
        raise ValueError('Invalid frame sampling scope')
    if type(interval_ms) is not int or interval_ms <= 0:
        raise ValueError('Frame sampling interval must be a positive integer')
    # Only the sample clock is quantized. Native edit/voice boundaries stay intact.
    return range(ceil(start_ms), ceil(end_ms), interval_ms)


def source_frame_seek_ms(sample_ms: float, duration_ms: int, rate: int = 60) -> float:
    """Seek to the frame start when sampling inside the last displayed frame."""
    if 0 <= sample_ms < duration_ms:
        return min(sample_ms, max(0, floor(duration_ms - 1000 / rate)))
    return sample_ms
