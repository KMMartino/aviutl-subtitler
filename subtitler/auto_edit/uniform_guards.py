"""Apply verified native uniform-hold handling to every classified transition guard."""

import math
import subprocess
from .preflight import ffmpeg_binary
import numpy as np

from . import run_full as run


def main():
    from subtitler.uniform_transition import uniform_holds, release_uniform_holds

    features = run.load(run.ROOT / "features/combined.json")
    spans = []
    for g in features["protected_visual_transitions"]:
        lo = math.ceil(g["start_ms"] * 60 / 1000) * 1000 / 60
        hi = g["end_ms"]
        if hi - lo < 500:
            continue
        for start in np.arange(lo, hi, 120000):
            end = min(hi, start + 120000)
            path = run.ROOT / "features/uniform-holds" / f"{start:.3f}-{end:.3f}.json"
            if path.exists():
                record = run.load(path)
            else:
                with run.IO:
                    raw = subprocess.run(
                        [
                            ffmpeg_binary(),
                            "-v",
                            "error",
                            "-nostdin",
                            "-ss",
                            str(start / 1000),
                            "-i",
                            str(run.GAME),
                            "-t",
                            str((end - start) / 1000),
                            "-vf",
                            ",".join(filter(None, (run.game_crop_filter(), "scale=160:90,format=gray"))),
                            "-f",
                            "rawvideo",
                            "-",
                        ],
                        capture_output=True,
                        check=True,
                    ).stdout
                images = np.frombuffer(raw, dtype=np.uint8).reshape(-1, 90, 160)
                metrics = [
                    dict(
                        source_ms=float(start + i * 1000 / 60),
                        mean=float(im.mean()),
                        minimum=int(im.min()),
                        maximum=int(im.max()),
                    )
                    for i, im in enumerate(images)
                ]
                record = dict(
                    source_id=run.SID,
                    source_digest=features["game_digest"],
                    scope_ms=[float(start), float(end)],
                    spans=uniform_holds(metrics, fps=60),
                    metrics=metrics,
                    authority="native uniformity; not automatic editorial deletion",
                )
                run.save(path, record)
            if record["source_id"] != run.SID or record["source_digest"] != features["game_digest"]:
                raise ValueError("Uniform-hold cache source mismatch")
            spans.extend(tuple(s) for s in record["spans"])
    features["protected_visual_transitions"] = release_uniform_holds(features["protected_visual_transitions"], spans)
    features["uniform_hold_scopes"] = spans
    run.save(run.ROOT / "features/combined.json", features)
    return dict(scanned_guards=True, uniform_holds=len(spans))
