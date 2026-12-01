"""Source-bound links from connected creator remarks to visible gameplay moments."""

from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
from typing import Any

from .analysis_decisions import classify
from .editorial_concurrency import DECIDER_WORKERS
from .editorial_split_structure import checked

MODEL = 'pplx-decider-v1.3'
# The choice probability is spread across nearby variants of the same beat.
# Use the separately judged support score to decide whether to attach the link.
MIN_MOMENT_SUPPORT = .60
GROUP_POLICY = """Group references to specific gameplay subjects within each connected thought.
Keep reactions, quotations, repeats and dependent follow-ups about the same subject together.
Split only when distinct gameplay evidence would be needed. Include callbacks to earlier gameplay
and local reactions to current gameplay. Ignore general commentary and isolated interjections.
Quote the original timed passage verbatim. Leave gameplay matching to the following stage."""
MOMENT_POLICY = """From the ordered gameplay images, describe short distinct observable beats
such as actions, on-screen dialogue, UI changes and immediate results. Use the earliest and latest
supplied supporting frame, within one sampling window and five seconds of each other. A beat may
be one frame. Use concise factual Japanese and avoid guessing what happens off-screen."""
MATCH_POLICY = """Which gameplay beat explains the creator's grouped words? Identify the specific
entity and action, observation or result. Proximity or a shared enemy is insufficient. A nearby
following beat can support a reaction or prediction. Similar-sounding transcript terms can refer
to the same game term. Return unresolved if no supplied beat materially supports the reference."""


def obj(**fields: Any) -> dict[str, Any]:
    return dict(type='object', properties=fields, required=list(fields), additionalProperties=False)


def enum(values: Any) -> dict[str, Any]:
    return dict(type='string', enum=list(values))


def compact(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, separators=(',', ':'))


def bind_groups(value: dict[str, Any], thoughts: list[dict[str, Any]]) -> list[dict[str, Any]]:
    owners = {thought['id']: thought for thought in thoughts}
    seen: set[tuple[str, str]] = set()
    groups = []
    for row in value['references']:
        thought = owners[row['thought_id']]
        passages = {p['id']: p for p in thought['passages']}
        members = []
        used: set[str] = set()
        for member in row['members']:
            key, quote = member['passage_id'], member['quote']
            if key not in passages or key in used or (key, quote) in seen or (
                not quote.strip() or quote not in passages[key]['text']
            ):
                raise ValueError('Reference must quote distinct passages in its own connected thought')
            used.add(key)
            seen.add((key, quote))
            passage = passages[key]
            members.append(dict(member, source_ms=[passage['start_ms'], passage['end_ms']]))
        if not members or row['kind'] not in ('local', 'callback'):
            raise ValueError('Gameplay reference has no valid members or kind')
        members.sort(key=lambda m: m['source_ms'])
        groups.append(dict(row, members=members, thought=thought['meaning_ja'],
                           scope_ms=[members[0]['source_ms'][0], max(m['source_ms'][1] for m in members)]))
    return groups


def candidate_frames(group: dict[str, Any], events: list[dict[str, Any]],
                     duration: int) -> list[dict[str, Any]]:
    start, end = group['scope_ms']
    points: set[int] = set()
    for timestamp in (start, end):
        origin = int(timestamp // 1000) * 1000
        points.update(range(origin - 12000, origin + 9001, 1000))
    if group['kind'] == 'callback':
        quote = ' '.join(member['quote'] for member in group['members'])
        fragments = {quote[i:i+2] for i in range(len(quote) - 1)}
        earlier = sorted(
            (e for e in events if 0 <= start - e['end_ms'] <= 180000),
            key=lambda e: (sum(term in e['summary_ja'] for term in fragments), e['end_ms']),
            reverse=True,
        )[:5]
        for event in earlier:
            for anchor in (event['start_ms'], (event['start_ms'] + event['end_ms']) / 2, event['end_ms'] - 1):
                center = round(anchor / 1000) * 1000
                points.update((center - 1000, center, center + 1000))
    rows = []
    window, last = 0, -2000
    for timestamp in sorted(t for t in points if 0 <= t < duration):
        if timestamp - last > 1500:
            window += 1
        rows.append(dict(id=f'game-frame-{timestamp}', source_ms=timestamp, window=window))
        last = timestamp
    return rows


def project_moments(value: dict[str, Any], frames: list[dict[str, Any]]) -> list[dict[str, Any]]:
    by_id = {row['id']: row for row in frames}
    moments: dict[tuple[str, str], dict[str, Any]] = {}
    for row in value['moments']:
        first, last = by_id[row['first_id']], by_id[row['last_id']]
        start, end = first['source_ms'], last['source_ms']
        if first['window'] != last['window'] or not 0 <= end - start <= 5000 or not row['summary_ja'].strip():
            continue
        key = first['id'], last['id']
        moments.setdefault(key, dict(start_ms=start, end_ms=end + 1, summary_ja=row['summary_ja'],
                                     evidence_frame_ids=list(dict.fromkeys(key))))
    return [dict(id=f'm{i:02}', **m) for i, m in enumerate(moments.values(), 1)]


def match(run: Any, group: dict[str, Any], moments: list[dict[str, Any]],
          captions: list[dict[str, Any]], folder: Path) -> dict[str, Any] | None:
    choices = [dict(value='unresolved', description='The evidence does not identify the referent'),
               dict(value='no_reference', description='No specific gameplay referent is implied')]
    start, end = group['scope_ms']
    for moment in moments:
        lo, hi = moment['start_ms'], moment['end_ms']
        relation = (f'{(lo - end)/1000:.1f}s after speech' if lo >= end else
                    f'{(start - hi)/1000:.1f}s before speech' if hi <= start else 'during speech')
        text = list(dict.fromkeys(r['screen_text_ja'] for r in captions if lo - 500 <= r['source_ms'] < hi + 500))
        choices.append(dict(value=moment['id'], description=f'{relation}. {moment["summary_ja"]}'
                            + (' Game subtitles: ' + ' / '.join(text[:2]) if text else '')))
    if not moments:
        return None
    context = compact(dict(source_id=run.SID, reference=group))
    result = classify(folder/'choice', [], [dict(name='pick', type='choice', choices=choices,
                      instructions=MATCH_POLICY)], context, repo=run.REPO, budget=run.BUDGET, model=MODEL)
    winner = result['answers'][0].get('choice')
    selected = next((m for m in moments if m['id'] == winner), None)
    if selected is None:
        return None
    probes = [dict(name=ch['value'], type='predicate', instructions=
        'Does this specific gameplay beat materially support the grouped reference? Timing and a shared '
        'enemy/location alone are insufficient. Evidence: ' + ch['description']) for ch in choices[2:]]
    probe = classify(folder/'support', [], probes, context, repo=run.REPO, budget=run.BUDGET, model=MODEL)
    scores = {answer['name']: answer['probability'] for answer in probe['answers'] if answer['type'] == 'predicate'}
    return selected if scores.get(winner, 0) >= MIN_MOMENT_SUPPORT else None


def collect_reference_groups(run: Any, packet: dict[str, Any], thoughts: list[dict[str, Any]],
                             folder: Path) -> list[dict[str, Any]]:
    speech = {row['id']: row for row in packet['semantic_speech']}
    hydrated = []
    for thought in thoughts:
        passages = [speech[key] for key in thought['member_ids'] if speech[key].get('text', '').strip()]
        if passages:
            hydrated.append(dict(id=thought['id'], meaning_ja=thought['meaning_ja'], passages=[
                {k: row[k] for k in ('id', 'text', 'start_ms', 'end_ms')} for row in passages]))

    def detect(offset: int) -> list[dict[str, Any]]:
        scoped = hydrated[offset:offset + 20]
        ids = [p['id'] for thought in scoped for p in thought['passages']]
        member = obj(passage_id=enum(ids), quote=dict(type='string'))
        reference = obj(thought_id=enum(t['id'] for t in scoped), kind=enum(('local', 'callback')),
                        members=dict(type='array', minItems=1, items=member))
        job = dict(operation='group-spoken-gameplay-references', model='gpt-6-luna', reasoning_effort='low',
                   images=[], prompt=GROUP_POLICY+'\n'+compact(dict(source_id=run.SID, thoughts=scoped)),
                   schema=obj(references=dict(type='array', maxItems=len(ids), items=reference)))
        return checked(run, job, folder/'groups'/f'{offset:05}', lambda value: bind_groups(value, scoped))

    with ThreadPoolExecutor(max_workers=DECIDER_WORKERS) as pool:
        return [group for batch in pool.map(detect, range(0, len(hydrated), 20)) for group in batch]


def collect_gameplay_references(run: Any, packet: dict[str, Any], event_map: dict[str, Any],
                               thoughts: list[dict[str, Any]], folder: Path, *,
                               graph_first: bool = False) -> list[dict[str, Any]]:
    groups = collect_reference_groups(run, packet, thoughts, folder)
    if graph_first:
        from .editorial_reference_graph import resolve_graph_references

        return resolve_graph_references(run, packet, event_map, groups, folder)

    frame_times = {f['id']: f['source_ms'] for f in packet['frames']}
    captions = [dict(source_ms=frame_times[o['frame_id']], screen_text_ja=o['screen_text_ja'])
                for o in packet['connected_episode_observations']
                if o['frame_id'] in frame_times
                and (o.get('dialogue_role') == 'character_subtitle' or o.get('text_role') == 'character_dialogue')
                and o.get('screen_text_ja')]

    def resolve(item: tuple[int, dict[str, Any]]) -> dict[str, Any] | None:
        i, group = item
        dest = folder/'matches'/f'{i:05}'
        rows = candidate_frames(group, event_map['events'], run.DURATION)
        if not rows:
            return None
        images = [run.frame(r['source_ms'])['path'] for r in rows]
        ids = enum(r['id'] for r in rows)
        moment = obj(first_id=ids, last_id=ids, summary_ja=dict(type='string'))
        job = dict(operation='inspect-gameplay-reference-moments', model='gpt-6-luna', reasoning_effort='low',
                   images=images, prompt=MOMENT_POLICY+'\n'+compact(dict(source_id=run.SID, frames=rows)),
                   schema=obj(moments=dict(type='array', maxItems=30, items=moment)))
        moments = checked(run, job, dest/'moments', lambda value: project_moments(value, rows))
        selected = match(run, group, moments, captions, dest)
        if selected is None:
            return None
        return dict(group, id=f'reference-{i:05}', moment={k: v for k, v in selected.items() if k != 'id'},
                    event_ids=[e['id'] for e in event_map['events']
                               if e['start_ms'] < selected['end_ms'] and selected['start_ms'] < e['end_ms']])

    with ThreadPoolExecutor(max_workers=DECIDER_WORKERS) as pool:
        references = [r for r in pool.map(resolve, enumerate(groups, 1)) if r is not None]
    run.save(folder/'validated.json', dict(source_id=run.SID, references=references, groups=len(groups)))
    return references


def reference_context(references: list[dict[str, Any]], start: float, end: float) -> list[dict[str, Any]]:
    return [r for r in references if (r['scope_ms'][0] < end and start < r['scope_ms'][1])
            or (r['moment']['start_ms'] < end and start < r['moment']['end_ms'])]
