"""Dense source evidence and factual graph compression for the experimental runner.

The caller supplies the already bound canonical runtime. Every hosted request is
made through its collectors/inspect transport and therefore its shared BUDGET.
No production module or dated experiment is imported by this adapter.
"""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
import hashlib
import json
import math
from pathlib import Path
import subprocess
from .preflight import ffmpeg_binary
from typing import Any

from subtitler.visual_sampling_graph import compile_graph, graph_context, graph_schema, select_frames, validate_graph
from subtitler.visual_sampling_local import select_frames as rough_filter


CONTRACT = "dense-visual-graph-v1"
CHUNK_MS = 210000
MAX_IMAGES = 20


def _digest(value: Any) -> str:
    return hashlib.sha256(json.dumps(value, ensure_ascii=False, sort_keys=True).encode("utf-8")).hexdigest()


def _binding(run: Any) -> dict[str, Any]:
    overlay_plan = run.ROOT / "recording-overlays/plan.json"
    binding = {
        "contract": CONTRACT,
        "source_id": run.SID,
        "source_digest": run.STATE["game_fingerprint"]["digest"],
        "scope_ms": [0, run.DURATION],
        "recording_overlay_plan": hashlib.sha256(overlay_plan.read_bytes()).hexdigest()
        if overlay_plan.exists()
        else None,
    }
    if crop := run.game_crop_filter():
        binding["gameplay_crop"] = crop
    return binding


def dense_candidates(run: Any) -> list[dict[str, Any]]:
    """Cache exact 1s native-grid candidates and one final source-frame sample.

    The canonical source contract is CFR 60fps beginning at source zero. Selecting
    every sixtieth native frame avoids the half-second phase of default FFmpeg
    fps rounding. Indexed output number n therefore maps to source n*1000ms.
    Hashes are computed once and reused while each cached file's stat matches.
    """
    if type(run.DURATION) is not int or run.DURATION <= 0:
        raise ValueError("Dense sampling requires a positive integer source duration")
    source = run.load(run.ROOT / "source.json")
    if source["frame_rate"] != 60:
        raise ValueError("Dense sampling requires the canonical 60fps native-grid source")
    binding = _binding(run)
    folder = run.ROOT / "dense-visual" / "candidates" / _digest(binding)[:20]
    folder.mkdir(parents=True, exist_ok=True)
    manifest_path = folder / "manifest.json"
    if manifest_path.exists():
        stored = run.load(manifest_path)
        if stored.get("binding") != binding:
            raise ValueError("Dense candidate cache source binding differs")
        if all(
            Path(row["path"]).is_file()
            and Path(row["path"]).stat().st_size == stat["size_bytes"]
            and Path(row["path"]).stat().st_mtime_ns == stat["mtime_ns"]
            for row, stat in zip(stored["frames"], stored["file_stats"], strict=True)
        ):
            return stored["frames"]
        raise ValueError("Dense candidate cache was modified; preserve it and use a fresh workspace")
    stamps = list(range(0, run.DURATION, 1000))
    command = [
        ffmpeg_binary(),
        "-v",
        "error",
        "-nostdin",
        "-i",
        str(run.GAME),
        "-map",
        "0:v:0",
        "-an",
        "-vf",
        ",".join(filter(None, (run.game_crop_filter(), "select=not(mod(n\\,60)),scale=960:-2"))),
        "-fps_mode",
        "passthrough",
        "-frames:v",
        str(len(stamps)),
        "-start_number",
        "0",
        "-strict",
        "unofficial",
        "-y",
        str(folder / "%09d.jpg"),
    ]
    run.save(
        folder / "extraction.json",
        {
            "binding": binding,
            "command": command,
            "timestamp_mapping": "native frame index n*60 at 60fps -> source n*1000ms",
        },
    )
    with run.IO:
        subprocess.run(command, check=True)
    frames = []
    for index, time in enumerate(stamps):
        path = folder / f"{index:09}.jpg"
        if hasattr(run, "analysis_image"):
            path = run.analysis_image(path, time)
        frames.append(
            {
                "id": f"game-frame-{time}",
                "source_ms": time,
                "path": str(path.resolve()),
                "sha256": hashlib.sha256(path.read_bytes()).hexdigest(),
            }
        )
    last = max(0, run.DURATION - math.ceil(1000 / 60))
    if last > frames[-1]["source_ms"]:
        frames.append(run.frame(last, "game", prefix="dense-visual/endpoints"))
    file_stats = [
        {"size_bytes": Path(row["path"]).stat().st_size, "mtime_ns": Path(row["path"]).stat().st_mtime_ns}
        for row in frames
    ]
    run.save(manifest_path, {"binding": binding, "frames": frames, "file_stats": file_stats})
    return frames


def _scope(frames: list[dict[str, Any]], duration: int) -> list[int]:
    return [frames[0]["source_ms"], min(duration, frames[-1]["source_ms"] + math.ceil(1000 / 60))]


def _collect_batches(
    run: Any, frames: list[dict[str, Any]], *, prefix: str, context: dict[str, Any] | None = None
) -> list[tuple[dict[str, Any], dict[str, Any]]]:
    batches = [frames[index : index + MAX_IMAGES] for index in range(0, len(frames), MAX_IMAGES)]
    workers = min(16, run.BUDGET.luna_limit)

    def collect_batch(item: tuple[int, list[dict[str, Any]]]) -> tuple[dict[str, Any], dict[str, Any]]:
        index, batch = item
        packet, result = run.collect_frames(batch, _scope(batch, run.DURATION), index, prefix=prefix, context=context)
        if [frame["id"] for frame in packet["frames"]] != [frame["id"] for frame in batch]:
            raise ValueError("Dense collector returned different source-frame ownership")
        if [row["frame_id"] for row in result["observations"]] != [frame["id"] for frame in batch]:
            raise ValueError("Dense observations do not match requested image order")
        return packet, result

    with ThreadPoolExecutor(max_workers=workers) as pool:
        return list(pool.map(collect_batch, enumerate(batches)))


def _requests(collected: list[tuple[dict[str, Any], dict[str, Any]]]) -> list[dict[str, Any]]:
    requests = []
    seen = set()
    for packet, result in collected:
        for request in result["evidence_requests"]:
            a, b = request["start_ms"], request["end_ms"]
            if (
                request["track"] not in ("game", "facecam")
                or type(a) is not int
                or type(b) is not int
                or not packet["scope_ms"][0] <= a < b <= packet["scope_ms"][1]
                or b - a > 30000
            ):
                raise ValueError("Dense collector request exceeds its source scope or 30s bound")
            identity = _digest(request)
            if identity not in seen:
                seen.add(identity)
                requests.append(request)
    return requests


def _targeted(run: Any, requests: list[dict[str, Any]]) -> list[tuple[dict[str, Any], dict[str, Any]]]:
    collected = []
    # Keep refinement's source ownership and original question; do not create
    # an unbounded chain of follow-up requests from refinement observations.
    for index, request in enumerate(requests):
        a, b = request["start_ms"], request["end_ms"]
        stamps = sorted(set(list(range(a, b, 1000)) + [max(a, b - math.ceil(1000 / 60))]))
        with ThreadPoolExecutor(max_workers=2) as pool:
            frames = list(
                pool.map(lambda time: run.frame(time, request["track"], prefix="dense-targeted/frames"), stamps)
            )
        collected.extend(_collect_batches(run, frames, prefix=f"dense-targeted/{index:03}", context=request))
    return collected


def _graph_chunk(
    run: Any, item: tuple[int, int, int], frames: list[dict[str, Any]], observations: list[dict[str, Any]]
) -> tuple[dict[str, Any], dict[str, Any]]:
    index, start, end = item
    owned = [frame for frame in frames if start <= frame["source_ms"] < end]
    if not owned:
        raise ValueError("Every dense graph chunk requires observed source frames")
    identities = {frame["id"] for frame in owned}
    evidence = {
        "source_id": run.SID,
        "source_digest": _binding(run)["source_digest"],
        "scope_ms": [start, end],
        "frames": [{"id": frame["id"], "source_ms": frame["source_ms"]} for frame in owned],
        "observations": [row for row in observations if row["frame_id"] in identities],
    }
    job = {
        "operation": f"dense-state-graph-{index:03}",
        "model": "gpt-6.1-sol",
        "reasoning_effort": "low",
        "images": [],
        "schema": graph_schema(owned),
        "prompt": "Build a neutral chronological visual-state graph from these dense source observations. "
        "Partition every supplied frame exactly once, in order, with consecutive inclusive first/last frame IDs. "
        "First episode must begin at the first supplied frame and last must end at the last supplied frame. "
        "Group connected visual states; use transition for visible scene changes/fades, not ordinary combat. "
        "Significant frame IDs identify consequential state changes, visible results and distinct character dialogue "
        "turns within that episode. Ordinary attacks, animation poses, camera motion, blinking HUD, cursor moves "
        "and menu browsing are continuing states rather than significant changes. Menu transactions or results "
        "may be significant. Prefer sparse interiors and before/after evidence around actual transitions. "
        "Aim near one downstream image per3.5seconds overall; this is a soft image budget, never a reason "
        "to erase consequential or uncertain state evidence. Use uncertain state only when the activity itself "
        "is unidentified; an unknown detail or actor during clear combat does not make the whole episode uncertain. "
        "Keep uncertainty explicit. Do not infer unseen actions, entities, outcomes or precise boundaries between stills. "
        "Use Japanese factual summaries without frame IDs in prose. This is visual evidence, not editing policy: "
        "give no keep/remove/narration instructions or importance promises.\n"
        + json.dumps(run.editorial_payload(evidence), ensure_ascii=False),
    }
    folder = run.ROOT / "dense-visual" / "graphs" / f"{index:03}-{_digest(dict(contract=CONTRACT, job=job))[:16]}"
    feedback = ""
    for attempt in range(3):
        current = folder if attempt == 0 else folder / f"contract-{attempt}"
        result = (
            run.load(current / "result.json")
            if (current / "result.json").exists()
            else run.inspect(dict(job, prompt=job["prompt"] + feedback), current)
        )
        try:
            validate_graph(owned, result)
            break
        except ValueError as error:
            run.save(current / "validation-error.json", {"reason": str(error)})
            if attempt == 2:
                raise
            edges = [(e.get("first_frame_id"), e.get("last_frame_id")) for e in result.get("episodes", [])[:6]]
            feedback = (
                f"\nRetry attempt {attempt + 1}: previous structural validation failed: {error} "
                f"(returned leading episode edges: {edges}). Return a fresh complete partition with only supplied references."
            )
    run.save(folder / "validated.json", result)
    return result, {
        "scope_ms": [start, end],
        "input_digest": _digest(evidence),
        "folder": str(folder),
        "model": job["model"],
        "reasoning_effort": job["reasoning_effort"],
        "attempts": attempt + 1,
    }


def collect(run: Any) -> dict[str, Any]:
    """Analyze the entire bound source, preserve dense evidence, return projection."""
    binding = _binding(run)
    candidates = dense_candidates(run)
    local_selection = rough_filter(candidates)
    selected = set(local_selection["selected_ids"])
    dense = [frame for frame in candidates if frame["id"] in selected]
    run.save(run.ROOT / "dense-visual" / "local-selection.json", {"binding": binding, **local_selection})
    collected = _collect_batches(
        run,
        dense,
        prefix="dense-visual/collection",
        context={"sampling": "1s native grid, deterministic near-duplicate filter"},
    )
    observations = [row for _, result in collected for row in result["observations"]]
    requests = _requests(collected)
    targeted = _targeted(run, requests)
    run.save(
        run.ROOT / "dense-visual" / "combined.json",
        {
            "binding": binding,
            "frames": dense,
            "observations": observations,
            "targeted_requests": requests,
            "targeted_results": [{"packet": packet, "result": result} for packet, result in targeted],
            "candidate_manifest": "candidates/" + _digest(binding)[:20] + "/manifest.json",
        },
    )
    chunks = [
        (index, start, min(start + CHUNK_MS, run.DURATION))
        for index, start in enumerate(range(0, run.DURATION, CHUNK_MS))
    ]
    with ThreadPoolExecutor(max_workers=min(4, run.BUDGET.limit)) as pool:
        graphs = list(pool.map(lambda item: _graph_chunk(run, item, dense, observations), chunks))
    raw_graph = {"episodes": [episode for graph, _ in graphs for episode in graph["episodes"]]}
    validate_graph(dense, raw_graph)
    selection = select_frames(dense, raw_graph, observations=observations)
    graph = compile_graph(
        dense, raw_graph, source_id=run.SID, source_digest=binding["source_digest"], scope_ms=(0, run.DURATION)
    )
    graph.update(
        contract=CONTRACT,
        provenance={
            "raw_graphs": [provenance for _, provenance in graphs],
            "dense_evidence": "dense-visual/combined.json",
        },
        sampling={
            "candidate_interval_ms": 1000,
            "local_filter": local_selection["diagnostics"]["config"],
            "graph_chunk_ms": CHUNK_MS,
        },
        selection=selection["diagnostics"],
    )
    run.save(run.ROOT / "visual" / "state-graph.json", graph)
    run.save(run.ROOT / "dense-visual" / "graph-selection.json", {"binding": binding, **selection})
    chosen = set(selection["selected_ids"])
    frame_map = {frame["id"]: frame for frame in dense if frame["id"] in chosen}
    observation_map = {row["frame_id"]: row for row in observations if row["frame_id"] in chosen}
    for packet, result in targeted:
        frame_map.update({frame["id"]: frame for frame in packet["frames"]})
        observation_map.update({row["frame_id"]: row for row in result["observations"]})
    frames = sorted(frame_map.values(), key=lambda frame: (frame["source_ms"], frame["id"]))
    combined = {
        "frames": frames,
        "observations": [observation_map[frame["id"]] for frame in frames],
        "targeted_requests": requests,
    }
    run.record(
        "dense-visual",
        "complete",
        scope_ms=[0, run.DURATION],
        candidate_frames=len(candidates),
        observed_frames=len(dense),
        projected_frames=len(frames),
        graph_chunks=len(graphs),
        targeted_requests=len(requests),
    )
    return combined


__all__ = ["collect", "dense_candidates", "graph_context"]
