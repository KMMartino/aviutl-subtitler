"""Frame placement for an editorially selected native-black departure."""

from copy import deepcopy
import math
from typing import Any, Callable

from .exo import time_to_frame


def is_dark_frame(metric: dict[str, Any]) -> bool:
    return bool(metric['rgb_mean'] <= 5 and metric['rgb_p99'] <= 8)


def retry_black_plateaus(metrics: list[dict[str, Any]], rate: int) -> list[tuple[float, float]]:
    """Locate bounded native black runs, bracketed by visible frames."""
    frames = [m['source_frame'] for m in metrics]
    if frames and frames != list(range(frames[0], frames[0] + len(frames))):
        raise ValueError('Retry transition requires consecutive native frames')
    runs = []
    first = None
    for i, metric in enumerate(metrics):
        if is_dark_frame(metric):
            if first is None:
                first = i
        elif first is not None:
            if first > 0 and i - first >= 3:
                runs.append((_native_boundary(frames[first], rate), _native_boundary(frames[i], rate)))
            first = None
    return runs


def analyze_arrival_black_lead(
    metrics: list[dict[str, Any]],
    start_ms: float,
    end_ms: float,
    rate: int,
    *,
    min_dark_ms: int = 1000,
    guards: list[dict[str, Any]] | tuple[dict[str, Any], ...] = (),
    boundaries: list[dict[str, Any]] | tuple[dict[str, Any], ...] = (),
) -> dict[str, Any] | None:
    """Detect a sustained black/loading lead-in starting at an incoming cut edge."""
    if not metrics:
        return None
    frames = [m['source_frame'] for m in metrics]
    if frames != list(range(frames[0], frames[0] + len(frames))):
        raise ValueError('Arrival black check requires consecutive native frames')
    expected_first = max(time_to_frame(start_ms / 1000, rate) - 1, 0)
    if frames[0] != expected_first:
        raise ValueError('Arrival black check must begin at the first retained frame')
    if not is_dark_frame(metrics[0]):
        return None
    first_non_dark = next((i for i, m in enumerate(metrics) if not is_dark_frame(m)), None)
    if first_non_dark is None:
        return None
    dark_lead_ms = round(first_non_dark * 1000 / rate, 3)
    if dark_lead_ms < min_dark_ms:
        return None
    first_non_dark_frame = metrics[first_non_dark]['source_frame']
    first_non_black_ms = round(first_non_dark_frame * 1000 / rate, 3)
    if any(g['start_ms'] < first_non_black_ms and g['end_ms'] > start_ms for g in guards):
        return None
    nearby = sorted(
        (b for b in boundaries if first_non_black_ms <= b['source_ms'] <= min(end_ms, first_non_black_ms + 2000)),
        key=lambda b: (b['source_ms'], b['id']),
    )
    return dict(
        authority='deterministic_measurement',
        start_ms=start_ms,
        end_ms=end_ms,
        first_frame=frames[0],
        first_non_dark_frame=first_non_dark_frame,
        dark_frames=first_non_dark,
        dark_lead_ms=dark_lead_ms,
        first_non_black_ms=first_non_black_ms,
        suggested_boundary_ids=[b['id'] for b in nearby[:3]],
    )


def apply_arrival_black_findings(
    plan: dict[str, Any],
    packet: dict[str, Any],
    findings: list[dict[str, Any]],
    measure: Callable[[float, float, int], list[dict[str, Any]] | None] | None,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Overlay deterministic arrival black-lead detections onto actual join findings."""
    from .editorial_boundary_compile import joins

    updated_list = deepcopy(findings)
    if measure is None or not updated_list:
        return updated_list, []
    rate = packet.get('export_rate', 60)
    guards = [
        g
        for key in ('protected_audio', 'voice_cut_envelopes', 'protected_game_dialogue')
        for g in packet.get(key, [])
    ]
    boundaries = packet.get('boundaries', [])
    by_key = {(f['out_ms'], f['in_ms']): f for f in updated_list}
    reports: list[dict[str, Any]] = []
    for left, right in joins(plan):
        key = (left['end_ms'], right['start_ms'])
        finding = by_key.get(key)
        if finding is None:
            continue
        metrics = measure(right['start_ms'], right['end_ms'], rate)
        if not metrics:
            continue
        lead = analyze_arrival_black_lead(
            metrics,
            right['start_ms'],
            right['end_ms'],
            rate,
            guards=guards,
            boundaries=boundaries,
        )
        if lead is None:
            continue
        reports.append(dict(out_ms=key[0], in_ms=key[1], **lead))
        already_same = finding.get('arrival_black_lead') == lead
        if 'model_arrival_status' not in finding:
            finding['model_arrival_status'] = finding.get('arrival_status')
        if 'model_suggestion' not in finding:
            finding['model_suggestion'] = finding.get('suggestion')
        finding['arrival_status'] = 'absent'
        finding['suggestion'] = 'reconsider_endpoints'
        finding['arrival_black_lead'] = lead
        if not already_same:
            note = (
                f" 機械測定：到着{round(right['start_ms'])}msから約{lead['dark_lead_ms'] / 1000:.2f}秒間は"
                f"中央領域が暗転/ロード画面（初回非暗転は{round(lead['first_non_black_ms'])}ms付近）。"
            )
            if lead['suggested_boundary_ids']:
                note += '近傍の合法境界候補：' + ', '.join(lead['suggested_boundary_ids']) + '。'
            finding['arrival_ja'] = (finding.get('arrival_ja') or '') + note
            finding['reason_ja'] = (finding.get('reason_ja') or '') + note
    return updated_list, reports


def darkest_endpoint(metrics: list[dict[str, Any]], end_ms: float, rate: int) -> dict[str, Any] | None:
    """Return the exclusive boundary AFTER the darkest retained source frame."""
    if not metrics:
        return None
    frames = [m['source_frame'] for m in metrics]
    if frames != list(range(frames[0], frames[0] + len(frames))):
        raise ValueError('Black placement requires consecutive native frames')
    original_end_frame = int(end_ms / 1000 * rate)
    darkest = min(metrics, key=lambda m: (m['rgb_mean'], abs(m['source_frame'] + 1 - original_end_frame)))
    if darkest['rgb_mean'] > 5 or darkest['rgb_p99'] > 8:
        return None
    end_frame = darkest['source_frame'] + 1
    return dict(darkest, end_ms=_native_boundary(end_frame, rate))


def _native_boundary(frame: int, rate: int) -> float:
    endpoint = frame * 1000 / rate
    # The EXO writer floors seconds*fps. Avoid losing one native frame through
    # floating-point division at otherwise exact frame-grid endpoints.
    while int(endpoint / 1000 * rate) < frame:
        endpoint = math.nextafter(endpoint, math.inf)
    return endpoint


def refine_arrival_black(
    packet: dict[str, Any],
    plan: dict[str, Any],
    measure: Callable[[float, float, int], list[dict[str, Any]] | None] | None,
    validate: Callable[[dict[str, Any], dict[str, Any]], dict[str, Any]],
) -> tuple[dict[str, Any], dict[str, Any], list[dict[str, Any]]]:
    """Deterministically trim guard-free >=1s black/loading arrival leads to a legal boundary."""
    material, result = deepcopy(packet), deepcopy(plan)
    reports: list[dict[str, Any]] = []
    if measure is None:
        return material, result, reports
    rate = material.get('export_rate', 60)
    audio_guards = [
        g
        for key in ('protected_audio', 'voice_cut_envelopes', 'protected_game_dialogue')
        for g in material.get(key, [])
    ]
    all_guards = audio_guards + list(material.get('protected_visual_transitions', []))
    boundaries = {b['id']: b for b in material.get('boundaries', [])}
    evidence = {e['id']: e for e in material.get('evidence', [])}
    for index, section in enumerate(result['sections']):
        if index == 0 or section['treatment'] != 'keep':
            continue
        gap = result['sections'][index - 1]
        if gap['treatment'] != 'remove' or gap['end_ms'] != section['start_ms']:
            continue
        before = section['start_ms']
        metrics = measure(before, section['end_ms'], rate)
        if not metrics:
            continue
        lead = analyze_arrival_black_lead(
            metrics,
            before,
            section['end_ms'],
            rate,
            guards=audio_guards,
            boundaries=material.get('boundaries', []),
        )
        if lead is None:
            continue
        report: dict[str, Any] = dict(original_start_ms=before, **lead)
        reports.append(report)
        candidates = lead.get('suggested_boundary_ids', [])
        if not candidates:
            report.update(status='unresolved', reason='No legal boundary near arrival recovery')
            continue
        last_error = 'No candidate boundary satisfied guards and plan validation'
        adjusted = False
        for boundary_id in candidates:
            boundary = boundaries.get(boundary_id)
            if boundary is None:
                continue
            after = boundary['source_ms']
            if not before < after < section['end_ms']:
                last_error = 'Candidate boundary outside incoming retained section'
                continue
            if any(g['start_ms'] < after and g['end_ms'] > before for g in all_guards):
                last_error = 'Arrival trim crosses protected speech, dialogue, or transition guard'
                continue
            updated_packet, updated_plan = deepcopy(material), deepcopy(result)
            orig_gap = updated_plan['sections'][index - 1]
            orig_right = updated_plan['sections'][index]
            orig_start_id = orig_right.get('start_id')
            orig_gap.update(end_id=boundary_id, end_ms=after)
            orig_right.update(start_id=boundary_id, start_ms=after)
            if 'evidence_ids' in orig_gap and 'evidence_ids' in orig_right:
                from .editorial_local_plan import evidence_owned
                rebound_gap: list[str] = list(orig_gap['evidence_ids'])
                rebound_right: list[str] = []
                dropped_post_recovery = False
                for identity in orig_right['evidence_ids']:
                    ref = evidence.get(identity)
                    if ref is None or evidence_owned(ref, orig_right['start_ms'], orig_right['end_ms'], rate):
                        rebound_right.append(identity)
                    elif (ref.get('kind') == 'native_frame'
                          and before <= ref['start_ms'] < lead['first_non_black_ms']
                          and evidence_owned(ref, orig_gap['start_ms'], orig_gap['end_ms'], rate)):
                        rebound_gap.append(identity)
                    else:
                        dropped_post_recovery = True
                        break
                if dropped_post_recovery:
                    last_error = 'Arrival trim would remove cited post-recovery or non-frame evidence'
                    continue
                if not rebound_right:
                    last_error = 'Arrival trim left incoming section without owned evidence'
                    continue
                orig_gap['evidence_ids'] = list(dict.fromkeys(rebound_gap))
                orig_right['evidence_ids'] = list(dict.fromkeys(rebound_right))
            for audit in updated_plan.get('entry_context_audits', []):
                if orig_start_id is not None and audit.get('start_id') == orig_start_id:
                    audit['start_id'] = boundary_id
            # Drop pitch-black loading frames inside [before, first_non_black_ms) from
            # unit_ledger setup_ids only when another retained setup_id remains.
            for unit in updated_plan.get('unit_ledger', []):
                if unit.get('selection') != 'keep_setup_and_outcome':
                    continue
                kept_setup = [
                    ident for ident in unit.get('setup_ids', [])
                    if not (
                        ident in evidence
                        and evidence[ident].get('kind') == 'native_frame'
                        and before <= evidence[ident]['start_ms'] < lead['first_non_black_ms']
                    )
                ]
                if kept_setup:
                    unit['setup_ids'] = kept_setup
            try:
                updated_plan = validate(updated_plan, updated_packet)
            except ValueError as error:
                last_error = str(error)
                continue
            report.update(
                status='adjusted',
                selected_boundary_id=boundary_id,
                start_ms=after,
                trimmed_ms=round(after - before, 3),
            )
            material, result = updated_packet, updated_plan
            adjusted = True
            break
        if not adjusted:
            report.update(status='unresolved', reason=last_error)
    return material, result, reports


def refine_plan(packet: dict[str, Any], plan: dict[str, Any], measure: Callable,
                validate: Callable) -> tuple[dict[str, Any], dict[str, Any], list[dict[str, Any]]]:
    """Honor explicit black placement and remove verified retry loading tails."""
    material, result = deepcopy(packet), deepcopy(plan)
    reports = []
    rate = material.get('export_rate', 60)
    for index, section in enumerate(result['sections'][:-1]):
        if section['treatment'] != 'keep':
            continue
        gap = result['sections'][index + 1]
        if gap['treatment'] != 'remove' or gap['start_ms'] != section['end_ms']:
            continue
        before = section['end_ms']
        retry = next(
            (g for g in material.get('protected_visual_transitions', [])
             if g.get('timing_basis') == 'retry_departure_to_native_black'
             and g['end_ms'] <= before < g['resumed_ms']),
            None,
        )
        if retry is not None:
            after = retry['end_ms']
            choice = dict(end_ms=after, source_frame=time_to_frame(after / 1000, rate) - 1)
            report = dict(original_end_ms=before, intent='remove_retry_loading', evidence=retry)
        elif section.get('end_placement') == 'native_black':
            metrics = measure(before, section['start_ms'], gap['end_ms'], rate)
            choice = darkest_endpoint(metrics, before, rate)
            report = dict(original_end_ms=before, intent='native_black', measurements=metrics)
        else:
            continue
        reports.append(report)
        if choice is None:
            report.update(status='unresolved', reason='No black frame in the requested neighborhood')
            continue
        after = choice['end_ms']
        report.update(selected_frame=choice['source_frame'], end_ms=after)
        if after == before:
            report.update(status='already_on_black')
            continue
        if not section['start_ms'] < after < gap['end_ms']:
            report.update(status='unresolved', reason='Black endpoint outside the selected passage/gap')
            continue
        lo, hi = sorted((before, after))
        guards = [g for key in ('protected_audio', 'voice_cut_envelopes', 'protected_game_dialogue', 'optional_game_dialogue',
                               'protected_visual_transitions') for g in material.get(key, [])]
        if any(g['start_ms'] < hi and g['end_ms'] > lo for g in guards):
            report.update(status='unresolved', reason='Timing adjustment crosses existing protected evidence')
            continue
        updated_packet, updated_plan = deepcopy(material), deepcopy(result)
        identity = f"native-black-end-{choice['source_frame'] + 1}"
        existing = next((b['id'] for b in updated_packet['boundaries'] if b['source_ms'] == after), None)
        identity = existing or identity
        if existing is None:
            updated_packet['boundaries'].append(dict(id=identity, source_ms=after,
                timing_basis=(retry['timing_basis'] if retry else 'exclusive_end_after_native_black_frame')))
            updated_packet['boundaries'].sort(key=lambda b: b['source_ms'])
        updated_plan['sections'][index].update(end_id=identity, end_ms=after)
        updated_plan['sections'][index + 1].update(start_id=identity, start_ms=after)
        try:
            updated_plan = validate(updated_plan, updated_packet)
        except ValueError as error:
            report.update(status='unresolved', reason=str(error))
            continue
        report.update(status='adjusted', removed_recovery_frames=round((before - after) * rate / 1000))
        material, result = updated_packet, updated_plan
    return material, result, reports
