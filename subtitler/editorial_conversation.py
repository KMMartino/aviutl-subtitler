"""Bounded editorial planning, contract repair and review in one stable conversation."""
from __future__ import annotations

from copy import deepcopy
import json
from typing import Any, Callable

from .editorial_completion import COMPACT_PROGRESSION_POLICY
from .editorial_context_format import compact_schema, expand_schema
from .editorial_cut_benefit import CUT_BENEFIT_POLICY, IncompleteJoinJudgments, join_judgment_schema
from .editorial_planner_guidance import BRIEF_MARKER

Json = dict[str, Any]
Check = Callable[[Json], Json]
Send = Callable[[str, str, Json, list[str]], Json]
ReviewContext = Callable[[Json], tuple[str, list[str]]]
Verify = Callable[[list[Json]], tuple[list[Json], list[str]]]

VERIFICATION_POLICY = """You may request a factual visual check when an uncertain event could change your edit.
Use verification_requests with a specific claim and its source start_ms/end_ms (at most 7000ms,
inside this owner's scope). At most two checks per conversation.
Write each claim as ONE falsifiable declarative visual assertion, not a question or instruction.
Separate execution from the name/value of a stat; never bundle multiple facts into one claim.
Use plan null and empty issues and episode_choices while requesting; otherwise verification_requests must be empty. This is optional:
do not request checks for facts already clear or irrelevant to the selected edit. The verifier examines
original frames, not your description as proof. observed/contradicted/unresolved describe evidence,
not retention instructions. Unresolved is not evidence that an event did not happen. Continue the
same planning or review phase after the result; retain editorial discretion over setup and payoff.
"""

EPISODE_CHOICE_POLICY = """Choose worthwhile footage before repairing its joins. For a low-value detour,
prefer one substantial omission over retaining more footage solely to finish an incidental movement.
Temporal adjacency is not a meaning dependency. Protect necessary retained speech from clipping,
but complete dispensable exchanges may be omitted when no retained meaning needs them.
Routine transit may end mid-action: an unfinished climb, walk or similar movement is not itself
an unfinished story. An intelligible jump to the next worthwhile scene does not require completing
that animation or showing the destination. This permission does not remove meaningful setup,
combat progression, speech dependencies or deliberate scene-transition protection.
For each affected episode compare two or three alternatives, including an omission alternative:
keep necessary speech/context and omit the detour; omit the whole dispensable episode; shorten
routine movement with an intelligible join; or keep an independently worthwhile episode/payoff.
Adding the payoff is justified only by its own viewer value, never merely to explain an already
selected fragment. If equally coherent, favor the alternative removing more low-value footage.
Reconsider nearby setup and the next meaningful scene together, stopping at an independently
useful event or thought. Do not propagate deletion backward merely because adjacent pieces touch.
Use supplied boundaries even when they fall during disposable movement; do not invent precise gaps.
Repair the affected episode without restoring unrelated accepted omissions. Compare at most three
such episodes per owner. Neither a cut count nor narration is mandatory.
"""


class EditorialConversationBlocked(ValueError):
    """No exportable, reviewed result within the bounded turn allowance."""


class VerifiedMenuRequired(EditorialConversationBlocked):
    """The reviewed candidate has a source-observed, targeted visual rejection."""

    def __init__(self, message: str, *, candidate: Json | None = None, review: Json | None = None):
        super().__init__(message)
        self.candidate = candidate
        self.review = review


def conversation_schema(plan_schema: Json, review_schema: Json, *, verification: bool = False,
                        join_review: bool = False) -> Json:
    plan = expand_schema(plan_schema)
    section = plan.get('properties', {}).get('sections', {}).get('items')
    evidence = deepcopy(section.get('properties', {}).get('evidence_ids', {'type': 'array', 'items': {'type': 'string'}})) if isinstance(section, dict) else {'type': 'array', 'items': {'type': 'string'}}
    strategies = ['keep_dependency_omit_detour', 'keep_episode_payoff', 'omit_episode', 'shorten_movement']
    strategy = {'type': 'string', 'enum': strategies}
    alternative = {'type': 'object', 'properties': {'strategy': strategy, 'reason_ja': {'type': 'string'}},
                   'required': ['strategy', 'reason_ja'], 'additionalProperties': False}
    choice = {'type': 'object', 'properties': {
        'episode_ja': {'type': 'string'}, 'evidence_ids': evidence,
        'alternatives': {'type': 'array', 'items': alternative, 'minItems': 2, 'maxItems': 3},
        'selected_strategy': strategy, 'viewer_value_ja': {'type': 'string'},
    }, 'required': ['episode_ja', 'evidence_ids', 'alternatives', 'selected_strategy', 'viewer_value_ja'],
        'additionalProperties': False}
    if isinstance(section, dict) and {'transition', 'duration_frames', 'relation'} <= set(section.get('properties', {})):
        hard, fade = deepcopy(section), deepcopy(section)
        hard['properties']['transition'] = {'type': 'string', 'enum': ['hard']}
        hard['properties']['duration_frames'] = {'type': 'integer', 'enum': [0]}
        fade['properties']['transition'] = {'type': 'string', 'enum': ['crossfade', 'dip_to_black']}
        fade['properties']['duration_frames'] = {'type': 'integer', 'minimum': 1, 'maximum': 120}
        relation = fade['properties']['relation']
        if 'enum' in relation:
            relation['enum'] = [r for r in relation['enum'] if r != 'motion_match']
        plan['properties']['sections']['items'] = {'anyOf': [hard, fade]}
    result: Json = {
        'type': 'object',
        'properties': {
            'plan': {'anyOf': [plan, {'type': 'null'}]},
            'issues': expand_schema(review_schema)['properties']['issues'],
            'episode_choices': {'type': 'array', 'items': choice, 'maxItems': 3},
        },
        'required': ['plan', 'issues', 'episode_choices'], 'additionalProperties': False,
    }
    if verification:
        from .editorial_fact_verification import request_schema
        result['properties']['verification_requests'] = dict(type='array', items=request_schema(), maxItems=2)
        result['required'].append('verification_requests')
    if join_review:
        result['properties']['join_judgments'] = {'type': 'array', 'items': join_judgment_schema()}
        result['required'].append('join_judgments')
    return compact_schema(result)


def run_editorial_conversation(*, send: Send, check: Check, review_context: ReviewContext,
                               prompt: str, images: list[str], schema: Json,
                               review_required: Callable[[Json], bool],
                               max_turns: int = 4, verify: Verify | None = None,
                               initial_candidate: Json | None = None, finish_pending_review: bool = False,
                               content_repair: bool = False, visual_repair: Callable[[Json, Json], bool] | None = None) -> Json:
    """Reuse one task, never return a candidate with unresolved review or contract failures.

    Transport and persistence belong to send. Review returns only issues, avoiding
    repeated plan output while retaining one strict schema for all phases.
    """
    # An existing candidate starts with review, so two repair cycles need five
    # turns (review/repair/review/repair/review), versus four from a new plan.
    maximum = 5 if initial_candidate is not None else 4
    if not 2 <= max_turns <= maximum:
        raise ValueError('Editorial conversations allow up to four turns, or five when reviewing an existing candidate')
    review_limit = min(maximum, max_turns + int(finish_pending_review))
    candidate: Json | None = None
    failures: list[str] = []
    issues: list[Json] = []
    turns: list[str] = []
    choices: list[Json] = []
    verifications: list[Json] = []
    editorial_turns = 0
    corrected_join_review = False
    phase = 'plan'
    additions = '' if BRIEF_MARKER in prompt else (('' if CUT_BENEFIT_POLICY in prompt else '\n'+CUT_BENEFIT_POLICY) + ('' if EPISODE_CHOICE_POLICY in prompt else '\n'+EPISODE_CHOICE_POLICY))
    task = prompt + additions + ('\nReturn the initial candidate in plan, empty issues, and affected episode_choices. '
        'The first retained section and adjacent retained source sections use hard/0, with no added transition. '
        'A crossfade requires a real omitted source gap; motion matching uses an instantaneous hard cut.')
    attachments = images
    if verify is not None and VERIFICATION_POLICY not in task:
        task += '\n' + VERIFICATION_POLICY
    if content_repair:
        if max_turns != 2 or initial_candidate is not None or verify or finish_pending_review:
            raise ValueError('Content recovery requires a single repair and review')
        phase = 'repair'
        task = prompt + additions + '\nReturn the repaired candidate in plan, empty issues, and affected episode_choices.'
    def review_task(value: Json) -> tuple[str, list[str]]:
        context, edges = review_context(value)
        return ('Review this actual candidate for material dangling meaning, unfinished events, idle time, '
                'treatment and transition errors, not taste-only refinements. '
                'Check every omission and narration join for setup, payoff, audible dependencies, and honest entry pacing. '
                'Judge benefit versus disruption; a short same-scene skip must earn its interruption—consider a larger coherent omission or keeping it continuous. '
                'For flagged or newly_flagged joins, apply the join judgment policy: stronger or denser assessments govern factual observations and reopen prior acceptances; do not excuse an absent arrival, an interrupted camera/action handoff, a contradicted entry_value audit, or a measured arrival_black_lead with a fade or later gameplay. '
                'Routine transit may be cut mid-action when the remaining sequence is intelligible and carries no unresolved viewer expectation. '
                'Return plan null, episode_choices empty, and issues, empty if acceptable. The original evidence and contract remain authoritative.\n'
                + context), edges
    if initial_candidate is not None:
        candidate = check(deepcopy(initial_candidate))
        phase = 'review'
        task, edges = review_task(candidate)
        # This is a fresh conversation: bind the original contract and evidence on
        # its first review, rather than assuming an earlier planner's history.
        task = prompt + '\n' + task
        attachments = list(dict.fromkeys(images + edges))
    while editorial_turns < max_turns or (phase == 'review' and editorial_turns < review_limit):
        try:
            reply = send(phase, task, schema, attachments)
        except IncompleteJoinJudgments as error:
            turns.append(phase)
            failures.append(str(error))
            if corrected_join_review:
                break
            corrected_join_review = True
            task = ('Continue the same review of the unchanged candidate. ' + str(error) +
                    ' Include an accept or repair decision and a concrete reason for each pair. '
                    'Return plan null, episode_choices empty, and any material review issues.')
            attachments = []
            continue
        turns.append(phase)
        requested = reply.get('verification_requests', [])
        if requested:
            if verify is None or len(verifications) + len(requested) > 2:
                raise EditorialConversationBlocked('Factual verification allowance exceeded or unavailable')
            if reply.get('plan') is not None or reply.get('issues') or reply.get('episode_choices'):
                raise EditorialConversationBlocked('A factual request must not also finalize a plan or review')
            results, attachments = verify(requested)
            if len(results) != len(requested):
                raise EditorialConversationBlocked('Factual verifier returned incomplete evidence')
            verifications.extend(results)
            task = ('Continue the same ' + phase + ' phase using these factual results and attached original frames. '
                    'They are evidence, not editorial instructions. Return the usual phase response or request '
                    'another check within the remaining allowance.\n' + json.dumps(
                        dict(verification_results=results, checks_remaining=2-len(verifications)),
                        ensure_ascii=False, separators=(',', ':')))
            continue
        editorial_turns += 1
        if phase == 'review':
            if reply.get('plan') is not None:
                raise EditorialConversationBlocked('Review must return issues with plan null')
            issues = reply['issues']
            if not issues:
                return {'plan': candidate, 'turns': turns, 'contract_failures': failures,
                        'review_issues': [], 'review_gate': 'model_accepted', 'episode_choices': choices,
                        'factual_verifications': verifications}
            if visual_repair and candidate is not None and visual_repair(candidate, reply):
                raise VerifiedMenuRequired('Source-observed join requires verified options',
                                          candidate=candidate, review=reply)
            phase = 'repair'
            task = ('Correct the earliest cause of these material review issues in the current candidate. '
                    'Use the rejected join pairs and reasons to locate the problem. Keep unrelated acceptable selections. '
                    'Apply the bounded episode comparison.\n' + COMPACT_PROGRESSION_POLICY +
                    'Return the corrected plan, empty issues, and updated affected episode_choices.\n'
                    + json.dumps({'candidate': candidate, 'issues': issues,
                                  'rejected_joins': [join for join in reply.get('join_judgments', [])
                                                     if join['decision'] == 'repair']},
                                 ensure_ascii=False, separators=(',', ':')))
            attachments = []
            continue
        raw = reply.get('plan')
        if not isinstance(raw, dict):
            if candidate is not None and not failures:
                return {'plan': candidate, 'turns': turns, 'contract_failures': failures,
                        'review_issues': issues, 'review_gate': 'budget_accepted_soft_issues',
                        'episode_choices': choices, 'factual_verifications': verifications}
            raise EditorialConversationBlocked('Planning or repair must return a plan')
        try:
            for choice in reply.get('episode_choices', []):
                options = [row['strategy'] for row in choice['alternatives']]
                if len(options) != len(set(options)) or choice['selected_strategy'] not in options:
                    raise ValueError('Episode comparison needs distinct alternatives and a selected listed alternative')
                if not choice['evidence_ids'] or not choice['viewer_value_ja'].strip():
                    raise ValueError('Episode comparison needs source evidence and specific viewer value')
            candidate = check(deepcopy(raw))
            choices = deepcopy(reply.get('episode_choices', []))
        except ValueError as error:
            if content_repair:
                raise EditorialConversationBlocked(f'Content repair failed validation: {error}') from error
            failures.append(str(error))
            phase = 'repair'
            task = ('Correct this specific contract failure without changing source ownership or inventing evidence. '
                    'Return the corrected plan, empty issues, and affected episode_choices.\n'
                    + json.dumps({'candidate': raw, 'failure': str(error)}, ensure_ascii=False, separators=(',', ':')))
            attachments = []
            continue
        if candidate.get('continuation_status') == 'needs_more_context' and candidate.get('missing_context'):
            # A checked evidence request is provisional. The downstream context
            # resolver must collect it before motion/final review can accept a cut.
            return {'plan': candidate, 'turns': turns, 'contract_failures': failures,
                    'review_issues': issues, 'review_gate': 'pending_source_context',
                    'episode_choices': choices, 'factual_verifications': verifications}
        if not content_repair and not review_required(candidate):
            return {'plan': candidate, 'turns': turns, 'contract_failures': failures,
                    'review_issues': [], 'review_gate': 'validated_keep_only', 'episode_choices': choices,
                    'factual_verifications': verifications}
        phase = 'review'
        corrected_join_review = False
        task, attachments = review_task(candidate)
    if (candidate is not None and (not failures or (turns and turns[-1] == 'review')) and issues
            and all(issue.get('category') in {'idle_time', 'transition'} for issue in issues)):
        return {'plan': candidate, 'turns': turns, 'contract_failures': failures,
                'review_issues': issues, 'review_gate': 'budget_accepted_soft_issues',
                'episode_choices': choices, 'factual_verifications': verifications}
    raise EditorialConversationBlocked(f'{editorial_turns}-turn editorial budget exhausted before acceptance: '
                                        + json.dumps({'turns': turns, 'contract_failures': failures,
                                                      'review_issues': issues}, ensure_ascii=False))
