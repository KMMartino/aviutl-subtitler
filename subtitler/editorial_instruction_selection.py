"""Select source-dependent instructions before planning, without choosing the edit."""
from typing import Any

from .editorial_planner_guidance import EDITORIAL_POLICY
from .editorial_preanalysis_facts import source_facts
from .editorial_instruction_applicability import SCENARIOS, applicable
from .editorial_segment_router import effective_archetypes

VERSION = 4

TACTICS = {
    'travel_backtracking': 'Connect the objective, key route choice, relevant spoken thought and arrival.',
    'obstacle_puzzle': 'Show the obstacle, decisive input and proof it worked.',
    'continuous_encounter': 'Connect the threat and distinctive exchange to a readable release or defeat.',
    'retry_loop': 'Cut at evidenced reset/re-entry cues. Select the first reveal, tactic or phase shift and decisive win when present.',
    'instruction_discovery': 'If it pays off, keep the minimum complete explanation and demonstration; otherwise omit the introduction and explanation together.',
    'state_change': 'Show the consequential choice and a readable before/after result; a single-frame flash cannot establish the change.',
    'story_dialogue': 'Connect setup, delivery and consequential response, including across ownership boundaries.',
}


def _needs_full_policy(route: dict[str, Any], tags: set[str], roles: dict[str, Any],
                       encounter: dict[str, Any]) -> bool:
    if "archetypes" not in route or not tags:
        return True
    if roles["status"] == "unresolved" or encounter["status"] == "unresolved":
        return True
    kind = route.get("route")
    expected = "ordinary" if kind == "setup_configuration" else kind
    if encounter["value"] != expected or ("retry_loop" in tags and kind not in ("wave_retries", "boss_retries")):
        return True
    role_names = {r["role"] for r in roles["rows"]}
    configuration = {"pre_run_configuration", "between_run_configuration"}
    if (kind == "setup_configuration") != bool(role_names & configuration):
        return True
    if len(role_names) != 1 or role_names & {"cutscene", "administrative_recovery", "introduction_or_ending"}:
        return True
    if role_names & configuration and tags & {"continuous_encounter", "retry_loop"}:
        return True
    return ("encounter_attempt" in role_names or expected == "boss_battle") and not (
        tags & {"continuous_encounter", "retry_loop"})

# Exact fragments keep the full-policy control unchanged and make omissions
# auditable. General selection, narration and setup/payoff principles stay shared.
BRANCHES = {
    'retries': '''For evidenced retries, use the supplied route: show meaningful new progress and distinct
reactions without repeating the same reveal. When a changed attempt matters, establish the reset through
a concise real cue or unmistakable handoff, rather than showing all loading and restoration. ''',
    'configuration': '''Only substantial pre-/between-run construction uses the long-setup condensation approach; an in-run
equipment screen remains active gameplay. ''',
    'combat_barks': '''Generic combat barks are optional; necessary story dialogue has its
supplied guard authority. ''',
    'interruption_return': '''After an interruption, resumed purposeful action can establish a return without an announcement;
jumping straight to an activity's conclusion may fail even when its sentence is self-contained.
''',
    'static_reference': '''A static reference can appear with its commentary; previous browsing is unnecessary merely to
prove it existed. ''',
    'trigger_reaction': '''A reaction to a mistake, crash or sound must
retain its actual trigger and enough context, or disappear as a coherent unit. Sound classes do not
mandate retention or prove humor. ''',
}


def select_instructions(packet: dict[str, Any], facts: dict[str, Any] | None = None) -> dict[str, Any]:
    """Unresolved/mixed or conflicting classifications keep the relevant branch."""
    facts = facts if facts is not None else packet.get('_editor_source_facts')
    facts = source_facts(packet) if facts is None else facts
    if facts['source_id'] != packet['source_id'] or facts['scope_ms'] != packet['scope_ms']:
        raise ValueError('Instruction selection crosses source ownership')
    roles = facts['episode_role']
    encounter = facts['encounter_form']
    treatment = packet.get('treatment_route', {})
    route = treatment.get('route')
    tags = effective_archetypes(treatment)
    decisions = {
        'retries': not (encounter['status'] in ('reused', 'decider')
                        and encounter['value'] == 'ordinary' and route in ('ordinary', 'setup_configuration')),
        'configuration': not (roles['status'] in ('reused', 'decider')
                              and bool(roles['rows'])
                              and not any(r['role'] in ('pre_run_configuration', 'between_run_configuration')
                                          for r in roles['rows'])
                              and route in ('ordinary', 'wave_retries', 'boss_retries')),
        # The complete collected field establishes that this particular class
        # has no local records. Missing collection never establishes absence.
        'combat_barks': not ('game_dialogue' in packet.get('feature_integration', {}).get('enabled', [])
                             and 'optional_game_dialogue' in packet
                             and not packet['optional_game_dialogue']),
    }
    decisions.update({name: applicable(facts, name) for name in SCENARIOS})
    if _needs_full_policy(treatment, tags, roles, encounter):
        decisions = dict.fromkeys(decisions, True)
    return dict(archetypes=sorted(tags), version=VERSION, source_id=packet['source_id'], scope_ms=packet['scope_ms'],
                retained=[k for k, keep in decisions.items() if keep],
                omitted=[k for k, keep in decisions.items() if not keep],
                basis=dict(episode_role_status=roles['status'],
                           roles=[r['role'] for r in roles['rows']],
                           encounter_status=encounter['status'], encounter_form=encounter['value'],
                           route=route, instruction_applicability=facts.get('instruction_applicability')),
                authority='Instruction applicability only; no keep/remove/narrate decisions.')


def selected_policy(packet: dict[str, Any], facts: dict[str, Any] | None = None) -> str:
    selection = select_instructions(packet, facts)
    policy = EDITORIAL_POLICY
    for name, text in BRANCHES.items():
        if policy.count(text) != 1:
            raise ValueError(f'Conditional instruction fragment changed: {name}')
        if name in selection['omitted']:
            policy = policy.replace(text, '')
    tactics = [text for tag, text in TACTICS.items() if tag in selection["archetypes"]]
    if tactics:
        policy += "\nFor selected beats only, apply each tactic to its matching subepisode:\n" + "\n".join(tactics)
    if any(row.get('loading_state') == 'loading' for row in packet.get('connected_episode_observations', [])):
        policy += ("\nConsider shortening uneventful loading waits. Preserve meaningful commentary and any "
                   "on-screen context it needs. Loading samples do not establish cut boundaries.")
    return policy
