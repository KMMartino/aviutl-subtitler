"""Prefer worthwhile omissions and expose supported local guard-edge candidates."""
from copy import deepcopy
import math
from typing import Any

from .game_dialogue_evidence import assert_game_dialogue_boundary, cut_safe_dialogue_guards

CUT_BENEFIT_POLICY = """Judge every proposed omission against keeping the passage uninterrupted.
A cut must improve the viewing experience, not merely save a few seconds. For a short same-scene
skip, weigh the removed drag against the perceptual interruption and lost motion/context.
Prefer one larger well-bounded omission of disposable material over several small disruptions.
Extend an omission through adjacent low-value material when meaningful setup/payoff and speech
survive; otherwise leave a low-benefit passage continuous. No fixed minimum duration or cut quota.
The relation label scene_change describes an intended editorial jump, not proof of a clean join.
A small position change within the same scene is not a scene change merely because time was skipped.
Choose endpoints and transition together: a clear scene/time jump, punctual event or genuinely
compatible instantaneous motion can use a hard cut; imperfectly similar same-scene states may
benefit from a crossfade with readable handles. A fade does not repair lost meaning or justify a
pointless omission. Routine movement may be cut mid-action, but the actual join must still be legible.
Judge departures and arrivals differently. Leave on a conclusion, or a purposeful setup whose
payoff survives across the cut. Arrive at something that promptly draws attention: useful speech,
an action/strike, a meaningful gameplay sound, or another readable event. An empty arrival can
leave the viewer hanging even when the scenes differ. A fade softens a transition but cannot
supply an absent attention anchor. Compare an earlier/later arrival or a larger coherent omission.
A physical combat-object pickup can set up its use: either omit the setup before it starts or
retain a worthwhile resolution. Distinguish this from a passive inventory/reward notification.
Closing a menu/tutorial display is not itself a required payoff once the retained spoken thought
is complete; do not restore disposable UI demonstrations merely to show the screen closing.
When omitting its explanation, also consider its visual opening: avoid leaving an unacknowledged
flash of a newly opened display. Choose a supported earlier endpoint before it appears, or retain
enough to give the display a purpose. Explanation inside the omitted source is not viewer context.
Within combat, prefer a nearby resolved action beat: impact and reaction, recovery, or a lull before
the next wind-up. Compare finishing the current action with leaving before it starts; an ordinary
attack is not an exemption. This need not retain the whole encounter. Use local motion findings
to place the boundary; a sound peak alone does not establish follow-through or a completed action.
"""

FINAL_BENEFIT_POLICY = (
    'Compare this exact final omission against continuous playback. Judge the remaining saving, '
    'lost buildup/payoff, arrival readability and transition together. A clean short hard motion_match '
    'across locations can be worthwhile. No minimum saving. Return worthwhile, prefer_continuous, '
    'or needs_editor if unresolved, with a concrete reason for the comparison.'
)


def worthwhile(finding: dict[str, Any]) -> bool:
    comparison = finding.get('cut_benefit')
    if not isinstance(comparison, dict) or comparison.get('decision') != 'worthwhile':
        return False
    reason = comparison.get('reason_ja')
    return isinstance(reason, str) and bool(reason.strip())


JOIN_JUDGMENT_POLICY = (
    'In review, supply one join_judgments item per localized_join_findings entry, using its exact '
    'out_ms/in_ms, decision accept or repair, and a concrete viewer-relevant reason. Otherwise '
    'join_judgments is empty. Separate factual observations (visual_relation, departure_phase, '
    'arrival_status, arrival_black_lead) from advisory endpoint alternatives. Treat observations '
    'as authoritative unless an attached source frame contradicts them; suggested endpoints remain '
    'advisory. For a repair, use suggested_out_boundary_id or suggested_in_boundary_id only for '
    'source-owned choices from the packet; return null for sides without a proposed change. '
    'For each flagged join, state: (1) what the viewer is tracking at the last retained '
    'outgoing frame and what resolves or carries it—active cutscene/camera-handoff moves and '
    'interrupted attacks are unresolved departures, and "no strike was cut" is not closure; '
    '(2) which contract entry purpose (punctual_event, essential_establishing, active_buildup, or '
    'motion_continuity) the arrival actually satisfies, with source-timed evidence. Never accept '
    'a splice after conceding its entry_value audit is wrong unless a different valid contract '
    'purpose is evidenced; "combat is readable", "action follows", or a crossfade never supplies '
    'an absent arrival anchor. Distinguish an endorsed native-black departure from a loading-screen '
    'arrival: an arrival_black_lead (authority: deterministic_measurement) requires repair using '
    'the recovery time or supplied legal boundary IDs, never a fade or later-gameplay excuse; '
    'when arrival_black_placement already trimmed a measured dark lead, do not move that arrival '
    'back into [original_start_ms, first_non_black_ms). Leave joins already certified clean '
    '(hard/crossfade with arrival_status=present and no arrival_black_lead) undisturbed unless '
    'a material semantic or selection defect requires changing them. '
    'When prior_same_join_findings conflicts with the current finding at unchanged endpoints, the '
    'stronger or denser assessment (assessment_model, motion_sampling_ms) governs factual '
    'observations and reopens a prior acceptance. Routine transit and already-acknowledged menus '
    'need not finish, but newly flashed unacknowledged displays and meaningful pickup/use setups '
    'do. When arrival_status is already present with no arrival_black_lead, do not reject the '
    'arrival merely for lacking a denser onset sample. For a low-benefit short skip, prefer '
    'keeping the passage continuous over forcing an abrupt jump; weigh the final cut_benefit against '
    'continuous playback after any timing repair; for a substantial worthwhile '
    'omission (such as tens of seconds of menus, waiting, or routine travel), preserve the '
    'omission by repairing its departure or arrival boundary rather than abandoning the cut. '
    'Source ownership and speech safety remain mandatory.'
)


def join_judgment_schema() -> dict[str, Any]:
    properties = dict(
        out_ms=dict(type='integer'), in_ms=dict(type='integer'),
        decision=dict(type='string', enum=['accept', 'repair']), reason_ja=dict(type='string'),
        suggested_out_boundary_id=dict(anyOf=[dict(type='string'), dict(type='null')]),
        suggested_in_boundary_id=dict(anyOf=[dict(type='string'), dict(type='null')]))
    return dict(type='object', properties=properties, required=list(properties), additionalProperties=False)


def refinement_points(packet: dict[str, Any], *, maximum: int = 8) -> list[int]:
    """Offer acoustic/guard endpoints when sparse frame choices add an avoidable tail."""
    a, b = packet['scope_ms']
    rate = packet.get('export_rate', 60)
    known = {r['source_ms'] for r in packet['boundaries']}
    guards = packet.get('protected_visual_transitions', [])
    dialogue = cut_safe_dialogue_guards(packet)
    voices = packet.get('voice_cut_envelopes', packet.get('protected_audio', []))
    candidates = [v['end_ms'] for v in voices] + [g['end_ms'] for g in guards + packet.get('protected_game_dialogue', [])]
    output = []
    for value in sorted(set(candidates)):
        t = math.ceil(math.ceil(value * rate / 1000) * 1000 / rate)
        if not a < t < b or t in known:
            continue
        if any(row['start_ms'] < t < row['end_ms'] for row in voices + guards):
            continue
        try:
            assert_game_dialogue_boundary(t, dialogue)
        except ValueError:
            continue
        if min(abs(x-t) for x in known) < 250:
            continue
        output.append(t)
    return output[:maximum]


def compile_join_transitions(plan: dict[str, Any], findings: list[dict[str, Any]], *,
                             fade_frames: int = 30) -> dict[str, Any]:
    """Compile an analyzer-selected fade or dip-to-black; preserve timing and true motion matches."""
    output = deepcopy(plan)
    lookup = {(f['out_ms'], f['in_ms']): f for f in findings}
    retained = [s for s in output['sections'] if s['treatment'] != 'remove']
    for left, right in zip(retained, retained[1:]):
        if left['end_ms'] == right['start_ms']:
            continue
        finding = lookup.get((left['end_ms'], right['start_ms']))
        if not finding or right['transition'] != 'hard':
            continue
        suggestion = finding['suggestion']
        if suggestion not in ('crossfade', 'dip_to_black'):
            continue
        # Preserve certified hard motion_match cuts unless Luna explicitly found a near-miss mismatch.
        if right['relation'] == 'motion_match':
            if suggestion != 'crossfade' or finding.get('visual_relation') != 'same_scene_mismatch':
                continue
            right['relation'] = 'after_cut'
        # Native EXO transition runs on incoming media; leave readable source handles.
        available = int((right['end_ms']-right['start_ms']) * 60 / 1000)
        if available > fade_frames + 1:
            right['transition'] = suggestion
            right['duration_frames'] = fade_frames
    return output


def join_review_issues(plan: dict[str, Any], findings: list[dict[str, Any]]) -> list[dict[str, str]]:
    """Expose localized concerns for editorial judgment, not as automatic vetoes."""
    retained = [s for s in plan['sections'] if s['treatment'] != 'remove']
    incoming = {(left['end_ms'],right['start_ms']): right for left,right in zip(retained,retained[1:])}
    issues = []
    for f in findings:
        right = incoming.get((f['out_ms'],f['in_ms']))
        if right and f['suggestion'] == 'reconsider_endpoints':
            issues.append(dict(category='transition',description_ja=f"{f['out_ms']}〜{f['in_ms']}msの接続：{f['motion_ja']} {f['reason_ja']} 接続点または適切なトランジションを再検討する。意味が保たれる大きな省略も比較する。"))
    return issues


class IncompleteJoinJudgments(ValueError):
    """A review omitted, duplicated, or changed the identity of an assessed join."""


def adjudicate_join_findings(
    findings: list[dict[str, Any]],
    judgments: list[dict[str, Any]],
    *,
    plan: dict[str, Any] | None = None,
) -> list[dict[str, str]]:
    """Require a reasoned editorial decision for every source-owned local finding."""
    # The review schema uses whole milliseconds. The plan retains exact frame timing.
    by_pair = {(round(f['out_ms']), round(f['in_ms'])): f for f in findings}
    expected = set(by_pair)
    received = [(j['out_ms'], j['in_ms']) for j in judgments]
    if len(received) != len(set(received)) or set(received) != expected:
        raise IncompleteJoinJudgments(f'Return one join_judgments entry for each (out_ms, in_ms) pair: {sorted(expected)}.')
    entry_modes: dict[tuple[int, int], str] = {}
    if plan is not None:
        audits = {a['start_id']: a.get('entry_value', {}).get('mode', '') for a in plan.get('entry_context_audits', [])}
        retained = [s for s in plan.get('sections', []) if s.get('treatment') != 'remove']
        for left, right in zip(retained, retained[1:]):
            if left['end_ms'] != right['start_ms']:
                entry_modes[(round(left['end_ms']), round(right['start_ms']))] = audits.get(right.get('start_id', ''), '')
    issues = []
    for judgment in judgments:
        if judgment['decision'] not in ('accept', 'repair') or not judgment['reason_ja'].strip():
            raise ValueError('Join judgment requires a decision and viewer-relevant reason')
        pair = (judgment['out_ms'], judgment['in_ms'])
        finding = by_pair[pair]
        if judgment['decision'] == 'repair':
            issues.append(dict(category='transition', description_ja=
                f"{judgment['out_ms']}〜{judgment['in_ms']}ms：{judgment['reason_ja']}"))
            continue
        black_lead = finding.get('arrival_black_lead')
        if black_lead:
            candidates = ', '.join(black_lead.get('suggested_boundary_ids', []))
            hint = f"近傍の合法境界候補（{candidates}）" if candidates else f"初回非暗転（{round(black_lead['first_non_black_ms'])}ms付近）"
            issues.append(dict(
                category='transition',
                description_ja=(
                    f"{judgment['out_ms']}〜{judgment['in_ms']}ms：機械測定で到着直後に約"
                    f"{black_lead['dark_lead_ms'] / 1000:.2f}秒の暗転/ロード画面（音声・台詞保護なし）を検出。"
                    f"{hint}へ到着点を修正するか、不要な省略を見直す。"
                ),
            ))
            continue
        if (finding.get('visual_relation') == 'same_scene_mismatch'
                and entry_modes.get(pair) == 'motion_continuity'):
            issues.append(dict(
                category='transition',
                description_ja=(
                    f"{judgment['out_ms']}〜{judgment['in_ms']}ms：entry_valueがmotion_continuityのまま"
                    "same_scene_mismatchと矛盾している。"
                    "接続点を修正するか、別の成立する入口目的へ監査を修正するか、低利益な小省略をやめて連続保持する。"
                ),
            ))
    return issues
