"""Publish focused views of system-selected ranges; never change the selected edit."""

from . import run_full as run
from . import review_media as common
from .verify_review import verify


def publish_focus(indices, label):
    # Include every owner crossed by a consolidation parent; never export half a parent.
    packets = {int(p.parent.name): run.load(p) for p in run.ROOT.glob("local/*/packet.json")}
    from subtitler.editorial_focus_context import focus_owners

    plans_by_owner = {i: run.load(run.ROOT / "local" / f"{i:03}" / "validated.json") for i in packets}
    features = run.load(run.ROOT / "features/combined.json")
    indices = set(focus_owners(indices, packets, plans_by_owner, features.get("visual_cut_choices", [])))
    changed = True
    while changed:
        changed = False
        for packet in packets.values():
            for parent in packet.get("narration_consolidations", []):
                if not any(
                    packets[i]["scope_ms"][0] < parent["end_ms"] and packets[i]["scope_ms"][1] > parent["start_ms"]
                    for i in indices
                ):
                    continue
                additions = {
                    i
                    for i, p in packets.items()
                    if p["scope_ms"][0] < parent["end_ms"] and p["scope_ms"][1] > parent["start_ms"]
                }
                if not additions <= indices:
                    indices.update(additions)
                    changed = True
    indices = sorted(indices)
    speech = run.load(run.ROOT / "audio/planner-evidence.json")
    plans = [run.load(run.ROOT / "local" / f"{i:03}" / "validated.json") for i in indices]
    frames = {f["id"]: f for i in indices for f in run.load(run.ROOT / "local" / f"{i:03}" / "packet.json")["frames"]}
    from subtitler.editorial_local_plan import continuous_keep_sections

    rows = continuous_keep_sections(
        [
            dict(s, narration_owner=str(index))
            for index, plan in zip(indices, plans)
            for s in plan["sections"]
            if s["treatment"] != "remove"
        ]
    )
    from subtitler.narration_consolidation_markers import consolidation_markers, consolidation_reference_rows

    parents = [
        p
        for index in indices
        for p in run.load(run.ROOT / "local" / f"{index:03}" / "packet.json").get("narration_consolidations", [])
    ]
    rows = consolidation_reference_rows(rows, parents)
    sections = []
    cuts = []
    voices = []
    narrations = []
    narration_owners = []
    facts = []
    transitions = []
    cursor = 0
    for i, row in enumerate(rows):
        a, b = row["start_ms"], row["end_ms"]
        duration = (common.time_to_frame(b / 1000, 60) - common.time_to_frame(a / 1000, 60)) / 60
        if i and rows[i - 1]["end_ms"] != a:
            cuts.append(run.ExoMarker(cursor, min(cursor + 2, cursor + duration), f"カット{len(cuts) + 1}"))
            if row["transition"] == "crossfade":
                transitions.append((round(cursor * 60) + 1, row["duration_frames"]))
        if row["treatment"] == "narrate":
            narrations.append(run.ExoMarker(cursor, cursor + duration, "ナレーション：" + row["narration_purpose"]))
            narration_owners.append(row["narration_owner"])
            for fact in row["facts"]:
                when = cursor + (frames[fact["anchor_frame_id"]]["source_ms"] - a) / 1000
                facts.append(run.ExoMarker(when, min(when + 3, cursor + duration), fact["statement"]))
        else:
            for voice in speech["protected_audio"]:
                lo, hi = max(a, voice["start_ms"]), min(b, voice["end_ms"])
                if lo < hi:
                    voices.append(run.ExoMarker(cursor + (lo - a) / 1000, cursor + (hi - a) / 1000, voice["id"]))
        sections.append((a, b, ""))
        cursor += duration
    narrations = run.cohesive_narration_markers(narrations, narration_owners)
    parent_markers, inserts = consolidation_markers(rows, parents)
    if parents:
        narrations = [
            m
            for m in narrations
            if not any(p.start_time <= m.start_time and m.end_time <= p.end_time + 0.02 for p in parent_markers)
        ] + parent_markers
        voices = [
            v
            for v in voices
            if not any(p.start_time <= v.start_time and v.end_time <= p.end_time + 0.02 for p in parent_markers)
        ]
    topics = []
    position = 0
    thoughts = list(
        {
            g["id"]: g
            for i in indices
            for g in run.load(run.ROOT / "local" / f"{i:03}" / "packet.json").get("speech_thoughts", [])
        }.values()
    )
    for row in rows:
        a, b = row["start_ms"], row["end_ms"]
        duration = (common.time_to_frame(b / 1000, 60) - common.time_to_frame(a / 1000, 60)) / 60
        if row["treatment"] == "keep":
            for g in thoughts:
                lo, hi = max(a, g["start_ms"]), min(b, g["end_ms"])
                if lo < hi:
                    topics.append(
                        run.ExoMarker(
                            position + (lo - a) / 1000, position + (hi - a) / 1000, "話題：" + g["meaning_ja"]
                        )
                    )
        position += duration
    from subtitler.narration_consolidation_markers import coincident_fact_markers

    facts = coincident_fact_markers(facts)
    path = common.review(
        run.ROOT,
        run.load(run.ROOT / "source.json"),
        label,
        sections,
        [cuts, voices, narrations, facts, topics, inserts],
        show_labels=False,
    )
    has_overlay = run.has_facecam()
    if transitions:
        text = path.read_text(encoding="cp932")
        ref = common.CROSSFADE.read_text(encoding="cp932")
        for frame_index, count in transitions:
            text = run.add_scene_change(
                text,
                ref,
                incoming_frame=frame_index,
                duration_frames=count,
                media_layers=4 if has_overlay else 2,
            )
        run.write_exo(path, text)
    return dict(
        artifact=str(path),
        units=indices,
        output_seconds=cursor,
        cuts=[dict(number=i + 1, time_sec=m.start_time) for i, m in enumerate(cuts)],
        narrations=[dict(start_sec=m.start_time, end_sec=m.end_time, purpose=m.text) for m in narrations],
        integrity=verify(path, paired=has_overlay),
    )
