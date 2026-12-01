"""One text-only editorial decision per verified parent encounter."""
import json
from typing import Any


from subtitler.editorial_context_recovery import request_identity
from subtitler.editorial_encounter_ownership import RETRY_KINDS, enum, obj, retry_parents
from subtitler.editorial_thought_context import validate_thoughts

Json = dict[str, Any]
VERSION = 1
POLICY = """Edit the parent encounter as one montage across all its gameplay owners.
Keep the first reveal, a genuinely distinctive failure, a strategy/phase change and the final run.
Omit entire repetitive runs and routine reset/preparation unless the supplied evidence gives them
a distinct viewer payoff. A thought or event can intersect multiple rows; judge its actual timing.
Assign keep_or_trim, omit_attempt or omit_recovery to every supplied ID. Give a specific concise
Japanese reason and montage role. Never omit a winning or final attempt. No images are needed."""


def overlap(row: Json, a: float, b: float) -> bool:
    return row['start_ms'] < b and a < row['end_ms']


def build_roster(parent: Json, units: list[Json], events: list[Json], thoughts: list[Json],
                 voices: list[Json], terms: list[Json]) -> Json:
    owners = [u for u in units if parent['id'] in {p['id'] for p in retry_parents(u)}]
    if 'attempts' not in parent or 'intervals' not in parent:
        raise ValueError('Retry culling needs the constituent encounter timeline; regenerate the structure boundary')
    labels = {r['id']: r['label'] for r in parent['attempts']}
    deaths = {r['death_ms'] for r in parent['retry_timeline']}
    first_terms: dict[str, int] = {}
    for term in terms:
        if term.get('recognition_vetted') and term.get('status') == 'confirmed' and term.get('evidence_scope_ms'):
            name, t = term['term'], term['evidence_scope_ms'][0]
            first_terms[name] = min(t, first_terms.get(name, t))
    rows = []
    for i, interval in enumerate(parent['intervals']):
        kind = interval['kind']
        if kind not in ('attempt', 'recovery'):
            continue
        a, b = interval['start_ms'], interval['end_ms']
        pieces = [dict(owner=u['id'], start_ms=max(a, u['start_ms']), end_ms=min(b, u['end_ms']))
                  for u in owners if overlap(u, a, b)]
        if not pieces:
            continue
        def nearby(records, key):
            return [dict(id=r['id'], start_ms=r['start_ms'], end_ms=r['end_ms'], summary_ja=r[key])
                    for r in records if any(overlap(r, p['start_ms'], p['end_ms']) for p in pieces)]
        identity = interval.get('attempt_id', f"{parent['id']}:recovery_{i}")
        outcome = interval.get('phase', 'final_attempt')
        if kind == 'attempt':
            outcome = ('winning_attempt' if labels[identity] == 'winning_attempt' else
                       'defeat' if b in deaths else 'final_attempt')
        duration = sum(p['end_ms']-p['start_ms'] for p in pieces)
        spoken = 0
        for p in pieces:
            cursor = p['start_ms']
            for s in sorted((s for s in voices if overlap(s, cursor, p['end_ms'])), key=lambda s: s['start_ms']):
                end = min(p['end_ms'], s['end_ms'])
                spoken += max(0, end-max(cursor, s['start_ms']))
                cursor = max(cursor, end)
        rows.append(dict(id=identity, kind=kind, outcome=outcome, start_ms=a, end_ms=b, duration_ms=b-a,
                         gameplay_ms=duration, owners=pieces, events=nearby(events, 'summary_ja'),
                         thoughts=nearby(thoughts, 'meaning_ja'), spoken_ratio=round(spoken/duration, 3),
                         first_terms=[k for k,t in first_terms.items() if any(
                             p['start_ms'] <= t < p['end_ms'] for p in pieces)]))
    return dict(parent_id=parent['id'], purpose_ja=parent['purpose_ja'], intervals=rows)


def classify(run: Any, roster: Json) -> list[Json]:
    rows = roster['intervals']
    fields = {r['id']: obj(disposition=enum(['keep_or_trim', 'omit_'+r['kind']]),
                           reason_ja=dict(type='string', minLength=1), montage_role=dict(type='string'))
              for r in rows}
    job = dict(model='gpt-6.1-terra', reasoning_effort='medium', operation='retry-attempt-culling',
               images=[], schema=obj(**fields), prompt=POLICY+'\n'+json.dumps(roster, ensure_ascii=False))
    binding = request_identity(dict(source=run.SID, version=VERSION, job=job))
    target = run.ROOT/'retry-culling'/roster['parent_id']/binding
    run.save(target/'roster.json', roster)
    decisions = run.inspect(job, target, retry_timeout=False)
    attempts = [r for r in rows if r['kind'] == 'attempt']
    if decisions.keys() != fields.keys():
        raise ValueError('Retry decisions must cover the exact roster')
    result = []
    for r in rows:
        d = decisions[r['id']]
        if d['disposition'] not in ('keep_or_trim', 'omit_'+r['kind']) or not d['reason_ja'].strip():
            raise ValueError('Invalid retry disposition')
        if (r is attempts[-1] or r['outcome'] == 'winning_attempt') and d['disposition'] != 'keep_or_trim':
            d = dict(d, disposition='keep_or_trim', reason_ja='最終挑戦と決着を残す。')
        result.append(dict(id=r['id'], owners=r['owners'], **d))
    run.save(target/'validated.json', result)
    return result


def main(run: Any, shared: Json, speech: Json) -> dict[str, list[Json]]:
    if not any(retry_parents(u) for u in shared['units']):
        return {}
    timeline = run.load(run.ROOT/'structure/fixed-passages/encounter-timelines/validated.json')
    if timeline['source_id'] != run.SID:
        raise ValueError('Retry timeline source mismatch')
    thoughts = validate_thoughts(run.load(run.ROOT/'meaning/validated.json'), speech['semantic_speech'])
    path = run.ROOT/'features/prepass.json'
    terms = run.load(path)['components'].get('terminology', {}).get('entries', []) if path.exists() else []
    terms = [t for t in terms if t.get('source_id', run.SID) == run.SID]
    by_owner: dict[str, list[Json]] = {}
    for parent in timeline['spans']:
        if parent['kind'] not in RETRY_KINDS:
            continue
        roster = build_roster(parent, shared['units'], shared['event_map']['events'], thoughts,
                              speech['protected_audio'], terms)
        if not any(r['kind'] == 'attempt' for r in roster['intervals']):
            continue
        for row in classify(run, roster):
            for piece in row['owners']:
                by_owner.setdefault(piece['owner'], []).append(dict(
                    id=row['id'], disposition=row['disposition'], reason_ja=row['reason_ja'],
                    start_ms=piece['start_ms'], end_ms=piece['end_ms']))
    return by_owner
