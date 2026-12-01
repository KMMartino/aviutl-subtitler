"""Collect episode context and vocal delivery before the editor selects footage."""

from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
import json
import threading

from subtitler.editorial_prefetch import context_times, vocal_scopes

VERSION = 2
_AUDIO = threading.BoundedSemaphore(4)


def episode_request(run, packet, frames):
    """One source-observation request, also reusable with frozen native delivery evidence."""
    ids = [f["id"] for f in frames]

    def obj(fields):
        return dict(type="object", properties=fields, required=list(fields), additionalProperties=False)

    frame_id = dict(type="string", enum=ids)
    schema = obj(
        dict(
            summary_ja=dict(type="string"),
            beats=dict(
                type="array",
                items=obj(
                    dict(
                        start_frame_id=frame_id,
                        end_frame_id=frame_id,
                        observation_ja=dict(type="string"),
                        phase=dict(type="string", enum=["setup", "action", "result", "routine_transit", "uncertain"]),
                        continuation_from_previous=dict(type="boolean"),
                    )
                ),
            ),
        )
    )
    return dict(
        operation="editor-episode-prefetch",
        model="gpt-6.1-terra",
        reasoning_effort="medium",
        images=[f["path"] for f in frames],
        schema=schema,
        compact_image_labels=True,
        prompt="Describe source events and their connections, never choose an edit or rank cut points. "
        "Use a few focused beats, distinguishing routine travel, approach to a specific target, an attack, "
        "its visible reaction/recovery and subsequent new actions. Explain continuations crossing the owning "
        "scope; ownership boundaries are not story boundaries. Do not infer death or completion from a single "
        "pose. Each beat describes one observed stage: distinguish progress toward a consequence from "
        "the consequence becoming understandable. Anchor each claim to the samples where it is already "
        "visible; do not combine an earlier action and a later reveal into a result attributed to the "
        "earlier samples. A transient onset is distinct from a readable result. Start/end frame IDs "
        "locate the supporting observations, not guaranteed onset or completion times. A result sample "
        "does not establish that footage ending immediately before that sample communicated it. "
        "Use the images to resolve an imprecise event summary. Unknown observations are allowed. "
        "Do not require all recorded actions to survive an edit.\n"
        + json.dumps(
            run.model_values(
                dict(
                    source_id=packet["source_id"],
                    owning_scope_ms=packet["scope_ms"],
                    frames=frames,
                    events=packet.get("event_context", {}),
                    observations=packet.get("connected_episode_observations", []),
                    speech=sorted(
                        {
                            r["id"]: r
                            for r in packet.get("semantic_speech", []) + packet.get("nearby_semantic_context", [])
                        }.values(),
                        key=lambda r: (r["start_ms"], r["end_ms"], r["id"]),
                    ),
                )
            ),
            ensure_ascii=False,
        ),
    )


def apply_episode_context(packet, facts, frames):
    """Project observed source facts without extending ownership or inventing cut points."""
    packet = deepcopy(packet)
    selected = {r[k] for r in facts["beats"] for k in ("start_frame_id", "end_frame_id")}
    context_frames = [f for f in frames if f["id"] in selected]
    a, b = packet["scope_ms"]
    known = {f["id"] for f in packet["frames"]}
    for f in context_frames:
        if a <= f["source_ms"] < b and f["id"] not in known:
            packet["frames"].append(f)
            packet["evidence"].append(
                dict(id=f["id"], kind="native_frame", start_ms=f["source_ms"], end_ms=f["source_ms"] + 1)
            )
            known.add(f["id"])
    packet["prefetched_episode_context"] = dict(
        version=VERSION,
        facts=facts,
        context_frames=context_frames,
        authority="Factual sampled observations, not exact completion times or retention authority. "
        "Result information must be understandable within the actually selected footage.",
    )
    return packet


def prepare(run, packet, folder):
    packet = deepcopy(packet)
    times = context_times(packet, run.DURATION)
    with ThreadPoolExecutor(max_workers=2) as pool:
        extra = list(pool.map(lambda t: run.frame(t, prefix="editor-prefetch-frames"), times))
    frames = {f["id"]: f for f in packet["frames"] + extra}
    frames = sorted(frames.values(), key=lambda f: f["source_ms"])
    facts = run.inspect(episode_request(run, packet, frames), folder / "episode")
    scopes = vocal_scopes(packet)

    def delivery(scope):
        from . import inspect_requested_audio

        request = dict(
            kind="speech_meaning", start_id=packet["boundaries"][0]["id"], end_id=packet["boundaries"][-1]["id"]
        )
        with _AUDIO:
            return inspect_requested_audio.inspect(
                run, packet, [request], run.ROOT / "editor-prefetch-native", delivery_detail=True, bounded_scope=scope
            )

    with ThreadPoolExecutor(max_workers=4) as pool:
        audio = [record for records in pool.map(delivery, scopes) for record in records]
    packet = apply_episode_context(packet, facts, frames)
    packet["performance_expression_native_evidence"] = audio
    packet["editorial_prefetch"] = dict(
        version=VERSION,
        vocal_scopes=[list(s) for s in scopes],
        delivery_role="facts before selection, not a second editor",
    )
    run.save(folder / "packet.json", packet)
    return packet


def planning_view(packet, view):
    view = deepcopy(view)
    for key in ("prefetched_episode_context", "performance_expression_native_evidence", "editorial_prefetch"):
        view[key] = packet[key]
    if "viewer_feedback" in packet:
        view["viewer_feedback"] = deepcopy(packet["viewer_feedback"])
    images = {f["id"]: f for f in view["frames"]}
    images.update({f["id"]: f for f in packet["prefetched_episode_context"]["context_frames"]})
    view["frames"] = sorted(images.values(), key=lambda f: f["source_ms"])
    return view
