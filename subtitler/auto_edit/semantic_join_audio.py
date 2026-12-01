"""Recognize the actual surviving sides of suspect joins, not a broad text envelope."""

from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import math
from . import requested_speech


def clips_for_join(run, join):
    clips = []
    left, right = join["left"], join["right"]
    if left["treatment"] == "keep":
        clips.append(("retained_before", max(left["start_ms"], left["end_ms"] - 20000), left["end_ms"]))
        clips.append(
            ("source_continuation_not_assumed_retained", left["end_ms"], min(run.DURATION, left["end_ms"] + 15000))
        )
    if right["treatment"] == "keep":
        clips.append(("retained_after", right["start_ms"], min(right["end_ms"], right["start_ms"] + 20000)))
    for role, a, b in clips:
        # Match the export frame grid and use zero recognition padding.
        a, b = (round(math.floor(ms * 60 / 1000) * 1000 / 60) for ms in (a, b))
        if b > a:
            yield role, a, b


def inspect_wave(run, joins_and_folders):
    joins_and_folders = list(joins_and_folders)
    jobs = [
        (ordinal, Path(folder), clip)
        for ordinal, (join, folder) in enumerate(joins_and_folders)
        for clip in clips_for_join(run, join)
    ]
    rows = [[] for _ in joins_and_folders]
    if not jobs:
        return rows
    speech = run.load(run.ROOT / "audio/planner-evidence.json")

    def recognize(job):
        ordinal, folder, (role, a, b) = job
        packet = dict(
            source_id=run.SID,
            protected_audio=speech["protected_audio"],
            boundaries=[dict(id="audio-start", source_ms=a), dict(id="audio-end", source_ms=b)],
        )
        request = dict(kind="speech_meaning", start_id="audio-start", end_id="audio-end")
        evidence = requested_speech.collect(run, packet, [request], folder / role, padding_ms=0)
        return ordinal, dict(
            role=role,
            scope_ms=[a, b],
            evidence=evidence,
            authority="Actual excerpt ownership; reported words and internal CTC times remain fallible. No lexical replacement authority.",
        )

    with ThreadPoolExecutor(max_workers=4) as pool:
        for ordinal, row in pool.map(recognize, jobs):
            rows[ordinal].append(row)
    return rows


def inspect(run, join, folder):
    return inspect_wave(run, [(join, folder)])[0]
