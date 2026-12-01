"""Coordinate content selections across owners before precise join certification."""

from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
import hashlib
import json
from math import ceil, floor
from pathlib import Path

from subtitler.editorial_completion import VIEWER_COMPLETION_POLICY
from subtitler.editorial_concurrency import SOL_WORKERS
from subtitler.editorial_entry_pacing import neighbor_omissions, selection_edges
from subtitler.editorial_retry_omissions import assemble

from subtitler.editorial_planner_guidance import MACRO_RETENTION_RULE

BOARD_VERSION = "clusters-v3"
MAX_IMAGES = 40
MAX_CORE = 6

POLICY = (
    """Coordinate these parallel editorial drafts as one viewer-facing sequence.
The board contains ACTUAL proposed selections, not promises that neighboring owners will retain
footage. Read both retained and omitted evidence: a source payoff only resolves a setup if the
combined selection actually communicates it (a draft ledger is a claim to evaluate, not proof).
You may jointly revise any non-cutscene owners in the writable core. Aim for a compelling,
concise edit with fewer, longer omissions where isolated fragments add little (no cut or retention
quota). Select content first; downstream arrival-black, motion, and performance checks certify
exact joins (attached images are selection evidence, not exact-motion certification). Use only each
owner's legal IDs, route and evidence, preserving gap-free coverage and coherent ledgers.
Cutscene owners are read-only; coordinate attempts across a cutscene using matching fixed_passage.
Return null for unchanged owners. To resolve all outstanding context questions using the supplied
neighbor drafts, return {"action":"clear_context_question"} only when the selection remains valid.
Otherwise return a complete replacement plan; summarize cross-owner
changes in group_decisions (Japanese).
represented_selection_ms is the span covered by this window plus read-only selected_neighbors
(source_extent_ms / selection_coverage_ms is the broader source range). Outside represented_selection_ms
choices are unknown, not omitted—judge abandoned expectations at actual omissions/treatment changes,
not window edges. Only listed owners are represented; gaps between scopes are unknown. Do not invent missing evidence; use missing_context when it would change content.
When context_recovery_review is supplied, use the latest rejected joins and reasons as repair targets
while preserving unrelated good selections (rejected alternatives are not approved edits).
For a thin omitted owner return null or give a specific reopen_reason_ja for full review.
If your joint amendments omit a neighbor's touching edge, update the adjacent entry audit
and close any retained outgoing setup that would otherwise depend on the omitted footage.
"""
    + VIEWER_COMPLETION_POLICY
    + "\n"
    + MACRO_RETENTION_RULE
)


def selected_speech(plan, speech):
    """Only whole, actually retained original utterances count as spoken payoffs."""
    keeps = []
    for section in plan["sections"]:
        if section["treatment"] != "keep":
            continue
        a, b = section["start_ms"], section["end_ms"]
        if keeps and keeps[-1][1] == a:
            keeps[-1] = (keeps[-1][0], b)
        else:
            keeps.append((a, b))
    return [row for row in speech if any(a <= row["start_ms"] and b >= row["end_ms"] for a, b in keeps)]


def board_draft(iteration, item):
    # Normalize a draft even if a newly selected seam still needs its opening audit.
    packet = dict(item["packet"], neighbor_omissions={})
    return iteration.checked(deepcopy(item["draft"]), packet, packet["treatment_route"], require_ready=False)


def prefetch_cut_images(run, iteration, snapshots):
    """Sample actual splice pairs only within contiguous represented stretches."""
    times = []
    last = None
    previous_end = None
    for i, item in sorted(snapshots.items()):
        packet = item["packet"]
        if packet["scope_ms"][0] != previous_end:
            last = None
        previous_end = packet["scope_ms"][1]
        plan = board_draft(iteration, item)
        for section in plan["sections"]:
            if section["treatment"] == "remove":
                continue
            if last is not None and last["end_ms"] < section["start_ms"]:
                # ffmpeg seeks to the first frame at/after the requested timestamp.
                departure = floor((ceil(last["end_ms"] * 60 / 1000) - 1) * 1000 / 60)
                times.extend([max(ceil(last["start_ms"]), departure), ceil(section["start_ms"])])
            last = section
    if len(times) > MAX_IMAGES:
        pairs = list(zip(times[::2], times[1::2]))
        times = [t for j in range(MAX_IMAGES // 2) for t in pairs[round(j * (len(pairs) - 1) / (MAX_IMAGES // 2 - 1))]]
    with ThreadPoolExecutor(max_workers=2) as pool:
        frames = list(pool.map(lambda t: run.frame(t, prefix="shared-board-cut-context"), sorted(set(times))))
    for item in snapshots.values():
        packet = item["packet"]
        known = {f["id"] for f in packet["frames"]}
        additions = [
            f
            for f in frames
            if packet["scope_ms"][0] <= f["source_ms"] < packet["scope_ms"][1] and f["id"] not in known
        ]
        packet["frames"].extend(additions)
        packet["evidence"].extend(
            dict(id=f["id"], kind="native_frame", start_ms=f["source_ms"], end_ms=f["source_ms"] + 1) for f in additions
        )
        packet["board_cut_context_frames"] = [
            f for f in frames if packet["scope_ms"][0] <= f["source_ms"] < packet["scope_ms"][1]
        ]
        item["view"]["frames"].extend(additions)
        item["view"]["evidence"] = deepcopy(packet["evidence"])
    return frames


def request(
    run,
    iteration,
    snapshots,
    *,
    neighbors=None,
    selection_coverage_ms=None,
    freeze_thin=False,
    linked_core=False,
    roster=None,
):
    ids = sorted(snapshots)
    if not ids:
        raise ValueError("The shared draft board is empty")
    packets = [snapshots[i]["packet"] for i in ids]
    for left_id, right_id, left, right in zip(ids, ids[1:], packets, packets[1:]):
        if (not linked_core or right_id == left_id + 1) and left["scope_ms"][1] != right["scope_ms"][0]:
            raise ValueError("Shared board requires contiguous complete owners")
    neighbor_packets = [item["packet"] for item in (neighbors or {}).values()]
    if len({p["source_id"] for p in packets + neighbor_packets}) != 1:
        raise ValueError("Shared board cannot mix sources")
    represented = {**(neighbors or {}), **snapshots}
    drafts = {i: board_draft(iteration, item) for i, item in sorted(represented.items())}
    edges = (
        roster
        if roster is not None
        else selection_edges((i, draft, represented[i]["packet"]) for i, draft in drafts.items())
    )
    combined = dict(sections=[section for draft in drafts.values() for section in draft["sections"]])

    def spoken(i):
        packet = represented[i]["packet"]
        start, end = packet["scope_ms"]
        return selected_speech(
            combined, (row for row in packet["semantic_speech"] if row["end_ms"] > start and row["start_ms"] < end)
        )

    fields = {}
    owners = []
    cited = {}
    samples = {}
    for i in ids:
        item = snapshots[i]
        packet, draft = item["packet"], drafts[i]
        if packet.get("retry_whole"):
            schema = dict(type="null")
        elif packet.get("macro_thin"):
            schema = dict(
                type="object",
                properties=dict(reopen_reason_ja=dict(type="string")),
                required=["reopen_reason_ja"],
                additionalProperties=False,
            )
        else:
            schema = deepcopy(iteration.schema_for(packet))
        fields[f"owner_{i:03}"] = (
            dict(type="null")
            if (freeze_thin and packet.get("macro_thin")) or fixed(item)
            else dict(anyOf=[dict(type="null"), schema])
        )
        if draft.get("missing_context") and not packet.get("macro_thin") and not fixed(item):
            fields[f"owner_{i:03}"]["anyOf"].append(
                dict(
                    type="object",
                    required=["action"],
                    properties=dict(action=dict(type="string", enum=["clear_context_question"])),
                    additionalProperties=False,
                )
            )
        # Shared story is supplied once; local evidence remains source-bound.
        keys = [
            "source_id",
            "scope_ms",
            "macro_culling",
            "macro_thin",
            "retry_omissions",
            "boundaries",
            "evidence",
            "semantic_speech",
            "protected_audio",
            "context_voice_owners",
            "voice_cut_envelopes",
            "protected_game_dialogue",
            "protected_visual_transitions",
            "reference_facts",
            "event_context",
            "speech_thoughts",
            "gameplay_references",
            "episode_roles",
            "treatment_route",
            "fixed_passage",
            "prefetched_episode_context",
            "nearby_semantic_context",
            "vocal_observations",
            "performance_expression_native_evidence",
            "gameplay_audio_cues",
            "limitations",
            "context_recovery_review",
            "requested_hosted_speech",
            "requested_native_vocal_evidence",
            "adjacent_selected_sections",
            "review_scope",
        ]
        owners.append(
            dict(
                owner=i,
                draft=draft,
                selected_speech=spoken(i),
                source_context=dict(
                    {k: packet[k] for k in keys if k in packet}, neighbor_omissions=neighbor_omissions(i, edges)
                ),
            )
        )
        # Prioritize frames cited by draft entry audits, unit_ledger, and narration
        # anchors so the board actually sees the visual claims its drafts make,
        # then add each owner's start/middle/end and prefetched splice context.
        available = sorted(packet["frames"], key=lambda f: (f["source_ms"], f["id"]))
        by_id = {f["id"]: f for f in available}
        cited_ids = {a.get("entry_value", {}).get("event_frame_id") for a in draft.get("entry_context_audits", [])}
        for row in draft.get("unit_ledger", []):
            cited_ids.update(row.get("setup_ids", []))
            cited_ids.update(row.get("outcome_ids", []))
        for section in draft.get("sections", []):
            cited_ids.update(section.get("evidence_ids", []))
            for fact in section.get("facts", []):
                cited_ids.add(fact.get("anchor_frame_id"))
                cited_ids.update(fact.get("evidence_ids", []))
        for fid in sorted(cited_ids - {None}):
            if fid in by_id:
                cited[by_id[fid]["path"]] = by_id[fid]
        for position in sorted({0, len(available) // 2, len(available) - 1}):
            if available:
                frame = available[position]
                samples[frame["path"]] = frame

    decision_fields = dict(
        owners=dict(type="array", items=dict(type="integer", enum=ids)), decision_ja=dict(type="string")
    )
    fields["group_decisions"] = dict(
        type="array",
        items=dict(
            type="object", properties=decision_fields, required=list(decision_fields), additionalProperties=False
        ),
    )
    schema = dict(type="object", properties=fields, required=list(fields), additionalProperties=False)
    splice = {
        f["path"]: f
        for item in [*snapshots.values(), *(neighbors or {}).values()]
        for f in item["packet"].get("board_cut_context_frames", [])
    }

    # Reserve space for both sides of cuts and cited evidence before overview frames.
    def sample(values, limit):
        rows = list(values)
        if len(rows) <= limit:
            return rows
        return [rows[round(j * (len(rows) - 1) / (limit - 1))] for j in range(limit)] if limit > 1 else rows[:limit]

    splice_rows = sorted(splice.values(), key=lambda f: f["source_ms"])
    pairs = list(zip(splice_rows[::2], splice_rows[1::2]))
    chosen = {f["path"]: f for pair in sample(pairs, 10 if cited else 20) for f in pair}
    for tier in (cited, splice, samples):
        ordered = sorted(tier.items(), key=lambda pair: (pair[1]["source_ms"], pair[0]))
        chosen.update(sample(((k, v) for k, v in ordered if k not in chosen), MAX_IMAGES - len(chosen)))
    images = sorted(chosen.values(), key=lambda f: (f["source_ms"], f["path"]))
    coverage = selection_coverage_ms or [packets[0]["scope_ms"][0], packets[-1]["scope_ms"][1]]
    all_represented = packets + neighbor_packets
    represented_selection_ms = [
        min(p["scope_ms"][0] for p in all_represented),
        max(p["scope_ms"][1] for p in all_represented),
    ]
    story = packets[0].get("shared_story")
    if story and "units" in story:
        story = dict(
            story,
            units=[
                unit
                for unit in story["units"]
                if any(
                    unit["start_ms"] < p["scope_ms"][1] and unit["end_ms"] > p["scope_ms"][0] for p in all_represented
                )
            ],
        )
    payload = dict(
        scope_ms=[packets[0]["scope_ms"][0], packets[-1]["scope_ms"][1]],
        represented_selection_ms=represented_selection_ms,
        selection_coverage_ms=coverage,
        selected_neighbors=[
            dict(
                owner=i,
                scope_ms=item["packet"]["scope_ms"],
                draft=drafts[i],
                selected_speech=spoken(i),
                semantic_speech=item["packet"]["semantic_speech"],
            )
            for i, item in sorted((neighbors or {}).items())
        ],
        owners=owners,
        shared_story=story,
        frames=images,
    )
    if hasattr(run, "model_values"):
        from subtitler.editorial_context_format import planner_records

        encoded_payload = planner_records(run.model_values(payload))
    else:
        encoded_payload = run.editorial_payload(payload)
    return dict(
        operation="shared-draft-board-" + BOARD_VERSION,
        model="gpt-6.1-terra",
        reasoning_effort="medium",
        images=[f["path"] for f in images],
        schema=schema,
        compact_image_labels=True,
        prompt=run.planning_prompt() + "\n" + POLICY + "\n" + json.dumps(encoded_payload, ensure_ascii=False),
    )


def resolve(value, snapshots, validate, *, roster=None):
    """Validate every amendment atomically before any owner becomes authoritative."""
    expected = {f"owner_{i:03}" for i in snapshots} | {"group_decisions"}
    if set(value) != expected:
        raise ValueError("Shared board returned a different owner set")
    plans = {}
    for i, item in snapshots.items():
        amendment = value[f"owner_{i:03}"]
        if amendment is not None and fixed(item):
            raise ValueError("Cannot amend a fixed owner")
        if item["packet"].get("macro_thin") and amendment is not None:
            raise ValueError("Thin owner needs hydration before amendment")
        plan = item["draft"] if amendment is None else amendment
        if isinstance(amendment, dict) and "action" in amendment:
            if amendment != {"action": "clear_context_question"} or not item["draft"].get("missing_context"):
                raise ValueError("Invalid context-only resolution")
            plan = dict(item["draft"], missing_context=[], continuation_status="sufficient_context")
        plans[i] = assemble(deepcopy(plan), item["packet"])
    for decision in value["group_decisions"]:
        if not decision["owners"] or any(i not in snapshots for i in decision["owners"]):
            raise ValueError("Shared decision references an unknown owner")
    edges = dict(roster or {})  # The amended core overrides the read-only input roster.
    edges.update(selection_edges((i, plan, snapshots[i]["packet"]) for i, plan in plans.items()))
    return {i: validate(plan, packet_with_neighbors(i, snapshots[i]["packet"], edges)) for i, plan in plans.items()}


def packet_with_neighbors(index, packet, edges):
    if index not in edges:
        return packet
    return dict(packet, neighbor_omissions=neighbor_omissions(index, edges))


def fixed(item):
    return item["packet"].get("retry_whole") or item["packet"]["treatment_route"].get("route") == "cutscene"


def build_clusters(snapshots, *, exhausted=None):
    """Merge intersecting writable seeds, then partition each component in source order."""
    from subtitler.editorial_encounter_ownership import retry_parents

    seeds = []

    def seed(*indices):
        core = {i for i in indices if i in snapshots and not fixed(snapshots[i])}
        if core:
            seeds.append(core)

    if exhausted is not None:
        for i in exhausted:
            if i not in snapshots or fixed(snapshots[i]):
                raise ValueError("Missing or fixed exhausted owner")
            implicated = [i - 1, i, i + 1]
            passage = (snapshots[i]["packet"].get("fixed_passage") or {}).get("id")
            for step in (-1, 1):
                middle, far = i + step, i + step * 2
                if passage and middle in snapshots and fixed(snapshots[middle]) and far in snapshots:
                    other = snapshots[far]["packet"].get("fixed_passage") or {}
                    if other.get("id") == passage:
                        implicated.append(far)
            seed(*implicated)
    else:
        events = defaultdict(dict)
        thoughts = defaultdict(dict)
        links = set()
        passage_links = set()
        # Thin omission packets need not duplicate the neighbor's thought evidence.
        thought_records = {
            row["id"]: row for item in snapshots.values() for row in item["packet"].get("speech_thoughts", [])
        }
        for i, item in sorted(snapshots.items()):
            packet, draft = item["packet"], item["draft"]
            a, b = packet["scope_ms"]
            sections = draft["sections"]
            for edge, neighbor in [(sections[0], i - 1), (sections[-1], i + 1)]:
                if (edge["treatment"] == "remove" or packet.get("macro_thin")) and (
                    neighbor not in snapshots or fixed(snapshots[neighbor])
                ):
                    seed(i)
            if draft.get("missing_context") or draft.get("continuation_status") == "needs_more_context":
                neighbors = [i]
                for question in draft.get("missing_context", []):
                    if question["kind"] == "preceding_context":
                        neighbors.append(i - 1)
                    if question["kind"] == "following_context":
                        neighbors.append(i + 1)
                seed(*neighbors)
            graph = packet.get("event_context", {})
            links.update((r["from_id"], r["to_id"]) for r in graph.get("links", []))
            # A structured retry passage also connects successive event-map anchors
            # across fixed scenes, even when the one-hop graph has no causal edge.
            passage = packet.get("fixed_passage") or {}
            for parent in retry_parents(dict(fixed_passage=passage)):
                anchors = parent.get("evidence_ids", [])
                passage_links.update(zip(anchors, anchors[1:]))
            boundaries = {r["id"]: r["source_ms"] for r in packet.get("boundaries", [])}
            for records, index, spoken in [
                (graph.get("events", []), events, False),
                (thought_records.values(), thoughts, True),
            ]:
                for row in records:
                    start, end = max(a, row["start_ms"]), min(b, row["end_ms"])
                    if start >= end:
                        continue
                    retained = 0
                    for section in sections:
                        if section["treatment"] == "remove" or (spoken and section["treatment"] != "keep"):
                            continue
                        left = section.get("start_ms", boundaries.get(section.get("start_id")))
                        right = section.get("end_ms", boundaries.get(section.get("end_id")))
                        retained += max(0, min(right, end) - max(left, start))
                    index[row["id"]][i] = (retained > 0, retained < end - start - 0.001)

        def mismatches(left, right, *, adjacent=False):
            for i, (kept, trimmed) in left.items():
                for j, (other_kept, other_trimmed) in right.items():
                    if adjacent and any(
                        k not in snapshots or snapshots[k]["packet"]["treatment_route"].get("route") != "cutscene"
                        for k in range(min(i, j) + 1, max(i, j))
                    ):
                        continue
                    if i != j and ((kept and other_trimmed) or (other_kept and trimmed)):
                        seed(i, j)

        for left, right in links:
            mismatches(events[left], events[right])
        for left, right in passage_links:
            mismatches(events[left], events[right], adjacent=True)
        for members in thoughts.values():
            mismatches(members, members)
    components = []
    for seed_ids in seeds:
        remaining = []
        for component in components:
            if seed_ids & component:
                seed_ids |= component
            else:
                remaining.append(component)
        components = [*remaining, seed_ids]
    clusters = []
    for component in components:
        ids = sorted(component)
        clusters.extend(ids[start : start + MAX_CORE] for start in range(0, len(ids), MAX_CORE))
    return sorted(clusters)


def coordinate(run, iteration, snapshots, folder, *, exhausted=None):
    """Workers read the same initial selections and commit disjoint validated cores."""
    from subtitler.editorial_context_recovery import request_identity

    clusters = build_clusters(snapshots, exhausted=exhausted)
    coverage = [snapshots[min(snapshots)]["packet"]["scope_ms"][0], snapshots[max(snapshots)]["packet"]["scope_ms"][1]]

    units = (snapshots[min(snapshots)]["packet"].get("shared_story") or {}).get("units", [])
    if units and "start_ms" in units[0] and "end_ms" in units[-1]:
        coverage = [units[0]["start_ms"], units[-1]["end_ms"]]

    def validate(value, packet):
        return iteration.checked(value, packet, packet["treatment_route"], require_ready=False)

    def roster_edges(items):
        return selection_edges((i, item["draft"], item["packet"]) for i, item in items.items())

    initial_edges = roster_edges(snapshots)

    def worker(entry, *, source=snapshots, edges=initial_edges, allow_reopen=True):
        number, ids = entry
        group = {i: deepcopy(source[i]) for i in ids}
        candidates = {n for i in ids for n in range(i - 2, i + 3) if n in source and n not in group}
        nearest = sorted(candidates, key=lambda n: (min(abs(n - i) for i in ids), n))[:4]
        neighbors = {i: deepcopy(source[i]) for i in nearest}
        prefetch_cut_images(run, iteration, {**group, **neighbors})
        context = dict(neighbors=neighbors, selection_coverage_ms=coverage, linked_core=True, roster=edges)
        decisions = []
        cache_hits = 0

        def submit(job):
            nonlocal cache_hits
            digests = [
                hashlib.sha256(Path(p).read_bytes()).hexdigest() if Path(p).exists() else str(p)
                for p in job.get("images", [])
            ]
            target = (
                folder
                / BOARD_VERSION
                / f"cluster-{number:03}"
                / ("request-" + request_identity(dict(job=job, image_digests=digests)))
            )
            if (target / "result.json").exists():
                cache_hits += 1
                value = run.load(target / "result.json")
            else:
                value = run.inspect(job, target)
            return value, target

        def assess(candidate, allow_reopen):
            ordinary = dict(candidate)
            reopened = {}
            for i, item in group.items():
                key = f"owner_{i:03}"
                reason = ordinary.get(key)
                if allow_reopen and item["packet"].get("macro_thin") and reason is not None:
                    if (
                        not isinstance(reason, dict)
                        or set(reason) != {"reopen_reason_ja"}
                        or not (isinstance(reason["reopen_reason_ja"], str) and reason["reopen_reason_ja"].strip())
                    ):
                        raise ValueError("Expected a reason for reopening an omitted owner")
                    reopened[i] = reason
                    ordinary[key] = None
            return resolve(ordinary, group, validate, roster=edges), reopened

        def review(job, allow_reopen):
            value, target = submit(job)
            try:
                plans, reopened = assess(value, allow_reopen)
            except ValueError as error:
                repair = dict(
                    job,
                    operation=job["operation"] + "-contract-repair",
                    prompt=job["prompt"]
                    + "\nCorrect only this contract failure.\n"
                    + json.dumps(dict(candidate=value, failure=str(error)), ensure_ascii=False),
                )
                value, target = submit(repair)
                plans, reopened = assess(value, allow_reopen)
            decisions.extend(value["group_decisions"])
            return plans, reopened, target

        job = request(run, iteration, group, **context, freeze_thin=not allow_reopen)
        plans, reopened, target = review(job, allow_reopen)
        if reopened:
            for i, plan in plans.items():
                group[i]["draft"] = plan
            for i in reopened:
                group[i] = iteration.hydrate_omitted_owner(i, group[i], folder=target / "hydration" / f"{i:03}")
            prefetch_cut_images(run, iteration, {**group, **neighbors})
            job = request(run, iteration, group, **context, freeze_thin=True)
            job["prompt"] += "\nReconsider the requested owners: " + json.dumps(reopened, ensure_ascii=False)
            plans, _, target = review(job, False)
        for i, plan in plans.items():
            group[i]["draft"] = plan
        run.save(target / "resolved.json", dict(plans={str(i): p for i, p in plans.items()}, decisions=decisions))
        return group, dict(owners=ids, decisions=decisions, request=str(target), local_cache_hits=cache_hits)

    items = dict(snapshots)
    decisions = []
    with ThreadPoolExecutor(max_workers=SOL_WORKERS) as pool:
        for group, audit in pool.map(worker, enumerate(clusters)):
            items.update(group)
            decisions.append(audit)
    # Parallel cores can change context for an owner they could only read. Repair
    # any newly invalid entry against the merged selection before publishing it.
    edges = roster_edges(items)
    affected = []
    for i, item in items.items():
        packet = packet_with_neighbors(i, item["packet"], edges)
        if packet.get("neighbor_omissions") != item["packet"].get("neighbor_omissions"):
            try:
                validate(deepcopy(item["draft"]), packet)
            except ValueError:
                affected.append(i)
    for number, i in enumerate(sorted(affected), start=len(clusters)):
        group, audit = worker((number, [i]), source=items, edges=roster_edges(items), allow_reopen=False)
        items.update(group)
        decisions.append(audit)
    edges = roster_edges(items)
    for i, item in items.items():
        packet = packet_with_neighbors(i, item["packet"], edges)
        if packet.get("neighbor_omissions") != item["packet"].get("neighbor_omissions"):
            validate(deepcopy(item["draft"]), packet)
            items[i] = dict(
                item, packet=packet, view=dict(item["view"], neighbor_omissions=packet["neighbor_omissions"])
            )
    run.save(
        folder / "resolved.json",
        dict(version=BOARD_VERSION, snapshots={str(i): p for i, p in items.items()}, groups=decisions),
    )
    return items
