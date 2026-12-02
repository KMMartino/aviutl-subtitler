"""Inspect requested context relative to its boundary, not the whole owner edge."""

import subprocess
from .preflight import ffmpeg_binary
from concurrent.futures import ThreadPoolExecutor
import numpy as np


def scopes(packet, requests, duration):
    points = {r["id"]: r["source_ms"] for r in packet["boundaries"]}
    result = []
    for r in requests:
        lo, hi = points[r["start_id"]], points[r["end_id"]]
        if r["kind"] == "following_context":
            hi += 30000
        elif r["kind"] == "preceding_context":
            lo -= 30000
        result.append((max(0, lo - 1500), min(duration, hi + 1500), r["kind"]))
    return result


def refine(run, packet, requests, folder):
    from subtitler.uniform_transition import uniform_holds, release_uniform_holds
    from subtitler.editorial_feature_handoff import compose_feature_packet
    from subtitler.editorial_requested_boundaries import requested_visual_times, enrich_requested_boundaries

    if packet["source_id"] != run.SID:
        raise ValueError("Requested refinement belongs to another source")
    visual_times = requested_visual_times(packet, requests)
    ranges = scopes(packet, requests, run.DURATION)
    features = run.load(run.ROOT / "features/combined.json")
    gaps = []
    for lo, hi, kind in ranges:
        if kind == "speech_meaning":
            continue
        # Only independently classified transition candidates receive this scan.
        if not any(g["start_ms"] < hi and g["end_ms"] > lo for g in features["protected_visual_transitions"]):
            continue
        path = folder / f"blank-hold-{lo}-{hi}.json"
        if path.exists():
            record = run.load(path)
        else:
            raw = subprocess.run(
                [
                    ffmpeg_binary(),
                    "-v",
                    "error",
                    "-nostdin",
                    "-ss",
                    str(lo / 1000),
                    "-i",
                    str(run.GAME),
                    "-t",
                    str((hi - lo) / 1000),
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
                dict(source_ms=lo + i * 1000 / 60, mean=float(im.mean()), minimum=int(im.min()), maximum=int(im.max()))
                for i, im in enumerate(images)
            ]
            spans = uniform_holds(metrics, fps=60)
            record = dict(
                source_id=run.SID,
                source_digest=features["game_digest"],
                scope_ms=[lo, hi],
                fps=60,
                spans=spans,
                metrics=metrics,
                authority="native visual uniformity only; audio/story value remains independent",
            )
            run.save(path, record)
        if record["source_id"] != run.SID or record["source_digest"] != features["game_digest"]:
            raise ValueError("Native hold evidence belongs to another source")
        gaps.extend(tuple(s) for s in record["spans"])
    features["protected_visual_transitions"] = release_uniform_holds(features["protected_visual_transitions"], gaps)
    run.save(folder / "feature-refinement.json", features)
    # Restore previously filtered candidates from the unchanged native source evidence.
    base = run.raw_packet(
        *packet["scope_ms"],
        run.load(run.ROOT / "visual/combined.json")["frames"],
        run.load(run.ROOT / "visual/combined.json")["observations"],
        run.load(run.ROOT / "audio/planner-evidence.json"),
        packet["shared_story"],
    )
    base = compose_feature_packet(base, features)
    from subtitler.editorial_voice_cut_margin import voice_cut_envelopes

    base["voice_cut_envelopes"] = voice_cut_envelopes(base["protected_audio"], rate=60, duration_ms=run.DURATION)
    for v in base["voice_cut_envelopes"]:
        t = v["end_ms"]
        if packet["scope_ms"][0] < t < packet["scope_ms"][1] and not any(
            g["start_ms"] < t < g["end_ms"]
            for g in base["protected_visual_transitions"] + base["protected_game_dialogue"]
        ):
            if not any(b["source_ms"] == t for b in base["boundaries"]):
                base["boundaries"].append(dict(id="tail-" + v["id"], source_ms=t))
    # Preserve previously source-bound refined IDs: pending requests and the
    # candidate may still name them. Rebuilding from the sparse raw table alone
    # discards valid motion/acoustic endpoints before their evidence is collected.
    from subtitler.editorial_context_recovery import retained_boundaries

    base["boundaries"] = retained_boundaries(base, packet)
    base["boundaries"].sort(key=lambda r: r["source_ms"])
    for key in ["boundaries", "protected_visual_transitions", "protected_game_dialogue", "voice_cut_envelopes"]:
        packet[key] = base[key]
    stamps = sorted({t for lo, hi, kind in ranges for t in range(round(lo), round(hi), 500)} | set(visual_times))
    with ThreadPoolExecutor(max_workers=2) as pool:
        frames = list(pool.map(lambda t: run.frame(t, prefix="requested-context-frames"), stamps))
    ids = {f["id"] for f in packet["frames"]}
    for f in frames:
        if packet["scope_ms"][0] <= f["source_ms"] < packet["scope_ms"][1] and f["id"] not in ids:
            packet["frames"].append(f)
            ids.add(f["id"])
            packet["evidence"].append(
                dict(id=f["id"], kind="native_frame", start_ms=f["source_ms"], end_ms=f["source_ms"] + 1)
            )
    packet["frames"].sort(key=lambda r: r["source_ms"])
    packet["requested_context_ranges"] = ranges
    packet["native_uniform_holds"] = gaps
    return enrich_requested_boundaries(packet, requests, packet["frames"])
