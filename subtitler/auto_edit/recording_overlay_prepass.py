"""Discover recording overlays once, then validate their relevance on a source-wide grid."""

from concurrent.futures import ThreadPoolExecutor
import json

from subtitler.recording_overlays import VERSION, accepted_regions, validated_spans


def obj(properties):
    return dict(type="object", properties=properties, required=list(properties), additionalProperties=False)


def collect(run):
    root = run.ROOT / "recording-overlays"
    path = root / "plan.json"
    digest = run.STATE["game_fingerprint"]["digest"]
    if path.exists():
        plan = run.load(path)
        if (
            plan["source_id"] != run.SID
            or plan["source_digest"] != digest
            or plan["version"] != VERSION
            or plan["duration_ms"] != run.DURATION
        ):
            raise ValueError("Recording-overlay prepass source/contract changed")
        return plan
    last = max(0, run.DURATION - 17)  # final complete source frame under the canonical 60fps contract
    stamps = sorted({round(i * last / 15) for i in range(16)})

    def raw(t):
        return run.frame(t, prefix="overlay-prepass-raw", suppress_overlays=False)

    with ThreadPoolExecutor(max_workers=2) as pool:
        discovery = list(pool.map(raw, stamps))
    ids = [f["id"] for f in discovery]
    schema = obj(
        dict(
            regions=dict(
                type="array",
                items=obj(
                    dict(
                        kind=dict(
                            type="string",
                            enum=["performance_counter", "recording_status", "gameplay_ui", "dialogue", "uncertain"],
                        ),
                        confidence=dict(type="number", minimum=0, maximum=1),
                        left=dict(type="number"),
                        top=dict(type="number"),
                        right=dict(type="number"),
                        bottom=dict(type="number"),
                        evidence_frame_ids=dict(type="array", items=dict(type="string", enum=ids)),
                        explanation=dict(type="string"),
                    )
                ),
            )
        )
    )
    prompt = (
        "Find small screen-anchored overlays that recur across these recording samples. Persistence alone "
        "does NOT make content irrelevant. Classify function: external performance/recording counters versus "
        "gameplay HUD, objectives, items, dialogue, or uncertain. Digits/content may change while the overlay "
        "function and location persist. Include distinct positions separately if an overlay moves. Do not "
        "classify facecam, subtitles, health, currency, combat indicators or game menus as recording overlays. "
        "For each candidate give a tight normalized box containing ONLY that overlay and cite actual visible "
        "examples from different moments. No assumed corner, fixed text, or game-specific coordinates. "
        "Do not report large areas/background scenery as removable overlays.\n"
        + json.dumps([dict(id=f["id"], source_ms=f["source_ms"]) for f in discovery])
    )
    folder = root / "discovery"
    candidate = run.inspect(
        dict(
            operation="recording-overlay-discovery",
            model="gpt-6-luna",
            reasoning_effort="high",
            schema=schema,
            images=[f["path"] for f in discovery],
            prompt=prompt,
        ),
        folder,
    )
    regions = accepted_regions(candidate["regions"], discovery)
    samples = sorted(set(range(0, last, 60000)) | {last} | set(stamps))
    with ThreadPoolExecutor(max_workers=2) as pool:
        frames = list(pool.map(raw, samples)) if regions else []
    run.save(root / "samples.json", dict(discovery=discovery, validation=frames, regions=regions))

    def validate(offset):
        batch = frames[offset : offset + 8]
        keys = {
            f["id"]: obj(
                {
                    r["id"]: obj(
                        dict(
                            state=dict(
                                type="string",
                                enum=[
                                    "recording_overlay_only",
                                    "absent_or_moved",
                                    "useful_content_overlap",
                                    "uncertain",
                                ],
                            ),
                            confidence=dict(type="number", minimum=0, maximum=1),
                        )
                    )
                    for r in regions
                }
            )
            for f in batch
        }
        folder = root / f"validation-{offset:04}"
        result = run.inspect(
            dict(
                operation="recording-overlay-validation",
                model="gpt-6-luna",
                reasoning_effort="high",
                schema=obj(dict(frames=obj(keys))),
                images=[f["path"] for f in batch],
                prompt="Independently verify each candidate box in EVERY image. recording_overlay_only means "
                "the complete visible overlay is inside the box, its function is external recording/performance "
                "telemetry, and obscuring that box would not remove useful game HUD, dialogue, menu text or "
                "other relevant content. Stable location is not proof of irrelevance. If it moved outside the "
                "box, disappeared, includes useful content, or cannot be confidently identified, use the "
                "corresponding other state. Preserve image and region ownership.\n"
                + json.dumps(
                    dict(regions=regions, frames=[dict(id=f["id"], source_ms=f["source_ms"]) for f in batch]),
                    ensure_ascii=False,
                ),
            ),
            folder,
        )
        return [
            dict(frame_id=f["id"], region_id=r["id"], **result["frames"][f["id"]][r["id"]])
            for f in batch
            for r in regions
        ]

    with ThreadPoolExecutor(max_workers=run.BUDGET.luna_limit) as pool:
        observations = [o for batch in pool.map(validate, range(0, len(frames), 8)) for o in batch]
    spans = validated_spans(regions, frames, observations, run.DURATION)
    plan = dict(
        version=VERSION,
        source_id=run.SID,
        source_digest=digest,
        duration_ms=run.DURATION,
        regions=regions,
        spans=spans,
        observations=observations,
        validation_interval_ms=60000,
        disposition="validated" if spans else "no_confirmed_removable_overlay",
    )
    run.save(path, plan)
    return plan
