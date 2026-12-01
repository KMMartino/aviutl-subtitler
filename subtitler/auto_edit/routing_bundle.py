"""Canonical adapter: classify and route once, repairing only contract failures."""

import json

from subtitler.editorial_feature_handoff import FEATURE_POLICY
from subtitler.editorial_routing_bundle import BUNDLE_POLICY, bundle_schema, validate_bundle


def classify_owner(run, packet, folder, index):
    fixed = packet.get("fixed_passage")
    if packet.get("keep_whole") or (fixed and fixed["kind"] == "cutscene"):
        from subtitler.editorial_cutscene_policy import continuous_keep_plan
        from subtitler.editorial_episode_roles import validate_episode_roles
        from subtitler.editorial_segment_router import validate_route

        kind = "ordinary" if packet.get("keep_whole") else "cutscene"
        purpose = packet["keep_whole"] if kind == "ordinary" else fixed["purpose_ja"]
        cut = continuous_keep_plan(packet, purpose, kind)["sections"][0]
        refs = cut["evidence_ids"]
        episode = dict(
            start_id=cut["start_id"],
            end_id=cut["end_id"],
            role="active_run" if kind == "ordinary" else "cutscene",
            reason_ja=purpose,
            evidence_ids=refs,
        )
        episodes = dict(episodes=[episode])
        route = dict(
            route=kind,
            treatment="source_edit",
            reason_ja=purpose,
            knowledge_to_carry_ja=purpose,
            original_moments_ja=purpose,
            entry_exit_contract_ja="原映像と原音を連続して残す。",
            evidence_ids=refs,
            archetypes=[],
            subepisodes=[],
        )
        validate_route(route, packet)
        run.save(folder / "episode-routing/result.json", episodes)
        run.save(folder / "routing/result.json", route)
        return validate_episode_roles(episodes, packet), route
    target = folder / "episode-routing-bundle"
    job = dict(
        operation=f"episode-and-route-{index:03}",
        model="gpt-6.1-terra",
        reasoning_effort="high",
        images=[],
        schema=bundle_schema(packet),
        prompt=FEATURE_POLICY + "\n" + BUNDLE_POLICY + json.dumps(run.editorial_payload(packet), ensure_ascii=False),
    )
    value = run.inspect(job, target)
    for attempt in range(3):
        try:
            roles, route = validate_bundle(value, packet)
            # Preserve component contracts for downstream tools and provenance.
            run.save(
                folder / "episode-routing/result.json",
                dict(episodes=[{k: v for k, v in r.items() if k not in ["start_ms", "end_ms"]} for r in roles]),
            )
            run.save(folder / "routing/result.json", route)
            return roles, route
        except ValueError as error:
            if attempt == 2:
                raise
            correction = dict(
                job,
                operation=f"episode-and-route-{index:03}-contract-{attempt}",
                prompt=job["prompt"] + "\nCorrect source coverage/reference/route contract failures "
                "together; half-open episode end frames belong to the next episode.\n"
                + json.dumps(dict(candidate=value, failure=str(error)), ensure_ascii=False),
            )
            dest = target / f"contract-{attempt}"
            value = run.inspect(correction, dest)
