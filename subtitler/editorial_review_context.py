"""Bind join review and repair to real source ownership and selected neighbors."""
from copy import deepcopy

REVIEW_VERSION = 13
MAX_REPAIR_OWNERS = 4


def timing_repair_ranges(findings, owners):
    """A join-quality repair may revise the adjacent beats and the gap they bound."""
    if not findings or any(row['issue']['category'] != 'join_quality' for row in findings):
        return {}
    ranges = {}
    for owner, _, packet in owners:
        start, end = packet['scope_ms']
        ranges[owner] = sorted([max(start, row['join']['left']['start_ms']),
                                min(end, row['join']['right']['end_ms'])]
                               for row in findings if row['join']['left']['start_ms'] < end
                               and start < row['join']['right']['end_ms'])
    return ranges


def assert_timing_repair_scope(previous, revised, ranges):
    """Compare the selected treatment over time outside the flagged join."""
    old, new = previous['sections'], revised['sections']
    points = sorted({point for rows in (old, new) for row in rows
                     for point in (row['start_ms'], row['end_ms'])}
                    | {point for bounds in ranges for point in bounds})

    def presentation(rows, start, end):
        row = next((s for s in rows if s['start_ms'] <= start and end <= s['end_ms']), None)
        if row is None:
            return None
        treatment = row['treatment']
        if treatment == 'remove':
            return treatment
        if treatment == 'narrate':
            from .editorial_assembled_join_review import selected_presentation
            return treatment, selected_presentation(row)
        # An incoming transition affects presentation where the selected interval begins.
        return treatment, (row.get('transition'), row.get('duration_frames')) if row['start_ms'] == start else (None, None)

    for start, end in zip(points, points[1:]):
        if any(a <= start and end <= b for a, b in ranges):
            continue
        if presentation(old, start, end) != presentation(new, start, end):
            raise ValueError(f'Join-quality repair changed presentation outside its editable ranges at {start}–{end} ms')


def scope_contract(owners, duration):
    ranges = []
    for _, _, packet in sorted(owners, key=lambda row: row[2]['scope_ms'][0]):
        a, b = packet['scope_ms']
        if ranges and a == ranges[-1][1]:
            ranges[-1][1] = b
        else:
            ranges.append([a, b])
    return dict(editable_ranges_ms=ranges, source_duration_ms=duration,
                is_excerpt=ranges != [[0, duration]], outside_selection='unknown_not_omitted',
                authority='Explicit selection gaps and trims at real full-source limits are editorial omissions. '
                          'Outside editable ranges and outside a selected_sequence neighborhood, '
                          'continuation is unknown. An excerpt edge is not a cut or the end of the edit.')


def core_repair_owners(join, owners):
    """Return the join's direct owners and any intervening omitted owners."""
    core = {int(join[side]['owner']) for side in ('left', 'right') if 'owner' in join.get(side, {})}
    if not owners:
        return core
    lo = min(join['left']['start_ms'], join['right']['start_ms'])
    hi = max(join['left']['end_ms'], join['right']['end_ms'])
    core.update(i for i, _, p in owners if p['scope_ms'][0] < hi and p['scope_ms'][1] > lo)
    return core


def repair_owners(join, owners, *, max_owners=MAX_REPAIR_OWNERS):
    core = core_repair_owners(join, owners)
    lo = min(join['left']['start_ms'], join['right']['start_ms'])
    hi = max(join['left']['end_ms'], join['right']['end_ms'])
    limit = max(max_owners, len(core))
    # A planning-owner edge is not an editorial cut. Repairing only the edge
    # owner can delete a resolution while leaving its continuous setup immutable.
    # Expand each side across continuous same-treatment sections, stopping at a
    # real omission, treatment change, or the bounded owner limit so distant
    # continuous passages do not explode repair groups.
    selected = sorted((s for _, plan, _ in owners for s in plan.get('sections', [])
                       if s['treatment'] != 'remove'), key=lambda s: s['start_ms'])
    expanded = set(core)
    candidates = []
    for side in ('left', 'right'):
        edge = join[side]
        matches = [n for n, s in enumerate(selected)
                   if s['start_ms'] == edge['start_ms'] and s['end_ms'] == edge['end_ms']]
        if not matches:
            continue
        first = last = matches[0]
        step = 1
        while first > 0 and selected[first-1]['end_ms'] == selected[first]['start_ms'] and selected[first-1]['treatment'] == selected[first]['treatment']:
            first -= 1
            candidates.append((step, selected[first]['start_ms'], selected[first]['end_ms']))
            step += 1
        step = 1
        while last+1 < len(selected) and selected[last]['end_ms'] == selected[last+1]['start_ms'] and selected[last]['treatment'] == selected[last+1]['treatment']:
            last += 1
            candidates.append((step, selected[last]['start_ms'], selected[last]['end_ms']))
            step += 1
    for _, seg_lo, seg_hi in sorted(candidates, key=lambda item: item[0]):
        added = {i for i, _, p in owners if p['scope_ms'][0] < seg_hi and p['scope_ms'][1] > seg_lo}
        if len(expanded | added) > limit:
            continue
        expanded.update(added)
        lo = min(lo, seg_lo)
        hi = max(hi, seg_hi)
    return expanded


def external_predecessor(owners, index):
    packet = next(p for i, _, p in owners if i == index)
    candidates = []
    for i, plan, other in owners:
        if i == index or other['scope_ms'][1] > packet['scope_ms'][0]:
            continue
        if other['source_id'] != packet['source_id']:
            raise ValueError('Neighbor selection crosses sources')
        boundaries = {r['id']: r['source_ms'] for r in other['boundaries']}
        for s in plan['sections']:
            if s['treatment'] == 'remove':
                continue
            a = boundaries[s['start_id']] if 'start_id' in s else s['start_ms']
            b = boundaries[s['end_id']] if 'end_id' in s else s['end_ms']
            candidates.append(dict(source_id=other['source_id'], owner=i,
                                   owner_scope_ms=other['scope_ms'], start_ms=a, end_ms=b))
    return deepcopy(max(candidates, key=lambda r: r['end_ms'])) if candidates else None


def predecessor_end(packet):
    row = packet.get('external_selected_predecessor')
    if row is None:
        return None
    a, b = row['owner_scope_ms']
    if (row['source_id'] != packet['source_id'] or not a <= row['start_ms'] < row['end_ms'] <= b
            or b > packet['scope_ms'][0]):
        raise ValueError('Invalid external selected predecessor')
    return row['end_ms']
