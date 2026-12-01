"""Bind parent retry decisions to safe, source-timed local omission sections."""
from typing import Any

from .game_dialogue_evidence import assert_game_dialogue_boundary
from .transition_evidence import assert_transition_boundary

Json = dict[str, Any]


def bind_omissions(packet: Json, decisions: list[Json]) -> Json:
    residual_guards = sorted([*packet.get('voice_cut_envelopes', []),
                              *(t for t in packet.get('speech_thoughts', []) if t['status'] == 'complete')],
                             key=lambda g: g['start_ms'])

    guards = [*packet['protected_audio'], *residual_guards]

    def residual(start: float, end: float) -> Json:
        covered_to = start
        ids = []
        for guard in residual_guards:
            if covered_to >= end or guard['start_ms'] > covered_to:
                break
            if guard['end_ms'] > covered_to:
                covered_to = guard['end_ms']
                ids.append(guard['id'])
        size = end - start
        return dict(start_ms=start, end_ms=end, guard_ids=ids,
                    accepted=size <= 1000 / packet.get('export_rate', 60)
                    or (size <= 3000 and covered_to >= end))

    def safe(t: float) -> bool:
        if any(g['start_ms'] < t < g['end_ms'] for g in guards):
            return False
        try:
            assert_game_dialogue_boundary(t, packet.get('protected_game_dialogue', []))
            assert_transition_boundary(t, packet.get('protected_visual_transitions', []))
        except ValueError:
            return False
        return True

    if packet.get('fixed_passage', {}).get('kind') not in ('boss_retries', 'wave_retries'):
        raise ValueError('Retry omissions require an editable retry owner')
    bounds = {r['source_ms']: r['id'] for r in packet['boundaries'] if safe(r['source_ms'])}
    rows = []
    fixed: list[Json] = []
    for d in decisions:
        row = dict(d)
        if row['disposition'].startswith('omit_'):
            points = [p for p in bounds if d['start_ms'] <= p <= d['end_ms']]
            if len(points) >= 2:
                a, b = min(points), max(points)
                if row['disposition'] == 'omit_attempt':
                    edges = [(d['start_ms'], a), (b, d['end_ms'])]
                    row['residuals'] = [residual(lo, hi) for lo, hi in edges if lo < hi]
                    if (sum(hi-lo for lo, hi in edges) > 4000
                            or any(not r['accepted'] for r in row['residuals'])):
                        row.update(disposition='keep_or_trim', safety_reason='unexplained_or_large_residual')
                        rows.append(row)
                        continue
                row['omitted_ms'] = [a, b]
                if fixed and a < fixed[-1]['end_ms']:
                    raise ValueError('Overlapping retry decisions')
                if fixed and a == fixed[-1]['end_ms']:
                    fixed[-1].update(end_ms=b, end_id=bounds[b])
                    fixed[-1]['reason'] += ' '+row['reason_ja']
                else:
                    fixed.append(dict(start_ms=a, end_ms=b, start_id=bounds[a], end_id=bounds[b],
                                      id='retry-omit-'+d['id'], reason=row['reason_ja']))
            else:
                row.update(disposition='keep_or_trim', safety_reason='no_safe_span')
        rows.append(row)
    # Only the audited edges of an omit_attempt may explain a whole-owner snap.
    cursor = packet['scope_ms'][0]
    for row in rows:
        if 'omitted_ms' not in row:
            break
        lo, hi = ((row['start_ms'], row['end_ms']) if row['disposition'] == 'omit_attempt'
                  else row['omitted_ms'])
        if lo != cursor:
            break
        cursor = hi
    else:
        if rows and cursor == packet['scope_ms'][1]:
            return dict(packet, retry_omissions=fixed, retry_decisions=rows, retry_whole=True)
    return dict(packet, retry_omissions=fixed, retry_decisions=rows, retry_whole=False)


def filter_packet(packet: Json) -> Json:
    """Remove wholly omitted records, retaining crossing context and both legal edges."""
    fixed = packet.get('retry_omissions', [])
    if not fixed:
        return packet

    def inside(a: float, b: float) -> bool:
        return isinstance(a, (int, float)) and isinstance(b, (int, float)) and any(s['start_ms'] <= a < s['end_ms'] and b <= s['end_ms'] for s in fixed)

    removed = {f['id'] for f in packet['frames'] if inside(f['source_ms'], f['source_ms'])}
    removed.update(r['id'] for r in packet['evidence'] if inside(r['start_ms'], r['end_ms']))
    def hidden(row: Json) -> bool:
        binding = row.get('binding')
        if isinstance(binding, dict) and 'scope_ms' in binding and inside(*binding['scope_ms']):
            return True
        if row.get('id') in removed or row.get('frame_id') in removed or row.get('evidence_frame_id') in removed:
            return True
        if 'source_ms' in row:
            return inside(row['source_ms'], row['source_ms'])
        if 'start_ms' in row and 'end_ms' in row:
            return inside(row['start_ms'], row['end_ms'])
        for key in ('source_interval_ms', 'scope_ms'):
            if isinstance(row.get(key), list) and len(row[key]) == 2:
                return inside(*row[key])
        return False

    def prune(value: Any) -> Any:
        if isinstance(value, list):
            return [prune(r) for r in value if not (isinstance(r, dict) and hidden(r) or isinstance(r, str) and r in removed)]
        if isinstance(value, dict):
            return {k: prune(v) for k, v in value.items()}
        return value

    # Export checks these source records against the complete native voice track.
    authoritative = {'protected_audio', 'context_voice_owners', 'voice_cut_envelopes', 'retry_decisions'}
    out = {k: v if k in authoritative else prune(v) for k,v in packet.items() if k not in
           ('boundaries', 'retry_omissions')}
    out['boundaries'] = [r for r in packet['boundaries'] if not any(
        s['start_ms'] < r['source_ms'] < s['end_ms'] for s in fixed)]
    out['retry_omissions'] = fixed
    out['evidence'] += [dict(id=s['id'], kind='verified_retry_omission', start_ms=s['start_ms'],
                             end_ms=s['end_ms']) for s in fixed]
    return out


def assemble(value: Json, packet: Json) -> Json:
    """Fill only missing fixed sections. Ordinary gaps remain validator errors."""
    fixed = packet.get('retry_omissions', [])
    if not fixed:
        return value
    bounds = {r['id']: r['source_ms'] for r in packet['boundaries']}
    sections = list(value['sections'])
    for s in fixed:
        if any(bounds[r['start_id']] < s['end_ms'] and s['start_ms'] < bounds[r['end_id']] for r in sections):
            continue
        index = next((i for i,r in enumerate(sections) if bounds[r['start_id']] >= s['end_ms']), len(sections))
        sections.insert(index, dict(start_id=s['start_id'], end_id=s['end_id'], treatment='remove',
                        evidence_ids=[s['id']], reason=s['reason'], facts=[], narration_purpose='',
                        relation='continuous', transition='hard', duration_frames=0))
    return dict(value, sections=sections)
