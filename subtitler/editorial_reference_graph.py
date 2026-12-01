"""Match creator speech to gameplay events before inspecting their timing."""

from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
import hashlib
import json
from pathlib import Path
import re
from tempfile import NamedTemporaryFile
from typing import Any

from PIL import Image, ImageDraw

from .analysis_decisions import classify
from .artifact_io import write_json_artifact
from .editorial_concurrency import DECIDER_WORKERS

VERSION = 1
MODEL = 'pplx-decider-v1.3'
TIMING_MODES = ('event_span', 'intra_event_beat', 'witness_only', 'unknown', 'event_end', 'event_both')
MATCH_INSTRUCTIONS = (
    'Which event materially explains the specific grouped speech? Timing, shared location or enemy alone are '
    'insufficient. Treat unresolved graph relationships as hints. Screen text is source evidence. Consider '
    'plausible transcription variants. For a callback, use nearby preceding speech to resolve what was said '
    'or read aloud; later footage showing a related effect is not the source of an earlier explanation. '
    'Choose unresolved when evidence is insufficient, or no_reference '
    'for general remarks without a concrete referent.'
)


def encode(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(',', ':'))


def digest(value: Any) -> str:
    return hashlib.sha256(encode(value).encode()).hexdigest()


def fragments(text: str) -> set[str]:
    text = re.sub(r'[^\w]+', '', text.casefold())
    return {text[i:i+2] for i in range(len(text) - 1)}


def index_events(packet: dict[str, Any], graph: dict[str, Any]) -> list[dict[str, Any]]:
    frames = {row['id']: row['source_ms'] for row in packet['frames']}
    observations = sorted((dict(row, source_ms=frames[row['frame_id']])
                           for row in packet['connected_episode_observations'] if row['frame_id'] in frames),
                          key=lambda row: row['source_ms'])
    related: dict[str, list[dict[str, Any]]] = defaultdict(list)
    summaries = {event['id']: event['summary_ja'] for event in graph['events']}
    for link in graph.get('links', []):
        for key, other in (('from_id', 'to_id'), ('to_id', 'from_id')):
            if link.get(key) in summaries and link.get(other) in summaries:
                related[link[key]].append(dict(link, related_summary=summaries[link[other]][:120]))
    indexed = []
    for event in graph['events']:
        lo, hi = event['start_ms'], event['end_ms']
        window = [row for row in observations if lo <= row['source_ms'] < hi]
        text = list(dict.fromkeys(row['screen_text_ja'].strip() for row in window
                                  if row.get('screen_text_ja', '').strip()))
        indexed.append(dict(event, screen_text=[entry[:240] for entry in text[:3]],
                            related=related[event['id']][:3], observations=window))
    return indexed


def shortlist(group: dict[str, Any], events: list[dict[str, Any]]) -> list[dict[str, Any]]:
    start, end = group['scope_ms']
    quote = ' '.join(row['quote'] for row in group['members'])
    terms = fragments(quote + ' ' + group.get('thought', ''))
    candidates = []
    for event in events:
        before = start - event['end_ms']
        after = event['start_ms'] - end
        if after > 9000 or before > (180000 if group['kind'] == 'callback' else 12000):
            continue
        distance = max(before, after, 0)
        overlap = len(terms & fragments(' '.join([event['summary_ja'], *event['screen_text']])))
        candidates.append((event, overlap, distance))
    closest = sorted(candidates, key=lambda row: (row[2], row[0]['id']))[:2]
    strongest = sorted(candidates, key=lambda row: (-row[1], row[2], row[0]['id']))
    selected = {row[0]['id']: row for row in closest}
    for row in strongest:
        if len(selected) >= 8:
            break
        selected.setdefault(row[0]['id'], row)
    return [dict(event, rank_evidence=dict(shared_bigrams=overlap, distance_ms=distance))
            for event, overlap, distance in sorted(selected.values(), key=lambda row: row[0]['start_ms'])]


def choose(answers: list[dict[str, Any]], event_ids: list[str]) -> tuple[str, str]:
    by_name = {answer['name']: answer for answer in answers}
    winner = by_name['pick']['choice']
    if winner not in event_ids:
        return winner, 'unknown'
    scores = {event_id: by_name[f'support_{i}']['probability'] for i, event_id in enumerate(event_ids)}
    other = max((score for event_id, score in scores.items() if event_id != winner), default=0)
    if scores[winner] < .60 or round(scores[winner] - other, 8) < .10:
        return 'unresolved', 'unknown'
    timing = by_name['timing']
    return winner, timing['choice'] if timing['confidence'] >= .60 else 'unknown'


def match_event(run: Any, group: dict[str, Any], candidates: list[dict[str, Any]],
                folder: Path, facts: list[dict[str, Any]], preceding: list[dict[str, Any]],
                *, split: bool = False) -> dict[str, Any]:
    if not candidates:
        return dict(pick='unresolved', timing='unknown', candidates=[], answers=[])
    keys = ('id', 'summary_ja', 'start_ms', 'end_ms', 'evidence_kind', 'sampled_moments', 'screen_text', 'related')
    rows = [{key: event[key] for key in keys if key in event} for event in candidates]
    choices = [dict(value='unresolved', description='The evidence cannot distinguish a referent'),
               dict(value='no_reference', description='The creator is not referring to a specific gameplay occurrence')]
    choices += [dict(value=row['id'], description=row['summary_ja']) for row in rows]
    questions = [dict(name='pick', type='choice', choices=choices, instructions=MATCH_INSTRUCTIONS),
                 dict(name='timing', type='choice', choices=[
                     dict(value=value, description=description) for value, description in zip(TIMING_MODES, (
                         'First appearance of the distinct event or visible material quoted from it',
                         'One punctual action or result inside a broader event',
                         'A visible occurrence is enough to explain the remark',
                         'Timing intent is unclear',
                         'The remark specifically refers to the event ending or going away',
                         'The remark specifically refers to both ends or the duration'), strict=True)],
                      instructions='Classify timing needed by the quote. Reading newly visible material aloud '
                                   'usually refers to its appearance. Choose unknown if unclear.')]
    questions += [dict(name=f'support_{i}', type='predicate',
                       instructions=f'Does event {row["id"]} materially support the specific reference? {MATCH_INSTRUCTIONS}')
                  for i, row in enumerate(rows)]
    context = encode(dict(source_id=run.SID, reference=group, preceding_creator_speech=preceding,
                          events=rows, reference_facts=facts))

    def submit(batch: list[dict[str, Any]], suffix: str) -> list[dict[str, Any]]:
        target = folder/digest([VERSION, MODEL, context, batch])[:20]/suffix
        result = classify(target, [], batch, context, repo=run.REPO, budget=run.BUDGET, model=MODEL)
        return result['answers']

    answers = (submit(questions[:2], 'choice') + submit(questions[2:], 'support') if split
               else submit(questions, 'combined'))
    pick, timing = choose(answers, [row['id'] for row in rows])
    return dict(pick=pick, timing=timing, candidates=[(e['id'], e['rank_evidence']) for e in candidates],
                answers=answers)


def witness(event: dict[str, Any], timestamp: int, frame_id: str) -> dict[str, Any]:
    return dict(start_ms=timestamp, end_ms=timestamp+1, summary_ja=event['summary_ja'],
                evidence_frame_ids=[frame_id])


def sample_range(lo: int, hi: int, duration: int) -> list[int]:
    if hi < lo:
        return []
    points = sorted({t for t in (lo, hi, *range(lo, hi+1, 500)) if 0 <= t < duration})
    if len(points) <= 8:
        return points
    return [points[round(i*(len(points)-1)/7)] for i in range(8)]


def timing_windows(event: dict[str, Any], group: dict[str, Any], mode: str,
                   observations: list[dict[str, Any]], duration: int) -> dict[str, list[int]]:
    if mode == 'intra_event_beat':
        anchor = int(group['members'][0]['source_ms'][0])
        if group['kind'] == 'callback' and anchor > event['end_ms']+4000:
            return {}
        points = sample_range(max(event['start_ms'], anchor-3000),
                              min(event['end_ms']-1, anchor+500), duration)
        return {'beat': points} if points else {}
    if mode not in ('event_span', 'event_end', 'event_both'):
        return {}
    lo = event['start_ms']
    hi = event['end_ms']-1
    before = max((o['source_ms'] for o in observations if o['source_ms'] < lo), default=max(0, lo-3500))
    after = min((o['source_ms'] for o in observations if o['source_ms'] > hi), default=min(duration-1, hi+3500))
    inside = event['observations']
    first = inside[0] if inside else {}
    last_before = next((o for o in reversed(observations) if o['source_ms'] == before), {})
    # A different timed visual state and disappearance of a witnessed UI string jointly bound UI onset.
    skip_onset = (lo-before <= 1500 and first.get('activity') == 'menu'
                  and first.get('dialogue_role') == 'ui' and bool(first.get('screen_text_ja'))
                  and last_before.get('activity') in ('combat', 'traversal')
                  and last_before.get('dialogue_role') == 'none')
    windows = {}
    if mode != 'event_end' and not skip_onset:
        windows['onset'] = sample_range(max(before, lo-3500), lo+500, duration)
    if mode != 'event_span':
        windows['end'] = sample_range(max(0, hi-500), min(after, hi+3500), duration)
    return windows


def labeled_image(source: str, frame: dict[str, Any], folder: Path) -> Path:
    original = Path(frame['path'])
    label = f'{frame["id"]} | {frame["source_ms"] / 1000:.3f}s'
    identity = digest([VERSION, source, label, hashlib.sha256(original.read_bytes()).hexdigest()])
    path = folder/f'{identity}.png'
    if not path.exists():
        with Image.open(original) as image:
            result = Image.new('RGB', (image.width, image.height+24))
            result.paste(image.convert('RGB'), (0, 24))
            ImageDraw.Draw(result).text((8, 5), label, fill='white')
            folder.mkdir(parents=True, exist_ok=True)
            with NamedTemporaryFile(dir=folder, suffix='.png', delete=False) as handle:
                temporary = Path(handle.name)
            try:
                result.save(temporary)
                temporary.replace(path)
            finally:
                temporary.unlink(missing_ok=True)
    return path


def parse_timing(value: dict[str, Any], frames: list[dict[str, Any]]) -> dict[str, Any]:
    labels = value.get('labels', [])
    lookup = {row['frame_id']: row['state'] for row in labels}
    if (len(labels) != len(frames) or set(lookup) != {frame['id'] for frame in frames}
            or any(state not in ('visible', 'absent', 'unknown') for state in lookup.values())):
        return dict(status='invalid')
    positives = [frame for frame in frames if lookup[frame['id']] == 'visible']
    if not positives:
        return dict(status='unknown' if 'unknown' in lookup.values() else 'contradicted')
    first, last = positives[0], positives[-1]
    if any(lookup[frame['id']] == 'absent' for frame in frames
           if first['source_ms'] < frame['source_ms'] < last['source_ms']):
        return dict(status='unknown')
    result = dict(status='visible', start_ms=first['source_ms'], end_ms=last['source_ms']+1,
                  evidence_frame_ids=list(dict.fromkeys([first['id'], last['id']])))
    left = next((f for f in reversed(frames) if f['source_ms'] < first['source_ms'] and lookup[f['id']] == 'absent'), None)
    right = next((f for f in frames if f['source_ms'] > last['source_ms'] and lookup[f['id']] == 'absent'), None)
    if left:
        result['onset_bracket_ms'] = [left['source_ms'], first['source_ms']]
    if right:
        result['end_bracket_ms'] = [last['source_ms'], right['source_ms']]
    return result


def inspect_timing(run: Any, event: dict[str, Any], quote: str, windows: dict[str, list[int]],
                   folder: Path) -> dict[str, Any]:
    from .editorial_gameplay_references import enum, obj

    frames = {t: run.frame(t) for t in sorted({t for points in windows.values() for t in points})}
    if not frames:
        return {}
    images = [labeled_image(run.SID, frame, folder/'reference-labeled-frames') for frame in frames.values()]
    rows = [dict(image_index=i, frame_id=frame['id'], source_ms=t)
            for i, (t, frame) in enumerate(frames.items(), 1)]
    job = dict(operation='ground-gameplay-reference-timing', model='gpt-6-luna', reasoning_effort='low',
               images=[str(path) for path in images],
               schema=obj(labels=dict(type='array', minItems=len(rows), maxItems=len(rows),
                                      items=obj(frame_id=enum(f['id'] for f in frames.values()),
                                                state=enum(('visible', 'absent', 'unknown'))))),
               prompt='Label every supplied frame for the specific target event or quoted sub-beat. '
                      'Visible needs direct evidence in that image. Unknown covers ambiguity. '
                      'Use the on-image frame IDs. Do not infer timing between samples.\n'
                      + encode(dict(event=event['summary_ja'], sub_beat_quote=quote, frames=rows,
                                    windows=windows)))
    target = folder/'timing'/digest([VERSION, run.SID, job['schema'], job['prompt'],
                                     [path.name for path in images]])[:24]
    value = run.inspect(job, target)
    if len(value.get('labels', [])) != len(frames) or (
            {label['frame_id'] for label in value['labels']} != {frame['id'] for frame in frames.values()}):
        return {role: dict(status='invalid') for role in windows}
    states = {label['frame_id']: label for label in value['labels']}
    return {role: parse_timing(dict(labels=[states[frames[t]['id']] for t in points]),
                               [frames[t] for t in points]) for role, points in windows.items()}


def resolve_graph_references(run: Any, packet: dict[str, Any], graph: dict[str, Any],
                             groups: list[dict[str, Any]], folder: Path, *,
                             refine: bool = True, split: bool = False) -> list[dict[str, Any]]:
    events = index_events(packet, graph)
    by_id = {event['id']: event for event in events}
    frame_times = {frame['id']: frame['source_ms'] for frame in packet['frames']}
    observations = sorted((dict(row, source_ms=frame_times[row['frame_id']])
                           for row in packet['connected_episode_observations'] if row['frame_id'] in frame_times),
                          key=lambda row: row['source_ms'])

    def match_one(item: tuple[int, dict[str, Any]]) -> dict[str, Any]:
        i, group = item
        start = group['scope_ms'][0]
        preceding = [dict(quote=' '.join(member['quote'] for member in other['members'])[:320],
                          scope_ms=other['scope_ms'])
                     for other in groups[:i-1] if 0 <= start-other['scope_ms'][1] <= 30000][-2:]
        return match_event(run, group, shortlist(group, events), folder/'graph-matches'/f'{i:05}',
                           packet.get('reference_facts', [])[:8], preceding, split=split)

    with ThreadPoolExecutor(max_workers=DECIDER_WORKERS) as pool:
        decisions = list(pool.map(match_one, enumerate(groups, 1)))

    jobs: dict[str, tuple[dict[str, Any], str, dict[str, list[int]]]] = {}
    refs = []
    for i, (group, decision) in enumerate(zip(groups, decisions, strict=True), 1):
        event = by_id.get(decision['pick'])
        if event is None:
            continue
        mode = decision['timing']
        quote = ' '.join(row['quote'] for row in group['members']) if mode == 'intra_event_beat' else ''
        frame_id = event['first_frame_id']
        if frame_id not in frame_times:
            raise ValueError('Gameplay event witness is absent from the bound source frames')
        timestamp = frame_times[frame_id]
        precision = 'coarse_event' if mode == 'intra_event_beat' else 'witness_only'
        if mode == 'intra_event_beat':
            terms = fragments(quote)
            hits = [m for m in event.get('sampled_moments', [])
                    if len(terms & fragments(m['summary_ja'])) >= 2]
            if len(hits) == 1:
                hit = hits[0]
                timed = next((f for f in packet['frames'] if f['source_ms'] == hit['source_ms']), None)
                if timed:
                    frame_id, timestamp, precision = timed['id'], timed['source_ms'], 'sampled_beat'
        windows = (timing_windows(event, group, mode, observations, run.DURATION)
                   if refine and precision != 'sampled_beat' else {})
        key = digest([event['id'], quote, windows if quote else 'event_edges']) if any(windows.values()) else ''
        if key:
            jobs.setdefault(key, (event, quote, windows))
            jobs[key][2].update(windows)
        decision['timing_job'] = key or None
        refs.append((key, dict(group, id=f'reference-{i:05}', event_ids=[event['id']],
                               moment=witness(event, timestamp, frame_id), timing_precision=precision)))

    def inspect_one(item: tuple[str, tuple[dict[str, Any], str, dict[str, list[int]]]]) -> tuple[str, dict[str, Any]]:
        key, (event, quote, windows) = item
        return key, inspect_timing(run, event, quote, windows, folder)

    with ThreadPoolExecutor(max_workers=DECIDER_WORKERS) as pool:
        timings = dict(pool.map(inspect_one, jobs.items()))
    for key, reference in refs:
        if not key:
            continue
        valid = {role: value for role, value in timings[key].items() if value.get('status') == 'visible'}
        if not valid:
            continue
        if 'beat' in valid:
            first = last = valid['beat']
            reference['timing_precision'] = 'sampled_beat'
        else:
            first = valid.get('onset') or valid['end']
            last = valid.get('end') or first
            reference['timing_precision'] = 'sampled_span'
        if first['start_ms'] >= last['end_ms']:
            reference['timing_precision'] = 'witness_only'
            continue
        reference['moment'].update(start_ms=first['start_ms'], end_ms=last['end_ms'],
                                   evidence_frame_ids=list(dict.fromkeys([
                                       first['evidence_frame_ids'][0], last['evidence_frame_ids'][-1]])))
        for role, field in (('onset', 'onset_bracket_ms'), ('end', 'end_bracket_ms')):
            result = valid.get(role) or valid.get('beat', {})
            if field in result:
                reference[field] = result[field]
    links = [ref for _, ref in refs]
    write_json_artifact(folder/'diagnostics.json', dict(version=VERSION, decisions=decisions, timings=timings), indent=2)
    run.save(folder/'validated.json', dict(source_id=run.SID, references=links, groups=len(groups), version=VERSION))
    return links
