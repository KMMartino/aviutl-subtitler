"""Normal post-planning vocal collection around every selected cut/narration edge."""

from concurrent.futures import ThreadPoolExecutor
import threading


def enrich(run, packet, plan, index, *, publish=True):
    from subtitler.editorial_prefetch import selection_signature

    signature = selection_signature(plan, [])
    if packet.get("selected_boundary_vocal_check", {}).get("candidate_sha256") == signature:
        return packet
    from . import collect_features as collector

    features = run.load(run.ROOT / "features/combined.json")
    scopes = []
    retained = [s for s in plan["sections"] if s["treatment"] != "remove"]
    for left, right in zip(retained, retained[1:]):
        if left["end_ms"] != right["start_ms"]:
            scopes.extend(
                (max(0, int(t) - 5000), min(run.DURATION, int(t) + 5000)) for t in [left["end_ms"], right["start_ms"]]
            )
    for s in retained:
        if s["treatment"] == "narrate":
            scopes.extend(
                (max(0, int(t) - 5000), min(run.DURATION, int(t) + 5000)) for t in [s["start_ms"], s["end_ms"]]
            )
    known = {tuple(r["source_interval_ms"]) for r in features["vocal_observations"]}
    known.update(tuple(r["binding"]["scope_ms"]) for r in features["vocal_inspection_unknowns"])
    pending = [scope for scope in sorted(set(scopes)) if scope not in known]
    total = 0.0
    for path in list(run.ROOT.glob("features/vocal-audio/*/response.json")) + list(
        run.ROOT.glob("local/**/response.json")
    ):
        usage = run.load(path).get("usage", {})
        total += sum(usage.get(k, 0) for k in ["prompt_tokens", "completion_tokens"]) * 4 / 1000000
    lock = threading.Lock()
    reserved = 0.0
    speech = run.load(run.ROOT / "audio/planner-evidence.json")

    def probe(scope):
        nonlocal total, reserved
        response = run.ROOT / "features/vocal-audio" / f"{scope[0]:09}-{scope[1]:09}" / "response.json"
        already_recorded = response.exists()
        reserve = 0.0 if already_recorded else 0.03
        with lock:
            if total + reserved + reserve > collector.vocal_budget_cap(run.DURATION):
                raise RuntimeError("PAUSE: canonical native audio experimental budget reached; evidence preserved")
            reserved += reserve
        actual = 0.0
        try:
            observations = collector.vocals(speech, probe_scope=scope, legacy_probe_alias=False)
            metadata = run.load(run.ROOT / "features/vocal-probes" / f"{scope[0]:09}-{scope[1]:09}.json")
            actual = 0.0 if already_recorded else metadata["conservative_rate_estimate_usd"]
            return observations, metadata
        finally:
            with lock:
                reserved -= reserve
                total += actual

    # Probe files are source-scoped. Only this caller mutates the combined feature store.
    with ThreadPoolExecutor(max_workers=4) as pool:
        results = list(pool.map(probe, pending))
    for observations, metadata in results:
        features["vocal_observations"] = list(
            {r["id"]: r for r in features["vocal_observations"] + observations}.values()
        )
        features["vocal_inspection_unknowns"].extend(
            r for r in metadata["unknown"] if r not in features["vocal_inspection_unknowns"]
        )
    added = len(results)
    if features["vocal_inspection_unknowns"]:
        features["status"]["vocalizations"] = "complete_with_unknowns"
    from subtitler.artifact_io import write_json_artifact

    write_json_artifact(run.ROOT / "features/combined.json", features)
    from subtitler.editorial_feature_handoff import compose_feature_packet

    packet = compose_feature_packet(packet, features)
    packet["selected_boundary_vocal_check"] = dict(
        candidate_sha256=signature, eligible_scopes=len(set(scopes)), additional_inspections=added
    )
    if publish:
        write_json_artifact(run.ROOT / "local" / f"{index:03}" / "packet.json", packet)
    return packet
