"""Source-wide editorial triage before independent owner planning."""

from bisect import bisect_left, bisect_right
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
import json
import re

from subtitler.editorial_concurrency import SOL_WORKERS
from subtitler.editorial_context_recovery import request_identity
from subtitler.editorial_split_structure import VERSION as SPLIT_STRUCTURE_VERSION, bind_members, project_evidence
from subtitler.editorial_planning_roster import MACRO_CULLING_VERSION
from subtitler.editorial_thought_context import validate_thoughts

CHUNK_SIZE = 24
TIERS = ("core_story", "highlight_commentary", "trim_candidate", "routine_filler")
PROTECTED = {"cutscene", "boss_battle", "boss_retries", "wave_retries"}
POLICY = """Decide in exact structure order. Aim for about 25–40% overall source-time retention
after local editing; plan_normally delegates finer selection and need not retain the entire owner.
Plan normally for confirmed cutscenes, boss/wave retries, story or NPC dialogue, named mini-bosses
or elites, a new enemy/mechanic's first appearance, standout commentary/reactions, active cross-owner
callbacks/event payoffs, and mixed or uncertain owners. Omit whole generic mob rooms with already-seen
enemies and no elite/story/new mechanic/standout reaction, routine traversal/backtracking/ordinary
pickups, and routine menus/housekeeping. For retries focus on first reveal, phase shifts, standout deaths
and winning run; cut repetitive middle attempts. In compact Japanese name the specific beat justifying
planning in retention_basis_ja. For omissions name what is forgone
in forgone_ja. Leave inapplicable fields empty. Cite unique supplied IDs, including local evidence.
Full thoughts, callbacks and straddling event summaries are context. Credit only locally cited members or
witnessed cards. Leave focus_hint_ja empty when the complete beat should survive. Prefix a selective hint
with 選択： when only part should survive. Between two fights you actually retain, you may plan an otherwise
disposable approach, arrival or reveal if it gives the edit breathing room. Cite one supplied breather
passage, identify its 2–4 seconds in focus_hint_ja, and leave the rest for trimming. Zero is valid.
Every owner listed in callback_owners must plan normally."""


def substantive_member(text):
    # Standalone breaths and hesitations do not establish the meaning of a callback.
    words = re.sub(r"[\W_]+", "", text)
    return bool(words and not re.fullmatch(r"(?:[はハあアぁァふフゥぅーっッ]+|ため息|溜息|sighs?)", words, re.I))


def build_input(source_id, shared, meaning, speech, vocals, prepass=None):
    speech_rows = speech["semantic_speech"]
    thoughts = bind_members(validate_thoughts(meaning, speech_rows), speech_rows)
    units = []
    evidence = {}
    for u in shared["units"]:
        key = "purpose:" + u["id"]
        evidence[key] = u["purpose_ja"]
        signals = dict(
            duration_sec=(u["end_ms"] - u["start_ms"]) / 1000,
            spoken_ratio=0,
            thought_count=0,
            verified_link_count=0,
            has_outgoing_link=False,
            has_incoming_link=False,
            gameplay_reference_count=0,
            introduces_new_term=False,
            new_term_count=0,
        )
        units.append(
            dict(
                id=u["id"],
                kind=u["kind"],
                start_ms=u["start_ms"],
                end_ms=u["end_ms"],
                purpose_ja=u["purpose_ja"],
                evidence_ids=[key],
                signals=signals,
            )
        )
    ends = [u["end_ms"] for u in units]

    def indices(a, b):
        i = bisect_right(ends, a)
        while i < len(units) and units[i]["start_ms"] < b:
            yield i
            i += 1

    def add(key, summary, owners):
        evidence[key] = summary
        for i in owners:
            units[i]["evidence_ids"].append(key)

    intervals = []
    for row in sorted([*speech_rows, *speech.get("protected_audio", [])], key=lambda r: r["start_ms"]):
        a, b = row["start_ms"], row["end_ms"]
        if a >= b:
            continue
        if intervals and a <= intervals[-1][1]:
            intervals[-1][1] = max(intervals[-1][1], b)
        else:
            intervals.append([a, b])
    spoken = Counter()
    for a, b in intervals:
        for i in indices(a, b):
            u = units[i]
            spoken[i] += min(b, u["end_ms"]) - max(a, u["start_ms"])
    for i, total in spoken.items():
        u = units[i]
        u["signals"]["spoken_ratio"] = round(total / (u["end_ms"] - u["start_ms"]), 6)

    events = shared.get("event_map", {})
    event_owners = {e["id"]: set() for e in events.get("events", [])}
    owners = {t["id"]: set() for t in thoughts}
    supported = {t["id"]: set() for t in thoughts}
    for i, u in enumerate(units):
        local = project_evidence(u["start_ms"], u["end_ms"], thoughts, events.get("events", []))
        u.update(local)
        u["callbacks"] = []
        substantive = []
        for m in local["members"]:
            add(m["id"], m["text"], [i])
            owners[m["thought_id"]].add(i)
            if substantive_member(m["text"]):
                if not m["crosses_edge"]:
                    substantive.append(m["id"])
                supported[m["thought_id"]].add(i)
        u["signals"]["thought_count"] = len({m["thought_id"] for m in local["members"]})
        event_refs = []
        for e in local["events"]:
            ref = f"{u['id']}:{e['id']}"
            e["citation"] = ref
            add(ref, e["summary_ja"], [i])
            for sample in e.get("samples", []):
                if sample.get("id"):
                    add(sample["id"], sample.get("summary_ja", e["summary_ja"]), [i])
            event_refs.append(ref)
            event_owners[e["id"]].add(i)
        u["local_coverage"] = dict(version=MACRO_CULLING_VERSION, member_ids=substantive, event_ids=event_refs)
    for link in events.get("links", []):
        if link.get("verification") != "supported":
            continue
        outgoing = event_owners[link["from_id"]]
        incoming = event_owners[link["to_id"]]
        for i in outgoing | incoming:
            signals = units[i]["signals"]
            signals["verified_link_count"] += 1
            signals["has_outgoing_link"] |= i in outgoing
            signals["has_incoming_link"] |= i in incoming
    for ref in shared.get("gameplay_references", []):
        moment = ref["moment"]
        local = set(indices(*ref["scope_ms"])) | set(indices(moment["start_ms"], moment["end_ms"]))
        for i in local:
            units[i]["signals"]["gameplay_reference_count"] += 1
        add(ref["id"], moment["summary_ja"], local)
    first = {}
    terms = (prepass or {}).get("components", {}).get("terminology", {}).get("entries", [])
    for entry in terms:
        if (
            entry.get("recognition_vetted")
            and entry.get("status") == "confirmed"
            and entry.get("source_id", source_id) == source_id
            and entry.get("evidence_scope_ms")
        ):
            point = entry["evidence_scope_ms"][0]
            term = entry["term"]
            first[term] = min(first.get(term, point), point)
    for term, point in first.items():
        i = bisect_right(ends, point)
        if i < len(units) and units[i]["start_ms"] <= point:
            units[i]["signals"]["new_term_count"] += 1
            units[i]["signals"]["introduces_new_term"] = True
            add("term:" + term, term, [i])
    for v in (vocals or {}).get("observations", []):
        add(v["id"], v["kind"], indices(*v["source_interval_ms"]))
    protected = set()
    for c in meaning.get("callbacks", []):
        ends_by_thought = [c["earlier_thought_id"], c["later_thought_id"]]
        visible = set.union(*(owners[key] for key in ends_by_thought))
        for i in visible:
            units[i]["callbacks"].append(c)
        if len(visible) > 1:
            for key in ends_by_thought:
                if len(supported[key]) == 1:
                    protected.add(units[next(iter(supported[key]))]["id"])
    return dict(
        source_id=source_id,
        story=shared.get("story_ja"),
        units=units,
        evidence=evidence,
        callback_owners=sorted(protected),
        locked_owners=[u["id"] for u in shared["units"] if "fixed_passage" in u or u["kind"] in PROTECTED],
        vocal_inspection="absent" if vocals is None else "inspected",
    )


def decision_schema(material):
    def obj(fields):
        return dict(type="object", properties=fields, required=list(fields), additionalProperties=False)

    s = dict(type="string")
    row = obj(
        dict(
            unit_id=dict(type="string", enum=[u["id"] for u in material["units"]]),
            decision=dict(type="string", enum=["plan_normally", "omit_whole"]),
            retention_basis_ja=s,
            focus_hint_ja=s,
            forgone_ja=s,
            evidence_ids=dict(
                type="array", items=s, description="Cite local IDs. Cite the timed passage ID for a breather."
            ),
        )
    )
    return obj(dict(decisions=dict(type="array", items=row)))


def validate_decisions(value, material):
    units = material["units"]
    if not isinstance(value, dict):
        raise ValueError("Expected decisions object")
    rows = value.get("decisions")
    if (
        set(value) != {"decisions"}
        or not isinstance(rows, list)
        or [r.get("unit_id") if isinstance(r, dict) else None for r in rows] != [u["id"] for u in units]
    ):
        raise ValueError("Expected exact ordered owner roster")
    fields = set(decision_schema(material)["properties"]["decisions"]["items"]["required"])
    protected = set(material["locked_owners"]) | set(material["callback_owners"])
    for r, u in zip(rows, units):
        omit = r.get("decision") == "omit_whole"
        if (
            set(r) != fields
            or r["decision"] not in ("plan_normally", "omit_whole")
            or not all(isinstance(r[k], str) for k in ("retention_basis_ja", "focus_hint_ja", "forgone_ja"))
            or bool(r["retention_basis_ja"].strip()) == omit
            or bool(r["forgone_ja"].strip()) != omit
        ):
            raise ValueError(f"Invalid decision or rationale for {u['id']}")
        if omit and u["id"] in protected:
            raise ValueError(f"Protected owner {u['id']} requires normal planning")
        refs = r["evidence_ids"]
        if (
            not isinstance(refs, list)
            or any(not isinstance(i, str) for i in refs)
            or len(set(refs)) != len(refs)
            or not set(refs) <= material["evidence"].keys()
            or not set(refs).intersection(u["evidence_ids"])
        ):
            raise ValueError(f"Expected unique known citations including local evidence for {u['id']}")
    positions = {r["unit_id"]: i for i, r in enumerate(rows)}
    for row in rows:
        if sum(ref in material.get("breather_candidates", {}) for ref in row["evidence_ids"]) > 1:
            raise ValueError("Choose at most one breather passage per owner")
        for ref in row["evidence_ids"]:
            candidate = material.get("breather_candidates", {}).get(ref)
            if candidate is None:
                continue
            left, right = (positions[key] for key in candidate["neighbors"])
            if (
                row["unit_id"] != candidate["unit_id"]
                or row["decision"] != "plan_normally"
                or not row["focus_hint_ja"].strip()
                or any(rows[k]["decision"] != "plan_normally" for k in (left, right))
                or any(r["decision"] != "omit_whole" for r in rows[left + 1 : right] if r is not row)
            ):
                raise ValueError("Breather citation requires selective focus between adjacent retained encounters")
    return rows


def checked_job(run, folder, operation, policy, payload, schema, validate, effort):
    job = dict(
        operation=operation,
        model="gpt-6.1-terra",
        reasoning_effort=effort,
        timeout_sec=600,
        images=[],
        schema=schema,
        prompt=policy + "\n" + json.dumps(payload, ensure_ascii=False, separators=(",", ":")),
    )
    binding = request_identity(dict(version=MACRO_CULLING_VERSION, job=job))
    target = folder / binding
    value = run.inspect(job, target, retry_timeout=False)
    try:
        rows = validate(value)
    except ValueError as error:
        correction = dict(
            job,
            prompt=job["prompt"]
            + "\nCorrect "
            + str(error)
            + ". Return the complete decisions list for ALL owners in exact original order, not only the fixed owner.\n"
            + json.dumps(value, ensure_ascii=False),
        )
        rows = validate(run.inspect(correction, target / request_identity(correction), retry_timeout=False))
    run.save(target / "validated.json", rows)
    return rows, binding


def tier_chunk(run, material, start, folder):
    units = material["units"]
    owned = units[start : start + CHUNK_SIZE]
    before = units[max(0, start - 2) : start]
    after = units[start + len(owned) : start + len(owned) + 2]
    visible = before + owned + after
    ids = [u["id"] for u in owned]
    payload = dict(
        source_id=material["source_id"],
        owned=owned,
        before=before,
        after=after,
        evidence={key: material["evidence"][key] for u in visible for key in u["evidence_ids"]},
        vocal_inspection=material["vocal_inspection"],
    )
    fields = dict(
        unit_id=dict(type="string", enum=ids),
        editorial_tier=dict(type="string", enum=list(TIERS)),
        tier_reason_ja=dict(type="string"),
    )
    item = dict(type="object", properties=fields, required=list(fields), additionalProperties=False)
    schema = dict(
        type="object",
        properties=dict(tiers=dict(type="array", items=item)),
        required=["tiers"],
        additionalProperties=False,
    )

    def validate(value):
        rows = value.get("tiers", [])
        if [r["unit_id"] for r in rows] != ids or any(
            r["editorial_tier"] not in TIERS or not r["tier_reason_ja"].strip() for r in rows
        ):
            raise ValueError("Tier exactly the owned IDs in order, with a nonempty Japanese reason")
        return rows

    policy = (
        "Classify every owned unit in order. before and after are read-only continuity context. "
        "Choose core_story for essential progression/setup/payoff, highlight_commentary for distinctive "
        "creator beats, trim_candidate for mixed or compressible material, routine_filler for expendable "
        "repetition. Tier locked passages too. Ground a concise Japanese reason in the supplied facts; "
        "Credit only local members and witnessed events. cross_owner_context and callbacks explain continuity. "
        "Counts are context, never mandatory retention or omission thresholds."
    )
    return checked_job(run, folder, "macro-tiering", policy, payload, schema, validate, "low")


def travel_passages(row):
    passages = {}
    for event in row["events"]:
        for card in event["samples"]:
            if not re.search(r"進む|近づ|到着|到達|現れ|見え|姿を現|入る|抜け|向か|歩|走", card["summary_ja"]):
                continue
            points = card["sample_ms"]
            for start in points:
                j = bisect_left(points, start + 2000)
                if j < len(points) and points[j] <= start + 4000:
                    scope = (start, points[j])
                    passages.setdefault(
                        scope,
                        dict(scope_ms=list(scope), source_citation=event["citation"], summary_ja=card["summary_ja"]),
                    )
                    break
            if len(passages) == 3:
                return list(passages.values())
    return list(passages.values())


def add_breather_candidates(rows, material):
    """Offer timed travel between plausible encounters. Pass 2 decides which fights survive."""
    encounters = [
        i
        for i, row in enumerate(rows)
        if row["kind"] in {"boss_battle", "boss_retries", "wave_retries"}
        or any(re.search(r"戦闘|交戦|戦う|戦い|攻撃|討伐", e["summary_ja"]) for e in row["events"])
    ]
    candidates = {}
    for left, right in zip(encounters, encounters[1:]):
        neighbors = [rows[left]["unit_id"], rows[right]["unit_id"]]
        for i in range(left + 1, right):
            row = rows[i]
            if row["kind"] != "ordinary" or row["editorial_tier"] not in ("routine_filler", "trim_candidate"):
                continue
            passages = travel_passages(row)
            if not passages:
                continue
            row.update(neighboring_encounters=neighbors, breather_passages=passages)
            for passage in passages:
                lo, hi = passage["scope_ms"]
                ref = f"breather:{row['unit_id']}:{lo}-{hi}"
                passage["citation"] = ref
                candidates[ref] = dict(unit_id=row["unit_id"], neighbors=neighbors)
                material["evidence"][ref] = passage["summary_ja"]
                local_ids = material["units"][i]["evidence_ids"]
                if ref not in local_ids:
                    local_ids.append(ref)
    material["breather_candidates"] = candidates


def pacing_roster(material, tiers):
    by_kind, by_tier = Counter(), Counter()
    rows = []
    for unit, tier in zip(material["units"], tiers, strict=True):
        duration = unit["end_ms"] - unit["start_ms"]
        by_kind[unit["kind"]] += duration
        by_tier[tier["editorial_tier"]] += duration
        rows.append(
            dict(
                unit_id=unit["id"],
                kind=unit["kind"],
                purpose_ja=unit["purpose_ja"],
                signals=unit["signals"],
                editorial_tier=tier["editorial_tier"],
                tier_reason_ja=tier["tier_reason_ja"],
                citation=unit["evidence_ids"][0],
                members=unit["members"],
                local_thoughts=unit["local_thoughts"],
                events=unit["events"],
                callbacks=unit["callbacks"],
                cross_owner_context=unit["cross_owner_context"],
            )
        )
    add_breather_candidates(rows, material)
    return dict(
        source_id=material["source_id"],
        story_ja=material["story"],
        units=rows,
        callback_owners=material["callback_owners"],
        locked_owners=material["locked_owners"],
        duration_ms_by_kind=by_kind,
        duration_ms_by_tier=by_tier,
    )


def main(run):
    folder = run.ROOT / "macro-culling"
    vocal = run.ROOT / "features/vocal-observations.json"
    prepass = run.ROOT / "features/prepass.json"
    shared = run.load(run.ROOT / "structure/validated.json")
    if shared.get("split_structure_version") != SPLIT_STRUCTURE_VERSION:
        raise ValueError("Stale split structure; regenerate structure before macro culling")
    material = build_input(
        run.SID,
        shared,
        run.load(run.ROOT / "meaning/validated.json"),
        run.load(run.ROOT / "audio/planner-evidence.json"),
        run.load(vocal) if vocal.exists() else None,
        run.load(prepass) if prepass.exists() else None,
    )

    def classify(start):
        return tier_chunk(run, material, start, folder / f"chunk-{start // CHUNK_SIZE:03}")

    with ThreadPoolExecutor(max_workers=SOL_WORKERS) as pool:
        chunks = list(pool.map(classify, range(0, len(material["units"]), CHUNK_SIZE)))
    tiers = [tier for rows, _ in chunks for tier in rows]
    roster = pacing_roster(material, tiers)
    payload = dict(sources=[roster])
    rows, binding = checked_job(
        run,
        folder / "global",
        "macro-culling",
        POLICY
        + " Every locked_owners entry must plan normally. Weigh the relative tiers and duration totals across the roster; cite the applicable local evidence.",
        payload,
        decision_schema(material),
        lambda v: validate_decisions(v, material),
        "medium",
    )
    decisions = [
        dict(
            row,
            editorial_tier=tier["editorial_tier"],
            tier_reason_ja=tier["tier_reason_ja"],
            local_coverage=unit["local_coverage"],
        )
        for row, tier, unit in zip(rows, tiers, material["units"], strict=True)
    ]
    artifact = dict(
        version=MACRO_CULLING_VERSION,
        source_id=run.SID,
        input_binding=binding,
        chunk_bindings=[key for _, key in chunks],
        decisions=decisions,
    )
    run.save(folder / "validated.json", artifact)
    return artifact
