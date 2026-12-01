"""Project fine culling decisions onto stable, scene-safe planning owners."""
from pathlib import Path
import re
from typing import Any

MACRO_CULLING_VERSION = 3
KEEP_WHOLE_MAX_MS = 12_000
MERGE_MAX_MS = 180_000
VTRANS_TOL_MS = 1_500
ROSTER = Path("local/planning-roster.json")
Json = dict[str, Any]


def keep_whole(unit: Json, decision: Json | None) -> bool:
    if not decision:
        return False
    coverage = decision.get("local_coverage", {})
    focus = decision.get("focus_hint_ja", "").strip()
    # Older whole-beat descriptions can name the action shown. Selective instructions
    # (including duration, prioritization or a subset) always delegate to planning.
    selective = re.search(r"だけ|のみ|短|絞|中心|優先|重点|軸|一部|抜粋|厳選|秒|部分|瞬間|冒頭|末尾|限定|選択：|省|詰め|カット|圧縮|抜き出|ピックアップ", focus)
    whole_focus = not focus or (not selective and re.fullmatch(
        r"(?:.*(?:全体|一連|そのまま|通し).*|[^、。]+と[^、。]+を(?:見せる|示す))[。.!！]?", focus))
    return bool(unit.get("kind") == "ordinary" and not unit.get("fixed_passage")
                and not any(ref.startswith("breather:") for ref in decision.get("evidence_ids", []))
                and not unit.get("merged_unit_ids") and not decision.get("constituents")
                and decision.get("decision") == "plan_normally" and not decision.get("forced_plan_reason")
                and decision.get("editorial_tier") in ("core_story", "highlight_commentary")
                and 0 < unit["end_ms"] - unit["start_ms"] <= KEEP_WHOLE_MAX_MS
                and coverage.get("version") == MACRO_CULLING_VERSION
                and (coverage.get("member_ids") or coverage.get("event_ids")) and whole_focus)



def coalesce(units: list[Json], decisions: list[Json], transitions: list[Json]) -> tuple[list[Json], list[Json]]:
    if [u["id"] for u in units] != [d["unit_id"] for d in decisions]:
        raise ValueError("Macro decisions do not match the planning source roster")
    groups: list[list[tuple[Json, Json]]] = []
    previous_mergeable = False
    for unit, decision in zip(units, decisions, strict=True):
        start = unit["start_ms"]
        if groups and start != groups[-1][-1][0]["end_ms"]:
            raise ValueError("Planning owners must cover consecutive source intervals")
        mergeable = (unit["kind"] == "ordinary" and not unit.get("fixed_passage")
                     and decision["decision"] == "plan_normally" and not keep_whole(unit, decision))
        if (mergeable and previous_mergeable and unit["end_ms"] - groups[-1][0][0]["start_ms"] <= MERGE_MAX_MS
                and not any(t["start_ms"] - VTRANS_TOL_MS <= start <= t["end_ms"] + VTRANS_TOL_MS
                            for t in transitions)):
            groups[-1].append((unit, decision))
        else:
            groups.append([(unit, decision)])
        previous_mergeable = mergeable

    owners, policies = [], []
    for group in groups:
        first, policy = group[0]
        if len(group) > 1:
            last = group[-1][0]
            owner_id = f"merged:{first['id']}:{last['id']}"
            ids = [u["id"] for u, _ in group]
            purpose = " / ".join(dict.fromkeys(u["purpose_ja"] for u, _ in group))
            first = dict(first, id=owner_id, end_ms=last["end_ms"], end_id=last["end_id"],
                         merged_unit_ids=ids, purpose_ja=purpose)
            parts = [dict(d, start_ms=u["start_ms"], end_ms=u["end_ms"]) for u, d in group]
            tiers = {p["editorial_tier"] for p in parts}
            policy = dict(unit_id=owner_id, decision="plan_normally", constituents=parts,
                          editorial_tier=tiers.pop() if len(tiers) == 1 else "mixed", forgone_ja="",
                          evidence_ids=list(dict.fromkeys(ref for p in parts for ref in p["evidence_ids"])))
            for field in ("retention_basis_ja", "focus_hint_ja", "tier_reason_ja"):
                policy[field] = " / ".join(dict.fromkeys(p[field] for p in parts if p[field]))
        owners.append(first)
        policies.append(policy)
    return owners, policies
