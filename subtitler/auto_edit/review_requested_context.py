"""Collect bounded read-only evidence without changing editorial ownership."""

import hashlib
import json
from concurrent.futures import ThreadPoolExecutor

from . import inspect_requested_audio


def validate_requests(requests, lookup, duration):
    if len(requests) > 4:
        raise ValueError("Too many bounded review context requests")
    for request in requests:
        if request["join_id"] not in lookup:
            raise ValueError("Review request names an unknown join")
        a, b = request["start_ms"], request["end_ms"]
        if not 0 <= a < b <= duration or b - a > 30000:
            raise ValueError("Review context request exceeds bounded source range")


def collect(run, requests, lookup, folder):
    validate_requests(requests, lookup, run.DURATION)
    for request in requests:
        join = lookup[request["join_id"]]
        a, b = request["start_ms"], request["end_ms"]
        binding = dict(
            source_id=run.SID,
            inspection_version=2,
            request=request,
            departure_ms=join["left"]["end_ms"],
            arrival_ms=join["right"]["start_ms"],
        )
        key = hashlib.sha256(json.dumps(binding, sort_keys=True, ensure_ascii=False).encode()).hexdigest()[:24]
        target = folder / key
        packet = dict(source_id=run.SID, boundaries=[dict(id="start", source_ms=a), dict(id="end", source_ms=b)])
        questions = [dict(kind="speech_meaning", start_id="start", end_id="end")]
        question = (
            "Independently describe only clearly audible words, without guessing an expected line. "
            "If no intelligible words are audible, report none. "
            f"Source excerpt begins at {a} ms. Proposed departure is "
            f"{join['left']['end_ms'] - a} ms relative to this audio; arrival is "
            f"{join['right']['start_ms'] - a} ms relative. Ignore a boundary outside the excerpt."
        )
        audio = {
            role: inspect_requested_audio.inspect(
                run, packet, questions, target / role, audio_role=role, bounded_scope=[a, b], question=question
            )
            for role in ["microphone", "gameplay"]
        }
        with ThreadPoolExecutor(max_workers=2) as pool:
            frames = list(pool.map(lambda t: run.frame(t, prefix="review-context-frames"), range(a, b, 500)))
        evidence = dict(
            binding=binding,
            audio=audio,
            frames=frames,
            authority="Read-only source context. Relative audio estimates are approximate, not lexical cut authority. "
            "This does not establish outside selection or grant edit ownership.",
        )
        run.save(target / "evidence.json", evidence)
        join.setdefault("requested_review_context", []).append(evidence)
        join.setdefault("review_context_frames", []).extend(frames)
