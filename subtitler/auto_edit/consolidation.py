"""Plan continuous narrated stories with nested original-footage presentation cues."""

import math
from subtitler.narration_outline import build_outline_request, resolve_outline
from subtitler.game_dialogue_evidence import assert_game_dialogue_boundary

SEQUENCE_VERSION = 3


build_request = build_outline_request


def resolve_parents(value, sections, lookup, *, speech=None, frame_times=None, locked_cutscenes=None):
    if value.get("sequence_contract_version") == 3:
        return resolve_outline(
            value, sections, lookup, frame_times=frame_times, locked_cutscenes=locked_cutscenes
        )
    """Resolve model IDs with the same coverage and original-insert rules as the runner."""
    parents = []
    narrated = [s for s in sections if s["treatment"] == "narrate"]
    modern = value.get("sequence_contract_version") == 2
    cursor = 0
    covered = set()
    for p in value["passages"]:
        a, b = lookup[p["start_id"]], lookup[p["end_id"]]
        if not cursor <= a < b:
            raise ValueError("Narration consolidation parents overlap or are unordered")
        children = [s for s in sections if s["start_ms"] >= a and s["end_ms"] <= b]
        if (
            not children
            or children[0]["start_ms"] != a
            or children[-1]["end_ms"] != b
            or children[0]["treatment"] != "narrate"
            or children[-1]["treatment"] != "narrate"
        ):
            raise ValueError("Narration parent does not respect narrated child edges")
        if modern and not p.get("end_reason_ja", "").strip():
            raise ValueError("Narration sequence needs a real conclusion or handoff")
        p.update(start_ms=a, end_ms=b)
        cursor = b
        if modern:
            p["sequence_contract_version"] = 2
        for s in children:
            if s["treatment"] == "narrate":
                covered.add((s["start_ms"], s["end_ms"]))
        insert_cursor = a
        for c in p["original_clips"]:
            lo, hi = lookup[c["start_id"]], lookup[c["end_id"]]
            eligible = [s for s in children if s["treatment"] != "remove" and s["start_ms"] < hi and s["end_ms"] > lo]
            covered_ms = sum(min(hi, s["end_ms"]) - max(lo, s["start_ms"]) for s in eligible)
            if (
                not a <= lo < hi <= b
                or not math.isclose(covered_ms, hi - lo, abs_tol=1e-6)
                or (
                    not modern
                    and not any(
                        s["treatment"] == "keep" and s["start_ms"] <= lo and s["end_ms"] >= hi for s in children
                    )
                )
            ):
                raise ValueError("Original recommendation is not a retained child of its parent")
            if modern:
                if lo < insert_cursor:
                    raise ValueError("Narration inserts must be ordered and non-overlapping")
                if c.get("narrator") not in ("continue", "pause") or c.get("source_audio") not in (
                    "none",
                    "microphone",
                    "gameplay",
                    "both",
                ):
                    raise ValueError("Narration insert needs explicit narrator and source-audio cues")
                if speech is None:
                    raise ValueError("Source-audio inserts require native timing evidence")
                if c["source_audio"] in ("microphone", "both") and any(
                    v["start_ms"] < t < v["end_ms"] for v in speech["protected_audio"] for t in (lo, hi)
                ):
                    raise ValueError("Narration insert splits original microphone speech")
                if c["source_audio"] in ("gameplay", "both"):
                    for t in (lo, hi):
                        assert_game_dialogue_boundary(t, speech.get("protected_game_dialogue", []))
                insert_cursor = hi
            c.update(start_ms=lo, end_ms=hi)
        parents.append(p)
    if covered != {(s["start_ms"], s["end_ms"]) for s in narrated}:
        raise ValueError("Consolidation omitted a narrated child")
    return parents


def main(run):
    from . import fact_anchors

    fact_anchors.main(run)
    plans = []
    packets = []
    packet_paths = []
    for path in sorted(run.ROOT.glob("local/*/validated.json")):
        plan = run.load(path)
        packet = run.load(path.with_name("packet.json"))
        packet.pop("narration_consolidations", None)
        plans.append(plan)
        packets.append(packet)
        packet_paths.append(path.with_name("packet.json"))
    sections = [s for p in plans for s in p["sections"]]
    narrated = [s for s in sections if s["treatment"] == "narrate"]
    target = run.ROOT / "consolidation"
    if not narrated:
        for packet_path, packet in zip(packet_paths, packets, strict=True):
            run.save(packet_path, packet)
        run.save(target / "validated.json", dict(passages=[]))
        return dict(disposition="not_applicable", reason="no selected narration")
    speech = run.load(run.ROOT / "audio/planner-evidence.json")
    speech["protected_game_dialogue"] = [g for packet in packets for g in packet.get("protected_game_dialogue", [])]
    frame_times = {f["id"]: f["source_ms"] for packet in packets for f in packet.get("frames", [])}
    job, lookup = build_request(
        run, sections, speech, run.load(run.ROOT / "meaning/validated.json"), frame_times=frame_times
    )
    value = run.inspect(job, target)
    if value.get("sequence_contract_version") != SEQUENCE_VERSION:
        raise ValueError("Saved narration uses the previous sequence contract; restart from action_planning")
    locked_cutscenes = []
    shared_path = run.ROOT / "structure/shared.json"
    if shared_path.exists():
        shared = run.load(shared_path)
        locked_cutscenes = [
            (u["start_ms"], u["end_ms"])
            for u in shared.get("fixed_passages", [])
            if u.get("kind") == "cutscene"
        ]
    parents = resolve_parents(
        value, sections, lookup, speech=speech, frame_times=frame_times, locked_cutscenes=locked_cutscenes
    )
    # Store each global parent once in its first source owner; export reads all owners.
    for p in parents:
        owner = next(
            i for i, packet in enumerate(packets) if packet["scope_ms"][0] <= p["start_ms"] < packet["scope_ms"][1]
        )
        packets[owner].setdefault("narration_consolidations", []).append(p)
    for packet_path, packet in zip(packet_paths, packets, strict=True):
        run.save(packet_path, packet)
    run.save(target / "validated.json", dict(passages=parents))
    return dict(disposition="completed", narrated_children=len(narrated), parents=len(parents), scope="all owners")
