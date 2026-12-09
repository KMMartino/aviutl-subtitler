"""Measure native gameplay pixels for black-frame placement and retry detection."""

from pathlib import Path
import subprocess
from .preflight import ffmpeg_binary

import numpy as np

from subtitler.editorial_black_boundary import (
    apply_arrival_black_findings,
    is_dark_frame,
    refine_arrival_black,
    refine_plan,
    retry_black_plateaus,
)
from subtitler.exo import time_to_frame


def _decode_central_metrics(run, first, count, rate):
    with run.IO:
        raw = subprocess.run(
            [
                ffmpeg_binary(),
                "-v",
                "error",
                "-nostdin",
                "-ss",
                f"{first / rate:.9f}",
                "-i",
                str(run.GAME),
                "-an",
                "-frames:v",
                str(count),
                "-vf",
                ",".join(filter(None, (run.game_crop_filter(), "crop=iw*0.6:ih*0.6:iw*0.2:ih*0.2,scale=160:90"))),
                "-pix_fmt",
                "rgb24",
                "-f",
                "rawvideo",
                "-",
            ],
            capture_output=True,
            check=True,
        ).stdout
    frames = np.frombuffer(raw, dtype=np.uint8).reshape(-1, 90, 160, 3)
    return [
        dict(source_frame=first + i, rgb_mean=float(frame.mean()), rgb_p99=float(np.percentile(frame, 99)))
        for i, frame in enumerate(frames)
    ]


def measure(run, end_ms, lo, hi, rate):
    # Central gameplay crop excludes edge HUD/loading counters. Darkness must
    # fill this region, rather than relying on one black corner or letterbox.
    center = int(end_ms / 1000 * rate) - 1
    first = max(int(lo / 1000 * rate), center - 12, 0)
    stop = min(int(hi / 1000 * rate), center + 13)
    return _decode_central_metrics(run, first, stop - first, rate)


def measure_retry(run, start_ms, end_ms, rate):
    """Scan just the coarse reset bracket for its first native black frames."""
    first = max(0, time_to_frame(start_ms / 1000, rate) - 1)
    stop = time_to_frame(end_ms / 1000, rate)
    return retry_black_plateaus(_decode_central_metrics(run, first, stop - first, rate), rate)


def measure_arrival(run, start_ms, end_ms, rate, *, max_ms=6000):
    """Measure consecutive central-crop brightness from the first retained arrival frame."""
    game = getattr(run, "GAME", None)
    if not game or not Path(game).exists():
        return None
    first = max(time_to_frame(start_ms / 1000, rate) - 1, 0)
    end_frame = time_to_frame(end_ms / 1000, rate) - 1
    stop = min(end_frame, first + round(max_ms * rate / 1000))
    if stop <= first:
        return None
    try:
        head = _decode_central_metrics(run, first, 1, rate)
    except (subprocess.CalledProcessError, ValueError, OSError):
        return None
    if len(head) != 1:
        return None
    if not is_dark_frame(head[0]):
        return head
    count = stop - first
    try:
        metrics = _decode_central_metrics(run, first, count, rate)
    except (subprocess.CalledProcessError, ValueError, OSError):
        return None
    if len(metrics) < count:
        return None
    return metrics


def overlay_arrival_black(run, packet, plan, findings):
    """Apply deterministic arrival black-lead detection to actual join findings."""
    if hasattr(run, "SID") and packet.get("source_id") != run.SID:
        raise ValueError("Arrival black check must use the owning gameplay source")
    return apply_arrival_black_findings(
        plan, packet, findings, lambda start, end, rate: measure_arrival(run, start, end, rate)
    )


def apply_arrival_black(run, packet, plan, folder, validate):
    """Deterministically trim guard-free >=1s black/loading arrival leads before review."""
    if hasattr(run, "SID") and packet.get("source_id") != run.SID:
        raise ValueError("Arrival black placement must use the owning gameplay source")
    material, result, reports = refine_arrival_black(
        packet, plan, lambda start, end, rate: measure_arrival(run, start, end, rate), validate
    )
    if reports:
        run.save(
            Path(folder) / "arrival-black-placement.json",
            dict(
                source_id=packet["source_id"],
                source=str(getattr(run, "GAME", "")),
                crop="central 60% width and height",
                findings=reports,
            ),
        )
    return material, result, reports


def apply(run, packet, plan, folder, validate):
    if packet["source_id"] != run.SID:
        raise ValueError("Black-frame placement must use the owning gameplay source")
    material, result, reports = refine_plan(
        packet, plan, lambda end, lo, hi, rate: measure(run, end, lo, hi, rate), validate
    )
    if reports:
        run.save(
            Path(folder) / "native-black-placement.json",
            dict(
                source_id=packet["source_id"],
                source=str(run.GAME),
                crop="central 60% width and height",
                findings=reports,
            ),
        )
    return material, result, reports
