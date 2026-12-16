"""Normal full-run stages; no reviewed source IDs or owner indices are special."""

from concurrent.futures import ThreadPoolExecutor
import json
from subtitler.editorial_concurrency import SOL_WORKERS, CONTEXT_WORKERS

from . import (
    audit_full,
    collect_features,
    collect_terminology,
    consolidation,
    dense_visual_graph,
    focus_reviews,
    loading_screens,
    recording_overlay_prepass,
    resolve_context,
    review_expressions,
    semantic_handoffs as handoff_stage,
    uniform_guards,
)

run = None
iteration = None


def bind(collection, planning):
    global run, iteration
    run, iteration = collection, planning


def data():
    return (
        run.load(run.ROOT / "visual/combined.json"),
        run.load(run.ROOT / "audio/planner-evidence.json"),
        run.load(run.ROOT / "structure/validated.json"),
    )


def source_evidence():
    from .collect_terminology import DICTIONARY_SELECTION_VERSION, NATIVE_CROP_VERSION, TEXT_SELECTION_VERSION
    from subtitler.regional_terminology import WholeFileTerms

    if (run.ROOT / "visual/combined.json").exists() and (run.ROOT / "audio/planner-evidence.json").exists():
        prepass = run.load(run.ROOT / "features/prepass.json")
        if prepass.get("vocabulary_version") != 2:
            raise ValueError("Initial transcription requires the current whole-file vocabulary contract")
        if prepass.get("dictionary_selection_version") != DICTIONARY_SELECTION_VERSION:
            raise ValueError("Initial transcription requires the vetted recognition glossary")
        if prepass.get("web_terminology_sha256") != getattr(run, "CONFIG", {}).get("web_terminology_sha256"):
            raise ValueError("Initial transcription uses a different public glossary snapshot")
        if prepass.get("native_crop_version") != NATIVE_CROP_VERSION:
            raise ValueError("Initial transcription requires complete native speaker-label crops")
        if prepass.get("text_selection_version") != TEXT_SELECTION_VERSION:
            raise ValueError("Initial transcription requires terminology from mixed dialogue/UI screens")
        run.ensure_voice_packet(run.load(run.ROOT / "audio/result.json"))
        return dict(disposition="reused_source_bound_evidence")
    recording_overlay_prepass.collect(run)
    terminology = WholeFileTerms(run.DURATION)
    collector = collect_features
    # Native audio/VAD prepare concurrently, but hosted recognition waits for the dictionary.
    with ThreadPoolExecutor(max_workers=1) as audio_pool:
        audio = audio_pool.submit(lambda: run.audio(terminology.for_scope))
        try:
            visual_path = run.ROOT / "visual/combined.json"
            if visual_path.exists():
                combined = run.load(visual_path)
            elif run.CONFIG.get("visual_evidence_mode", "standard") == "dense_graph":
                combined = dense_visual_graph.collect(run)
            else:
                windows = [(a, min(a + 210000, run.DURATION), i) for i, a in enumerate(range(0, run.DURATION, 210000))]
                with ThreadPoolExecutor(max_workers=run.BUDGET.luna_limit) as pool:
                    collected = list(pool.map(lambda w: run.collect_window(*w), windows))
                frames = {}
                observations = {}
                requests = []
                for packet, value in collected:
                    frames.update({f["id"]: f for f in packet["frames"]})
                    observations.update({o["frame_id"]: o for o in value["observations"]})
                    for q in value["evidence_requests"]:
                        if (
                            not packet["scope_ms"][0] <= q["start_ms"] < q["end_ms"] <= packet["scope_ms"][1]
                            or q["end_ms"] - q["start_ms"] > 30000
                        ):
                            raise ValueError("Collector request exceeds its source ownership/bounded scope")
                        requests.append(q)
                with ThreadPoolExecutor(max_workers=run.BUDGET.luna_limit) as pool:
                    jobs = [
                        pool.submit(
                            run.collect_window,
                            q["start_ms"],
                            q["end_ms"],
                            i,
                            q["track"],
                            1000,
                            "targeted",
                            dict(question_ja=q["question_ja"], track=q["track"]),
                        )
                        for i, q in enumerate(requests)
                    ]
                    for job in jobs:
                        packet, value = job.result()
                        frames.update({f["id"]: f for f in packet["frames"]})
                        observations.update({o["frame_id"]: o for o in value["observations"]})
                ordered = sorted(frames.values(), key=lambda f: (f["source_ms"], f["id"]))
                combined = dict(
                    frames=ordered, observations=[observations[f["id"]] for f in ordered], targeted_requests=requests
                )
            if "loading_detection" not in combined:
                run.save(visual_path, combined)
                windows = collector.dialogue_windows(combined, run.DURATION)
                combined = loading_screens.collect(run, combined, windows=windows)
                run.save(visual_path, combined)
            terms = collect_terminology.collect(collector, combined)
            dictionary = terms["components"]["terminology"]
            terminology.publish(0, dictionary["entries"] + dictionary.get("public_recognition_terms", []))
        except BaseException as error:
            terminology.fail(error)
            raise
        result = audio.result()
    speech = run.ensure_voice_packet(result)
    run.save(run.ROOT / "audio/planner-evidence.json", speech)
    return dict(disposition="whole_file_dictionary_before_initial_transcription", frames=len(combined["frames"]))


def integrated_collection():
    from .run_full import DECISION_MODEL
    from subtitler.editorial_canonical_profile import DIALOGUE_SCAN_VERSION, DIALOGUE_RELEVANCE_VERSION

    if (run.ROOT / "features/combined.json").exists():
        features = run.load(run.ROOT / "features/combined.json")
        if (
            features["source_id"] != run.SID
            or features["game_digest"] != run.STATE["game_fingerprint"]["digest"]
            or features["mic_digest"] != run.STATE["mic_fingerprint"]["digest"]
        ):
            raise ValueError("Integrated feature cache source mismatch")
        disposition = "reused_source_bound_features"
        if (
            features.get("dialogue_scan_version") != DIALOGUE_SCAN_VERSION
            or features.get("dialogue_relevance_model") != DECISION_MODEL
        ):
            # Preserve unrelated collected branches, but never reuse the previous
            # overlapping dialogue scan after promotion of the merged collector.
            protected, optional = collect_features.dialogue(run.load(run.ROOT / "visual/combined.json"))
            features.update(
                protected_game_dialogue=protected,
                optional_game_dialogue=optional,
                dialogue_scan_version=DIALOGUE_SCAN_VERSION,
                dialogue_relevance_version=DIALOGUE_RELEVANCE_VERSION,
                dialogue_relevance_model=DECISION_MODEL,
            )
            run.save(run.ROOT / "features/combined.json", features)
            disposition = "reused_other_features_refreshed_dialogue"
        elif features.get("dialogue_relevance_version") != DIALOGUE_RELEVANCE_VERSION:
            protected, optional = collect_features.relevance_from_cached(
                features, run.load(run.ROOT / "visual/combined.json")
            )
            features.update(
                protected_game_dialogue=protected,
                optional_game_dialogue=optional,
                dialogue_relevance_version=DIALOGUE_RELEVANCE_VERSION,
                dialogue_relevance_model=DECISION_MODEL,
            )
            run.save(run.ROOT / "features/combined.json", features)
            disposition = "reused_other_features_refreshed_dialogue_relevance"
    else:
        collect_features.main()
        if (run.ROOT / "audio-reuse.json").exists():
            run.save(
                run.ROOT / "prepass-recognition/audio-reuse.json",
                dict(
                    disposition="preserved_source_bound_audio", terminology_applies_to_visual_and_editorial_context=True
                ),
            )
        else:
            run.save(
                run.ROOT / "prepass-recognition/state.json",
                dict(
                    status="superseded",
                    disposition="verified_local_terms_used_in_initial_transcription",
                    corrective_transcription_requests=0,
                ),
            )
        disposition = "collected"
    # The verified uniform-hold algorithm is part of collection for all transition guards.
    uniform_guards.main()
    # Re-project voice recovery with collected incidental vocal classifications (e.g., sniffs).
    if (run.ROOT / "audio/result.json").exists() and (run.ROOT / "features/combined.json").exists():
        run.ensure_voice_packet(
            run.load(run.ROOT / "audio/result.json"),
            vocal_observations=run.load(run.ROOT / "features/combined.json").get("vocal_observations", ()),
        )
    return dict(
        disposition=disposition,
        enabled=["terminology_prepass", "vocal_classes", "transition_and_uniform_holds", "dialogue_relevance"],
    )


def source_thoughts():
    from subtitler.editorial_thought_context import THOUGHT_POLICY, thought_input, thought_schema, validate_thoughts
    from subtitler.planner_speech_evidence import reconcile_speech_timing
    from subtitler.planner_temporal_evidence import aligned_semantic_passages

    speech = run.load(run.ROOT / "audio/planner-evidence.json")
    rows = speech["semantic_speech"]
    target = run.ROOT / "meaning"
    speech = reconcile_speech_timing(
        speech, aligned_passages=aligned_semantic_passages(run.load(run.ROOT / "audio/result.json")["segments"])
    )
    run.save(run.ROOT / "audio/planner-evidence.json", speech)
    rows = speech["semantic_speech"]
    if (target / "validated.json").exists():
        groups = validate_thoughts(run.load(target / "validated.json"), rows)
    else:
        job = dict(
            operation="source-wide-connected-thoughts",
            model="gpt-6.1-terra",
            reasoning_effort="low",
            timeout_sec=600,
            images=[],
            schema=thought_schema(rows),
            prompt=THOUGHT_POLICY
            + "\nThese passages span the complete source before planning-unit partitioning. Do not divide a thought merely at a prospective unit boundary.\n"
            + json.dumps(run.editorial_payload(thought_input(run.SID, rows)), ensure_ascii=False),
        )
        value = run.inspect(job, target)
        try:
            groups = validate_thoughts(value, rows)
        except ValueError as error:
            value = run.inspect(
                dict(
                    job,
                    prompt=job["prompt"]
                    + "\nCorrect this ownership failure without inventing speech:\n"
                    + json.dumps(dict(candidate=value, failure=str(error)), ensure_ascii=False),
                ),
                target / "contract",
            )
            groups = validate_thoughts(value, rows)
        run.save(target / "validated.json", value)
    return dict(
        passages=len(rows),
        thoughts=len(groups),
        callbacks=len(run.load(target / "validated.json").get("callbacks", [])),
        scope="whole source, before unit ownership",
    )


def shared_structure():
    from subtitler.editorial_workspace import compatible_timeline

    path = run.ROOT / "structure/validated.json"
    if not path.exists() or not compatible_timeline(run.ROOT, run.load(path), run.SID):
        visual = run.load(run.ROOT / "visual/combined.json")
        speech = run.load(run.ROOT / "audio/planner-evidence.json")
        run.structure(visual["frames"], visual["observations"], speech)
    shared = run.load(run.ROOT / "structure/validated.json")
    if "event_map" not in shared:
        # Migration of an existing partition preserves source ownership for a controlled comparison.
        from subtitler.editorial_event_relationships import EVENT_POLICY, event_map_schema, resolve_event_map
        from subtitler.editorial_source_structure import source_unit_capacity

        visual = run.load(run.ROOT / "visual/combined.json")
        folder = run.ROOT / "structure/relationships"
        times = {f["id"]: f["source_ms"] for f in visual["frames"]}
        evidence = dict(
            source_id=run.SID,
            ownership=shared,
            observations=[dict(o, source_ms=times[o["frame_id"]]) for o in visual["observations"]],
            speech=run.load(run.ROOT / "audio/planner-evidence.json")["semantic_speech"],
        )
        job = dict(
            operation="source-event-relationships",
            model="gpt-6.1-sol",
            reasoning_effort="low",
            images=[],
            schema=event_map_schema([f["id"] for f in visual["frames"]], source_unit_capacity(run.DURATION) * 4),
            prompt=EVENT_POLICY
            + "\nAnnotate this preserved source partition without changing its ownership. Only meaningful event relationships, no editorial decisions.\n"
            + json.dumps(run.editorial_payload(evidence), ensure_ascii=False),
        )
        value = run.inspect(job, folder)
        shared["event_map"] = resolve_event_map(value, visual["frames"])
        run.save(run.ROOT / "structure/validated.json", shared)
    return dict(
        units=len(shared["units"]), events=len(shared["event_map"]["events"]), links=len(shared["event_map"]["links"])
    )


def macro_culling():
    from .macro_culling import main

    result = main(run)
    return dict(owners=len(result["decisions"]), input_binding=result["input_binding"])


def local_planning():
    visual, speech, shared = data()
    from .coordinated_planning import main

    path = run.ROOT / "macro-culling/validated.json"
    macro = run.load(path) if path.exists() else None
    if macro:
        from subtitler.editorial_planning_roster import ROSTER, coalesce
        from subtitler.editorial_context_recovery import request_identity
        from subtitler.editorial_project import EDITORIAL_STAGE_VERSIONS

        binding = request_identity(
            dict(version=EDITORIAL_STAGE_VERSIONS["action_planning"], units=shared["units"], macro=macro)
        )
        roster_path = run.ROOT / ROSTER
        if roster_path.exists():
            roster = run.load(roster_path)
            if roster["input_binding"] != binding:
                raise ValueError("Planning roster inputs changed; restart from action_planning")
        else:
            units, decisions = coalesce(
                shared["units"],
                macro["decisions"],
                run.load(run.ROOT / "features/combined.json")["protected_visual_transitions"],
            )
            roster = dict(input_binding=binding, units=units, decisions=decisions)
            from subtitler.artifact_io import write_json_artifact

            write_json_artifact(roster_path, roster)
        shared = dict(shared, units=roster["units"])
        macro = dict(macro, decisions=roster["decisions"])
    return main(run, iteration, visual, speech, shared, macro=macro)


def requested_context():
    resolver = resolve_context
    resolver.ROOT = None
    targets = [
        int(p.parent.name)
        for p in run.ROOT.glob("local/*/validated.json")
        if run.load(p)["continuation_status"] != "sufficient_context"
    ]
    from subtitler.editorial_conversation import EditorialConversationBlocked

    def resolve(index):
        from .shared_context_recovery import pending_review

        if pending_review(run, run.ROOT / "local" / f"{index:03}"):
            return dict(unit=index, status="requires_shared_repair")
        try:
            return resolver.resolve(index)
        except EditorialConversationBlocked:
            if not pending_review(run, run.ROOT / "local" / f"{index:03}"):
                raise
            return dict(unit=index, status="requires_shared_repair")

    with ThreadPoolExecutor(max_workers=CONTEXT_WORKERS) as pool:
        results = list(pool.map(resolve, targets))
    blocked = [r["unit"] for r in results if r["status"] == "requires_shared_repair"]
    if blocked:
        from .shared_context_recovery import recover

        def resolve_staged(index, staged):
            original = resolver.ROOT
            try:
                resolver.ROOT = staged
                return resolver.resolve(index)
            finally:
                resolver.ROOT = original

        recovered = recover(run, iteration, blocked, resolve_deferred=resolve_staged)
        results = [r for r in results if r["unit"] not in blocked] + recovered
    from subtitler.uniform_transition import release_uniform_holds

    features = run.load(run.ROOT / "features/combined.json")
    holds = []
    for p in run.ROOT.glob("local/*/requested-refinement/blank-hold-*.json"):
        record = run.load(p)
        if record["source_id"] != run.SID or record["source_digest"] != features["game_digest"]:
            raise ValueError("Requested refinement source mismatch")
        holds.extend(tuple(x) for x in record["spans"])
    features["protected_visual_transitions"] = release_uniform_holds(features["protected_visual_transitions"], holds)
    run.save(run.ROOT / "features/combined.json", features)
    return dict(requested_owners=targets, results=results)


def performance_context():
    delivery = review_expressions
    # Boundary collection merges a shared feature store. Finish those writes in
    # source order; reviews then own separate packets, plans and request folders.
    owners = [
        int(p.parent.name)
        for p in sorted(run.ROOT.glob("local/*/validated.json"))
        if not (
            run.load(p.parent / "packet.json").get("macro_culling", {}).get("decision") == "omit_whole"
            and all(s["treatment"] == "remove" for s in run.load(p)["sections"])
        )
    ]
    prepared = {index: delivery.prepare(index) for index in owners}

    def review(index):
        return dict(owner=index, result=delivery.main(index, delivery_detail=True, prepared=prepared[index]))

    with ThreadPoolExecutor(max_workers=SOL_WORKERS) as pool:
        results = list(pool.map(review, owners))
    return dict(owners=results)


def semantic_handoffs():
    return handoff_stage.main(run, iteration)


def narration_consolidation():
    result = consolidation.main(run)
    from subtitler.editorial_assembled_join_review import assert_review_current

    try:
        assert_review_current(run)
    except ValueError:
        semantic_handoffs()
    return result


def global_integrity():
    from subtitler.editorial_assembled_join_review import assert_review_current

    assert_review_current(run)
    handoffs = handoff_stage
    for p in sorted(run.ROOT.glob("local/*/validated.json")):
        packet = run.load(p.with_name("packet.json"))
        iteration.checked(run.load(p), packet, packet["treatment_route"], require_ready=True)
        handoffs.verify_export_joins(run, int(p.parent.name), packet, run.load(p))
    audit_full.main()
    return run.load(run.ROOT / "global-integrity.json")


def export():
    from subtitler.editorial_workspace import planning_units

    speech = run.load(run.ROOT / "audio/planner-evidence.json")
    plans = [run.load(run.ROOT / "local" / f"{i:03}" / "validated.json") for i in range(len(planning_units(run.ROOT)))]
    summary = run.export(plans, speech)
    if summary.get("status") == "zero_retained":
        return dict(whole=summary, focused=[])
    focus = focus_reviews
    narration = [
        int(p.parent.name) for p in run.ROOT.glob("local/*/packet.json") if run.load(p).get("narration_consolidations")
    ]
    reset = [
        int(p.parent.name)
        for p in run.ROOT.glob("local/*/packet.json")
        if any(e["role"] == "between_run_configuration" for e in run.load(p)["episode_roles"])
    ]
    reviews = []
    if narration:
        reviews.append(
            focus.publish_focus(
                list(range(max(0, min(narration) - 1), min(narration) + 1)), "canonical-narration-and-meaning-handoffs"
            )
        )
    parents = [
        parent
        for p in run.ROOT.glob("local/*/packet.json")
        for parent in run.load(p).get("narration_consolidations", [])
    ]
    if parents:
        parent = max(parents, key=lambda p: p["end_ms"] - p["start_ms"])
        owners = [
            int(p.parent.name)
            for p in run.ROOT.glob("local/*/packet.json")
            if run.load(p)["scope_ms"][0] < parent["end_ms"] and run.load(p)["scope_ms"][1] > parent["start_ms"]
        ]
        requested = list(range(max(0, min(owners) - 1), max(owners) + 1))
        if len(owners) > 1 and not any(set(requested) <= set(view["units"]) for view in reviews):
            reviews.append(focus.publish_focus(requested, "canonical-consolidated-narration"))
    if reset:
        requested = list(range(min(reset), max(reset) + 1))
        if not any(set(requested) <= set(view["units"]) for view in reviews):
            reviews.append(focus.publish_focus(requested, "canonical-mistake-reaction-and-reset"))
    return dict(whole=summary, focused=reviews)
