"""Choose a passage treatment before compiling source-timed editorial actions."""
from typing import Any

from .editorial_cutscene_policy import CUTSCENE_POLICY
from .editorial_event_relationships import RELATIONSHIP_PLANNING_POLICY

ROUTES = ("ordinary", "setup_configuration", "wave_retries", "boss_retries", "boss_battle", "cutscene")
ARCHETYPES = ("travel_backtracking", "obstacle_puzzle", "continuous_encounter", "retry_loop",
              "instruction_discovery", "state_change", "story_dialogue")
TREATMENTS = ("source_edit", "condense_narration", "omit")
ROUTER_POLICY = """Classify the passage by its actual purpose and evidence, not a game title.
Label up to three salient archetypes on the route and up to two on each subepisode independently.
Use [] when uncertain. state_change means a loot, gear, crafting, upgrade or unlock action with
a persistent before-to-after consequence.
Only when an embedded opening cue (tutorial title, chest or gate opening) creates a specific viewer
expectation, add one conditional sentence to that subepisode's reason_ja: omit the interaction whole
or, if its opening cue is shown, carry it through the readable outcome. Reserve entry_exit_contract_ja
for owner-edge dependencies and leave actual selection to the planner's unit_ledger.
Use macro_culling editorial_tier, tier_reason_ja, retention_basis_ja and focus_hint_ja as advisory
compression posture. On mixed owners apply each constituent tier only within its stated source range.
For trim_candidate, mark dispensable process subepisodes omit with a concise
evidence reason. Keep setup, callbacks, distinctive commentary or outcomes that earn their runtime;
zero or several beats may qualify. core_story and highlight_commentary add no omission pressure.
A tier alone never overrides a locked passage or drops required setup.
For live commentary with occasional narration, direct removal is the default for dispensable process.
Long setup/configuration/preparation with much deliberation and few consequential changes
is a condensation candidate when its completed plan and choices are better conveyed as one coherent
summary than as many successive original explanations. Assess the aggregate viewing burden of the
whole episode, not whether each individual choice has a short usable comment. Original commentary
being available does not by itself make a long setup preferable to a concise result-focused narration.
Routine recovery or repeated preparation need not be narrated.
Duration alone never requires narration. If nothing worth carrying forward happened, omit.
Choose source_edit when original discovery, humor or performance earns its runtime.
Differentiate repeated waves from a single multiphase boss using evidenced attempts.
A retry owner may contain recovery, preparation or exploration: give these their own
subepisode treatment and do not apply combat rules to them. Retain one coherent owner.
Narration communicates affirmative essential facts, not lists of things not done.
Explain each subepisode's viewer contribution before prescribing its setup or outcome.
UI facts may need no footage. Retain enough context for selected reactions and intelligible handoffs;
when keeping a transition, preserve its completion, but a dispensable event may be omitted whole.
""" + RELATIONSHIP_PLANNING_POLICY


def effective_archetypes(route: dict[str, Any]) -> set[str]:
    tags = set(route.get("archetypes", []))
    for episode in route.get("subepisodes", []):
        tags.update(episode.get("archetypes", []))
    if route.get("route") in ("wave_retries", "boss_retries"):
        tags.add("retry_loop")
    return tags


def route_schema(evidence_ids: list[str], fixed_kind: str | None = None) -> dict[str, Any]:
    text = {"type": "string", "minLength": 1}
    tags = {"type": "array", "items": {"type": "string", "enum": list(ARCHETYPES)}}
    props: dict[str, Any] = {
        "route": {"type": "string", "enum": [fixed_kind] if fixed_kind else [r for r in ROUTES if r != "cutscene"]},
        "archetypes": dict(tags, maxItems=3),
        "treatment": {"type": "string", "enum": list(TREATMENTS)},
        "reason_ja": text, "knowledge_to_carry_ja": text,
        "original_moments_ja": text, "entry_exit_contract_ja": text,
        "evidence_ids": {"type": "array", "minItems": 1, "items": {"type": "string", "enum": evidence_ids}},
        "subepisodes": {"type": "array", "items": {
            "type": "object", "properties": {"archetypes": dict(tags, maxItems=2), "purpose_ja": text, "treatment": {"type": "string", "enum": list(TREATMENTS)}, "reason_ja": text},
            "required": ["archetypes", "purpose_ja", "treatment", "reason_ja"], "additionalProperties": False}},
    }
    return {"type": "object", "properties": props, "required": list(props), "additionalProperties": False}


def validate_route(route: dict[str, Any], packet: dict[str, Any]) -> None:
    refs = {r["id"] for r in packet["evidence"]}
    fixed = packet.get("fixed_passage")
    if fixed and route["route"] != fixed["kind"]:
        raise ValueError("The passage route must match the source-owned classification")
    if not fixed and route["route"] == "cutscene":
        raise ValueError("Cutscene routing needs a confirmed source span")
    if route["route"] not in ROUTES or route["treatment"] not in TREATMENTS:
        raise ValueError("Unknown passage routing")
    if not route["evidence_ids"] or set(route["evidence_ids"]) - refs:
        raise ValueError("Route must cite its own passage evidence")
    for row, limit in [(route, 3), *((child, 2) for child in route.get("subepisodes", []))]:
        labels = row.get("archetypes")
        if not isinstance(labels, list) or any(label not in ARCHETYPES for label in labels):
            raise ValueError("Expected a list of known archetypes")
        row["archetypes"] = list(dict.fromkeys(labels))
        if len(row["archetypes"]) > limit:
            raise ValueError("Too many salient archetypes")
    for key in ("reason_ja", "knowledge_to_carry_ja", "original_moments_ja", "entry_exit_contract_ja"):
        if not route[key].strip():
            raise ValueError("Route requires an explicit viewing contract")


def validate_treatment_handoff(plan: dict[str, Any], route: dict[str, Any]) -> None:
    if route.get("route") == "cutscene":
        sections = plan["sections"]
        if (len(sections) != 1 or sections[0]["treatment"] != "keep"
                or sections[0]["transition"] != "hard" or sections[0]["duration_frames"] != 0):
            raise ValueError("A confirmed cutscene must remain one continuous original keep")
    treatments = {r["treatment"] for r in plan["sections"]}
    expected = {"source_edit": "keep", "condense_narration": "narrate", "omit": "remove"}[route["treatment"]]
    if expected not in treatments and not plan.get("routing_deviation_ja", "").strip():
        raise ValueError("A changed parent treatment needs an explicit evidence-based reason")


_ROUTE_POLICIES = {
    "cutscene": CUTSCENE_POLICY,
    "boss_battle": (
        "Single-attempt boss battle: favor keeping the fight continuous through the result. "
        "Show meaningful phase transitions and enough of the action in each phase for the viewer "
        "to see how the fight develops. Make an internal cut only when the omitted stretch is "
        "clearly repetitive and both sides still show that progression. A clean join into the "
        "finisher is insufficient if the cut skips a phase transition or most of a distinct phase. "
        "When the evidence cannot establish what changes during the proposed omission, keep that stretch."
    ),
    "ordinary": "Ordinary passage: choose complete worthwhile events and their reactions. Do not apply repeated-attempt rules without an evidenced repeated encounter. Narration requires a meaningful knowledge gap.",
    "setup_configuration": "Setup/configuration: carry the resulting plan, consequential choices and reasons into later gameplay. Consider coherent narration condensation of loose deliberation; retain distinctive original banter/discovery and a complete handoff into execution. Omit inconsequential browsing instead of narrating inactivity. Never require narration solely because of a menu or duration.",
    "wave_retries": "Repeated waves: show new demonstrated progress without replaying every already-established successful wave. Distinct failed attempts can contribute useful progress or reactions. Assemble a coherent progression and verify joins; avoid duplicate preprogrammed reveals. Preparation and recovery subepisodes use their own selected treatment.",
    "boss_retries": (
        "Repeated single-boss attempts: favor one complete winning attempt through its phases. "
        "Compress earlier attempts to meaningful new progress or distinct reactions and do not repeat identical "
        "introductions. When a cut skips the attempt that an earlier approach leads into and the retained attempt "
        "already has a readable boss entrance, compare a speech-safe departure just after the last retained remark "
        "with keeping the earlier approach. Keep approach footage that carries distinct setup or makes the failure "
        "and restart understandable. Preparation, recovery and exploration subepisodes "
        "do not inherit combat-retention rules."
    ),
}


def route_policy(route: dict[str, Any]) -> str:
    policy = _ROUTE_POLICIES[route["route"]]
    if route["route"] in ("wave_retries", "boss_retries"):
        policy += (" The source retry timeline records verified deaths and observed returns separately; "
                   "an unknown return establishes no timing. Loading and preparation are context. "
                   "Treat nearby menu selection and item descriptions as separate source claims.")
    return policy



