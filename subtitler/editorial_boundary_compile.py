"""Bounded placement of an already selected omission, never selection by motion."""
from copy import deepcopy
from dataclasses import dataclass
import hashlib
import json
from typing import Any

from .editorial_cut_benefit import worthwhile
from .exo import time_to_frame
from .game_dialogue_evidence import assert_game_dialogue_boundary, cut_safe_dialogue_guards

Json = dict[str, Any]
Owner = tuple[int, Json, Json]
CROSS_OWNER_FADE_FRAMES = 30


@dataclass(frozen=True)
class ExportClip:
    section: Json
    first_source_frame: int
    last_source_frame: int
    first_output_frame: int
    last_output_frame: int


@dataclass(frozen=True)
class ExportJoin:
    left: ExportClip
    right: ExportClip
    owners: tuple[int, int]
    review_selection: str

    @property
    def edges(self) -> tuple[float, float]:
        return self.left.section['end_ms'], self.right.section['start_ms']

    @property
    def usable_fade_frames(self) -> int:
        return min(120, self.right.last_output_frame - self.right.first_output_frame + 1)

    @property
    def fade_output_range(self) -> tuple[int, int] | None:
        if self.right.section['transition'] not in ('crossfade', 'dip_to_black'):
            return None
        start = self.right.first_output_frame
        return start, start + self.right.section['duration_frames'] - 1

    def review_binding(self) -> Json:
        return dict(version=1, owners=list(self.owners), source_windows_ms=[
            [clip.section['start_ms'], clip.section['end_ms']] for clip in (self.left, self.right)],
            source_frames=[self.left.last_source_frame, self.right.first_source_frame],
            incoming_treatment=self.right.section['treatment'], reviewed_selection=self.review_selection)

    def witness(self) -> Json:
        return dict(
            self.review_binding(),
            transition=self.right.section['transition'],
            duration_frames=self.right.section['duration_frames'],
        )

    def witness_from_review(self, finding: Json) -> Json:
        transition = self.right.section['transition']
        if (finding.get('export_review') != self.review_binding()
                or (finding.get('out_ms'), finding.get('in_ms')) != self.edges
                or finding.get('suggestion') != transition
                or transition not in ('crossfade', 'dip_to_black')
                or finding.get('arrival_status') != 'present'
                or finding.get('approved_fade_frames') != self.right.section['duration_frames']):
            raise ValueError(f'Transition has no matching source review for owners {self.owners} at {self.edges}ms')
        return self.witness()


def project_export(owners: list[Owner], *, rate: int = 60) -> tuple[list[ExportClip], list[ExportJoin]]:
    """Project the paired EXO's one-based inclusive source and output frame grid."""
    from .editorial_assembled_join_review import selected_presentation
    from .editorial_context_recovery import request_identity
    from .editorial_local_plan import continuous_keep_sections
    from .narration_consolidation_markers import consolidation_reference_rows

    selected: list[tuple[int, Json, Json, Json | None]] = []
    source_sections = [row for _, plan, _ in owners for row in plan['sections']]
    for i, plan, packet in owners:
        audits = {a['start_id']: a for a in plan.get('entry_context_audits', [])}
        selected.extend((i, row, packet, audits.get(row.get('start_id'))) for row in plan['sections']
                        if row['treatment'] != 'remove')
    parents = [parent for _, _, packet in owners for parent in packet.get('narration_consolidations', [])]
    for parent in parents:
        start, end = parent['start_ms'], parent['end_ms']
        cursor = start
        for section in source_sections:
            if section['end_ms'] <= start or section['start_ms'] >= end:
                continue
            if section['start_ms'] != cursor:
                raise ValueError('Narration footage must have continuous planned source coverage')
            cursor = section['end_ms']
        if cursor != end:
            raise ValueError('Narration footage must end at an owned source boundary')
    rows = continuous_keep_sections([dict(row, narration_owner=str(i)) for i, row, _, _ in selected])
    rows = consolidation_reference_rows(rows, parents)
    clips: list[ExportClip] = []
    joins: list[ExportJoin] = []
    selection: list[Json] = []
    previous_owner = 0
    child = 0
    cursor = 1
    for row in rows:
        first, after = (time_to_frame(row[key] / 1000, rate) for key in ('start_ms', 'end_ms'))
        if after <= first:
            raise ValueError(f"Retained export window contains no frames at {row['start_ms']}ms")
        clip = ExportClip(row, first, after - 1, cursor, cursor + after - first - 1)
        first_owner = selected[child][0]
        members: list[Json] = []
        while child < len(selected) and selected[child][1]['start_ms'] < row['end_ms']:
            owner, original, packet, audit = selected[child]
            # Entry styling can be applied mechanically after reviewing the source
            # selection. The witness separately binds the resulting fade duration.
            presentation = {k: v for k, v in selected_presentation(original).items()
                            if k not in ('transition', 'duration_frames')}
            members.append(dict(owner=owner, source=packet['source_id'], scope=packet['scope_ms'],
                                selection=presentation, entry_audit=audit))
            child += 1
        start = row['start_ms']
        gap = bool(clips and clips[-1].section['end_ms'] != start)
        if gap:
            join = ExportJoin(clips[-1], clip, (previous_owner, first_owner),
                              request_identity(dict(rate=rate, left=selection, right=members,
                                                    treatment=row['treatment'])))
            joins.append(join)
        transition, frames = row.get('transition', 'hard'), row.get('duration_frames', 0)
        if transition in ('crossfade', 'dip_to_black'):
            if not gap or type(frames) is not int or not 1 <= frames <= joins[-1].usable_fade_frames:
                raise ValueError(f'Transition at {start}ms has no exportable splice or exceeds incoming frames')
        elif transition != 'hard' or frames != 0:
            raise ValueError(f'Invalid incoming export presentation at {start}ms')
        clips.append(clip)
        previous_owner = selected[child - 1][0]
        selection = members
        cursor = clip.last_output_frame + 1
    return clips, joins


def assert_export_fade_witness(join: ExportJoin, packet: Json) -> None:
    if packet.get('incoming_export_fade') != join.witness():
        raise ValueError(f'Missing or stale export fade witness for owners {join.owners} at {join.edges}ms')


def assert_export_fades(owners: list[Owner], joins: list[ExportJoin]) -> None:
    packets = {i: packet for i, _, packet in owners}
    for join in joins:
        if join.owners[0] != join.owners[1] and join.right.section['transition'] in ('crossfade', 'dip_to_black'):
            assert_export_fade_witness(join, packets[join.owners[1]])


def joins(plan: Json) -> list[tuple[Json, Json]]:
    retained = [s for s in plan['sections'] if s['treatment'] != 'remove']
    return [(a, b) for a, b in zip(retained, retained[1:]) if a['end_ms'] != b['start_ms']]


def clear_join(finding: Json) -> bool:
    return (finding.get('departure_phase') in ('resolved_beat', 'before_action', 'routine_transit')
            and finding.get('arrival_status') == 'present'
            and finding.get('suggestion') in ('hard', 'crossfade', 'dip_to_black'))


def departure_failed(finding: Json) -> bool:
    return (finding.get('departure_phase') in ('interrupted_action', 'uncertain')
            and finding.get('arrival_status') == 'present')


def with_discovered_options(initial: list[Json], discovered: list[Json]) -> list[Json]:
    """A search supplies alternatives; it cannot erase a failed original check.

    Conflicting perception of the original endpoint is not automatic clearance.
    An adjusted endpoint needs source certification or confirmation by the caller.
    """
    lookup={(f['out_ms'],f['in_ms']):f for f in discovered}
    return [dict(f,boundary_options=lookup[(f['out_ms'],f['in_ms'])]['boundary_options'])
            if (f['out_ms'],f['in_ms']) in lookup else f for f in initial]


def compile_departures(plan: Json, packet: Json, findings: list[Json], *, maximum_ms: int = 3000
                       ) -> tuple[Json, list[Json], list[Json]]:
    """Choose the nearest evidenced, meaning-preserving endpoint within three seconds.

    The caller must certify the compiled joins from source evidence. Unknown never authorizes
    an adjustment. Only a keep/remove/keep gap is eligible; arrival and selection
    treatments remain fixed. Story guards and selected semantic evidence cannot be
    crossed; optional dialogue can move between kept and omitted footage as a whole.
    """
    output = deepcopy(plan)
    lookup = {(f['out_ms'], f['in_ms']): f for f in findings}
    rate = packet.get('export_rate', 60)
    boundaries = {b['id']: b['source_ms'] for b in packet['boundaries']}
    evidence = {e['id']: e for e in packet.get('evidence', [])}
    guards: list[Json] = sum((packet.get(k, []) for k in ('voice_cut_envelopes', 'protected_audio',
        'protected_game_dialogue', 'protected_visual_transitions', 'semantic_speech')), [])
    dialogue = cut_safe_dialogue_guards(packet)
    changes, unresolved = [], []
    for left, right in joins(output):
        key = (left['end_ms'], right['start_ms'])
        finding = lookup.get(key)
        if finding is None:
            unresolved.append(dict(out_ms=key[0], in_ms=key[1], reason='missing_assessment'))
            continue
        if clear_join(finding):
            continue
        gap = [s for s in output['sections'] if s['start_ms'] == key[0] and s['end_ms'] == key[1]
               and s['treatment'] == 'remove']
        eligible = []
        if (len(gap) == 1 and left['treatment'] == right['treatment'] == 'keep'
                and departure_failed(finding)):
            current_frame = time_to_frame(key[0] / 1000, rate)
            for option in finding.get('boundary_options', []):
                t = boundaries.get(option['boundary_id'])
                if (t is None or t != option.get('source_ms')
                        or time_to_frame(t / 1000, rate) == current_frame
                        or abs(t-key[0]) > maximum_ms or not left['start_ms'] < t < right['start_ms']
                        or right['start_ms']-t < (key[1]-key[0])/2
                        or option.get('phase') not in ('resolved_beat', 'before_action')
                        or option.get('selection_effect') != 'timing_only'):
                    continue
                try:
                    assert_game_dialogue_boundary(t, dialogue)
                except ValueError:
                    continue
                lo, hi = sorted((t, key[0]))
                if any(g['start_ms'] < hi and g['end_ms'] > lo for g in guards):
                    continue
                # Do not silently remove a selected fact or the cited outcome of
                # a retained story unit while shortening its section, and do not
                # expose an omitted unit's setup/outcome while extending it.
                refs = set(left.get('evidence_ids', []))
                refs.update(ref for row in plan.get('unit_ledger', [])
                            if row.get('selection') == 'keep_setup_and_outcome'
                            for ref in row.get('setup_ids', [])+row.get('outcome_ids', []))
                if t < key[0] and any(evidence[r]['start_ms'] < hi and evidence[r]['end_ms'] > lo
                                     for r in refs if r in evidence):
                    continue
                omitted_refs: set[str] = set()
                for row in plan.get('unit_ledger', []):
                    if row.get('selection') == 'omit_setup_and_outcome':
                        omitted_refs.update(row.get('setup_ids', []) + row.get('outcome_ids', []))
                    elif row.get('selection') == 'outcome_only':
                        omitted_refs.update(row.get('setup_ids', []))
                if t > key[0] and any(evidence[r]['start_ms'] < hi and evidence[r]['end_ms'] > lo
                                     for r in omitted_refs if r in evidence):
                    continue
                eligible.append(option)
        if not eligible:
            unresolved.append(dict(out_ms=key[0], in_ms=key[1], reason='editorial_tradeoff_or_unknown'))
            continue
        option = min(eligible, key=lambda o: (abs(o['source_ms']-key[0]), o['source_ms']))
        t = option['source_ms']
        original_left,original_gap=deepcopy(left),deepcopy(gap[0])
        left.update(end_id=option['boundary_id'], end_ms=t)
        gap[0].update(start_id=option['boundary_id'], start_ms=t)
        if 'evidence_ids' in left and 'evidence_ids' in gap[0]:
            from .editorial_local_plan import evidence_owned
            rebound: list[list[str]] = [[], []]
            pair=[left,gap[0]]
            for index,original in enumerate([original_left,original_gap]):
                for identity in original['evidence_ids']:
                    ref=evidence.get(identity)
                    if ref is None or evidence_owned(ref,pair[index]['start_ms'],pair[index]['end_ms'],packet.get('export_rate',60)):
                        rebound[index].append(identity)
                    elif evidence_owned(ref,pair[1-index]['start_ms'],pair[1-index]['end_ms'],packet.get('export_rate',60)):
                        rebound[1-index].append(identity)
            if not all(rebound):
                left.clear()
                left.update(original_left)
                gap[0].clear()
                gap[0].update(original_gap)
                unresolved.append(dict(out_ms=key[0],in_ms=key[1],reason='citation_rebinding_needs_editor'))
                continue
            left['evidence_ids']=list(dict.fromkeys(rebound[0]))
            gap[0]['evidence_ids']=list(dict.fromkeys(rebound[1]))
        changes.append(dict(out_ms=key[0], in_ms=key[1], new_out_ms=t,
                            boundary_id=option['boundary_id'], evidence=option))
    return output, changes, unresolved


def certified_findings(plan: Json, packet: Json, initial: list[Json], changes: list[Json]
                       ) -> list[Json] | None:
    """Reuse exact discovery proofs; otherwise request normal confirmation.

    Every changed join needs its own source/scope, retained-window, endpoint and
    phase match. Partial coverage never certifies a different or later edit.
    Unchanged joins retain the original check rather than discovery's relabeling.
    """
    old = {(f['out_ms'], f['in_ms']): f for f in initial}
    edits = {(c['new_out_ms'], c['in_ms']): c for c in changes}
    findings = []
    for left, right in joins(plan):
        key = (left['end_ms'], right['start_ms'])
        change = edits.get(key)
        if change is None:
            finding = old.get(key)
            if finding is None or not clear_join(finding):
                return None
        else:
            option = change['evidence']
            proof = option.get('endpoint_certification', {})
            finding = proof.get('finding', {})
            expected_sections = [dict(start_ms=left['start_ms'], end_ms=change['out_ms']),
                                 dict(start_ms=right['start_ms'], end_ms=right['end_ms'])]
            if (proof.get('version') != 2 or proof.get('source_id') != packet['source_id']
                    or (key[0] > change['out_ms'] and not worthwhile(finding))
                    or proof.get('scope_ms') != packet['scope_ms']
                    or proof.get('original_out_ms') != change['out_ms']
                    or proof.get('retained_sections') != expected_sections
                    or proof.get('boundary_id') != left['end_id']
                    or proof.get('out_ms') != key[0] or proof.get('in_ms') != key[1]
                    or option.get('source_ms') != key[0]
                    or option.get('selection_effect') != 'timing_only'
                    or proof.get('evidence_frame_ids') != option.get('evidence_frame_ids')
                    or not proof.get('evidence_frame_ids')
                    or finding.get('out_ms') != key[0] or finding.get('in_ms') != key[1]
                    or finding.get('departure_phase') != option.get('phase')
                    or not clear_join(finding)):
                return None
        findings.append(deepcopy(finding))
    if set(edits) - {(left['end_ms'], right['start_ms']) for left, right in joins(plan)}:
        return None
    return findings


def context_clear(report: Json) -> bool:
    return all(row.get('context_checks') and
               all(v == 'no_defect_detected' for v in row['context_checks'].values())
               for row in report['findings'])


JOIN_CERTIFICATE_VERSION = 5


def join_presentation(packet: Json, left: Json, right: Json, *, entry_audit: Json | None = None) -> str:
    fields = ('start_ms', 'end_ms', 'treatment', 'transition', 'duration_frames',
              'relation', 'end_placement')
    sides = [{key: row.get(key) for key in fields} for row in (left, right)]
    # The departure's incoming style belongs to its preceding join.
    sides[0].pop('transition')
    sides[0].pop('duration_frames')
    edges = (left['end_ms'], right['start_ms'])
    def near(start: int, end: int) -> bool:
        return any(start <= t+6000 and end >= t-12000 for t in edges)

    evidence = {
        field: [row for row in packet.get(field, []) if near(row['start_ms'], row['end_ms'])]
        for field in ('protected_audio', 'voice_cut_envelopes', 'semantic_speech',
                      'protected_game_dialogue', 'protected_visual_transitions')
    }
    optional = [row for row in packet.get('optional_game_dialogue', [])
                if near(row['start_ms'], row['end_ms'])]
    if optional:
        evidence['optional_game_dialogue'] = optional
    for field, rows in (
            ('frames', packet.get('frames', [])),
            ('boundaries', packet.get('boundaries', [])),
            ('gameplay_audio_cues', packet.get('gameplay_audio_cues', {}).get('candidates', []))):
        evidence[field] = [row for row in rows if near(row['source_ms'], row['source_ms'])]
    value = dict(version=JOIN_CERTIFICATE_VERSION, source=packet['source_id'], scope=packet['scope_ms'],
                 rate=packet.get('export_rate', 60), sides=sides, evidence=evidence)
    if entry_audit is not None:
        value['entry_audit'] = entry_audit
    return hashlib.sha256(json.dumps(value, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


def current_join_certificates(packet: Json, plan: Json) -> list[str]:
    audits = {a['start_id']: a for a in plan.get('entry_context_audits', [])}
    return [join_presentation(packet, left, right, entry_audit=audits.get(right.get('start_id')))
            for left, right in joins(plan)]


def stamp_joins(packet: Json, plan: Json, *, ready: bool) -> None:
    packet['automatic_boundary_verification'] = dict(
        version=JOIN_CERTIFICATE_VERSION, source_id=packet['source_id'], scope_ms=packet['scope_ms'],
        status='verified' if ready else 'pending', certificates=current_join_certificates(packet,plan))


def assert_current_joins(packet: Json, plan: Json, *, required: bool = False,
                         discard_removed: bool = False) -> None:
    stamp=packet.get('automatic_boundary_verification')
    if stamp is None and not required:
        return  # Independent components can enforce their own review contract.
    if (not stamp or stamp.get('version') != JOIN_CERTIFICATE_VERSION or stamp['status']!='verified'
            or stamp['source_id']!=packet['source_id'] or stamp['scope_ms']!=packet['scope_ms']):
        raise ValueError('Selected joins changed after automatic boundary verification')
    current = current_join_certificates(packet,plan)
    issued = stamp['certificates']
    if current == issued:
        return
    if discard_removed and current == [value for value in issued if value in current]:
        # A removed join needs no new check. Store only the surviving proofs,
        # so a later edit cannot resurrect a certificate for a removed join.
        stamp['certificates'] = current
        return
    raise ValueError('Selected joins changed after automatic boundary verification')


def gap_span(plan: Json, pair: tuple[float, float]) -> tuple[int, int]:
    """Return (left_idx, right_idx) around one contiguous internal remove span."""
    sections = plan['sections']
    for i, left in enumerate(sections):
        if left['treatment'] != 'keep' or left['end_ms'] != pair[0]:
            continue
        j = i + 1
        while j < len(sections) and sections[j]['treatment'] == 'remove':
            j += 1
        if j > i + 1 and j < len(sections):
            right = sections[j]
            if (right['treatment'] == 'keep' and right['start_ms'] == pair[1]
                    and sections[i + 1]['start_ms'] == pair[0]
                    and sections[j - 1]['end_ms'] == pair[1]):
                return i, j
    raise ValueError('Recovery target must identify one internal keep/remove/keep omission')


def gap_index(plan: Json, pair: tuple[float, float]) -> int:
    sections = plan['sections']
    for i, (left, gap, right) in enumerate(zip(sections, sections[1:], sections[2:])):
        if ([left['treatment'], gap['treatment'], right['treatment']] == ['keep', 'remove', 'keep']
                and (left['end_ms'], right['start_ms']) == pair
                and pair == (gap['start_ms'], gap['end_ms'])):
            return i
    raise ValueError('Recovery target must identify one internal keep/remove/keep omission')


def restore_gap(plan: Json, packet: Json, pair: tuple[float, float]) -> Json:
    from .editorial_unit_ledger import validate_unit_ledger
    result = deepcopy(plan)
    if any(s['start_ms'] < pair[1] and pair[0] < s['end_ms'] for s in packet.get('retry_omissions', [])):
        raise ValueError('Cannot restore a fixed retry omission')
    i, j = gap_span(result, pair)
    left = result['sections'][i]
    gaps = result['sections'][i+1:j]
    right = result['sections'][j]
    left.update(end_id=right['end_id'], end_ms=right['end_ms'],
                reason='動作と発話の連続性を保つため、この区間を元映像・原音で通して残す。',
                evidence_ids=list(dict.fromkeys(
                    left['evidence_ids'] + [eid for g in gaps for eid in g['evidence_ids']] + right['evidence_ids']
                )))
    if 'end_placement' in right:
        left['end_placement'] = right['end_placement']
    else:
        left.pop('end_placement', None)
    del result['sections'][i+1:j+1]
    result['entry_context_audits'] = [a for a in result['entry_context_audits'] if a['start_id'] != right['start_id']]
    for unit in result['unit_ledger']:
        try:
            validate_unit_ledger([unit], result['sections'], packet['evidence'])
        except ValueError:
            for selection in ('keep_setup_and_outcome', 'unresolved_uncut', 'outcome_only'):
                unit['selection'] = selection
                try:
                    validate_unit_ledger([unit], result['sections'], packet['evidence'])
                except ValueError:
                    continue
                unit['meaning_ja'] = '動作を中断しないよう原音区間を復元し、選択した根拠に合わせる。'
                break
            else:
                raise ValueError(f"Restored gap cannot represent ledger unit {unit['id']}")
    return result
