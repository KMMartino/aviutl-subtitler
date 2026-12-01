"""Check source-wide joins after independently validated local planning."""

from subtitler.editorial_boundary_compile import assert_export_fades, project_export


from . import run_full as run


def main():
    combined = run.load(run.ROOT / "visual/combined.json")
    speech = run.load(run.ROOT / "audio/planner-evidence.json")
    structure = run.load(run.ROOT / "structure/validated.json")
    from subtitler.editorial_workspace import planning_units

    structure = dict(structure, units=planning_units(run.ROOT))
    state = run.load(run.ROOT / "run-state.json")
    run.STATE["game_fingerprint"] = state["game_fingerprint"]
    packet = run.make_packet(0, run.DURATION, combined["frames"], combined["observations"], speech, structure)
    packet["exterior_game_audio_retained"] = False
    packet["natural_source_extent"] = True
    known_points = {row["source_ms"] for row in packet["boundaries"]}
    known_refs = {row["id"] for row in packet["evidence"]}
    owners = []
    for index in range(len(structure["units"])):
        local = run.load(run.ROOT / "local" / f"{index:03}" / "packet.json")
        plan = run.load(run.ROOT / "local" / f"{index:03}" / "validated.json")
        owners.append((index, plan, local))
        packet.setdefault("voice_tail_trims", []).extend(local.get("voice_tail_trims", []))
        for row in plan["sections"]:
            for point in [row["start_ms"], row["end_ms"]]:
                if point not in known_points:
                    packet["boundaries"].append(dict(id=f"source-point-{point}", source_ms=point))
                    known_points.add(point)
        for ref in local["evidence"]:
            if ref["id"] not in known_refs:
                packet["evidence"].append(ref)
                known_refs.add(ref["id"])
    boundary_ids = {row["source_ms"]: row["id"] for row in packet["boundaries"]}
    sections = []
    for _, plan, _ in owners:
        for original in plan["sections"]:
            row = dict(original)
            row["start_id"] = boundary_ids[row["start_ms"]]
            row["end_id"] = boundary_ids[row["end_ms"]]
            sections.append(row)
    validated = run.validate_local_plan({"source_id": run.SID, "sections": sections}, packet)
    clips, joins = project_export(owners)
    assert_export_fades(owners, joins)
    run.save(
        run.ROOT / "global-integrity.json",
        {
            "status": "passed",
            "sections": len(validated["sections"]),
            "export_frames": clips[-1].last_output_frame if clips else 0,
            "units": len(structure["units"]),
            "protected_voice_intervals": len(speech["protected_audio"]),
            "dialogue_guards": len(packet["protected_game_dialogue"]),
            "checks": [
                "source coverage",
                "source-owned citations and facts",
                "voice ownership",
                "dialogue across unit boundaries",
                "transition contracts",
                "export frame grid and cross-owner fade witnesses",
            ],
            "limitations": [
                "Sparse visual evidence does not verify every fade or action frame.",
                "Editorial meaning and selection still require human review.",
            ],
        },
    )
    print("Full-source integrity passed")


if __name__ == "__main__":
    main()
