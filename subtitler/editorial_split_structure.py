"""Bounded factual analysis, independently verified links, then source ownership.

The expensive partitioner never classifies raw frames. Each boundary owns its
validation and repairs; a malformed link cannot invalidate an accepted partition.
"""
from bisect import bisect_right
from concurrent.futures import FIRST_EXCEPTION, Future, ThreadPoolExecutor, wait
from copy import deepcopy
import json
from pathlib import Path
import time
from typing import Any, Callable

from .editorial_concurrency import DECIDER_WORKERS, SOL_WORKERS
from .editorial_event_relationships import event_map_schema, resolve_event_map
from .editorial_thought_context import validate_thoughts

VERSION = 10
WINDOW_MS = 300_000
CONTEXT_MS = 45_000
LINK_DIRECTION_POLICY = ('Read links as A=from_id, B=to_id: A produces B; A responds to B; '
                         'A continues B; A explains B. The relation name describes A, not B.')


def link_questions() -> list[dict[str, Any]]:
    return [dict(type='choice', name='relationship', instructions=LINK_DIRECTION_POLICY+' '
        'Verify the proposed connection against the original ordered gameplay images and observations. '
        'Require specific evidence of both events and their stated relationship, not proximity, a fade, '
        'a broad combat label or a supplied explanation merely repeating its claim. '
        'supported requires affirmative evidence; contradicted requires incompatible observed facts; '
        'missing confirmation is unresolved. Sparse samples do not prove completion or absence. '
        'Do not evaluate cut benefit, understandability, mandatory retention or editorial value.',
        choices=[dict(value=k, description=k) for k in ('supported', 'contradicted', 'unresolved')])]


def windows(duration_ms: int) -> list[dict[str, Any]]:
    if duration_ms <= 0:
        raise ValueError('Positive source duration required')
    return [dict(index=i, core_ms=[a, min(a+WINDOW_MS, duration_ms)],
                 scope_ms=[max(0, a-CONTEXT_MS), min(a+WINDOW_MS+CONTEXT_MS, duration_ms)])
            for i, a in enumerate(range(0, duration_ms, WINDOW_MS))]


def intersect(rows: list[dict[str, Any]], scope: list[int]) -> list[dict[str, Any]]:
    return [r for r in rows if r['start_ms'] < scope[1] and r['end_ms'] > scope[0]]


def bind_members(thoughts: list[dict[str, Any]], speech: list[dict[str, Any]]) -> list[dict[str, Any]]:
    lookup = {r['id']: {k: r[k] for k in ('id', 'text', 'start_ms', 'end_ms')} for r in speech}
    return [dict(t, members=[lookup[i] for i in t['member_ids']]) for t in thoughts]


def project_evidence(lo: int, hi: int, thoughts: list[dict[str, Any]],
                     events: list[dict[str, Any]], boundaries: tuple[int, ...] = ()) -> dict[str, Any]:
    """Only member intervals and observed event samples establish local attribution."""
    members: list[dict[str, Any]] = []
    witnesses = []
    local_thoughts = []
    context: dict[str, list[Any]] = dict(thoughts=[], events=[])
    for t in intersect(thoughts, [lo, hi]):
        local = [m for m in t['members'] if max(m['start_ms'], lo) < min(m['end_ms'], hi)]
        members.extend(dict(m, thought_id=t['id'], crosses_edge=m['start_ms'] < lo or m['end_ms'] > hi)
                       for m in local)
        if lo <= t['start_ms'] and t['end_ms'] <= hi:
            local_thoughts.append({k: t[k] for k in ('id', 'member_ids', 'meaning_ja')})
        else:
            context['thoughts'].append(t)
    for e in intersect(events, [lo, hi]):
        contained = lo <= e['start_ms'] and e['end_ms'] <= hi
        if not contained:
            context['events'].append({k: e[k] for k in ('id', 'summary_ja', 'start_ms', 'end_ms')})
        samples = []
        for card in e.get('source_cards', []):
            points = [ms for ms in card['sample_ms'] if lo <= ms < hi]
            if not points:
                continue
            if len(points) == len(card['sample_ms']):
                sample = dict(id=card['id'], summary_ja=card['summary_ja'], sample_ms=points)
                edge = bisect_right(boundaries, points[0])
                if edge < len(boundaries) and boundaries[edge] <= points[-1]:
                    sample['observations'] = card.get('observations', [])
                samples.append(sample)
            else:
                # A single source card can itself span the edge. Its final outcome
                # belongs only to samples that actually show it.
                samples.extend(dict(id=m['frame_id'], summary_ja=m['summary_ja'], sample_ms=[m['source_ms']])
                               for m in card.get('observations', []) if lo <= m['source_ms'] < hi)
        if not samples:
            samples = [dict(id=m['source_card_id'], summary_ja=m['summary_ja'], sample_ms=[m['source_ms']])
                       for m in e.get('sampled_moments', []) if lo <= m['source_ms'] < hi]
        if contained or samples:
            witnesses.append(dict(id=e['id'], summary_ja=e['summary_ja'] if contained else
                                  ' / '.join(dict.fromkeys(c['summary_ja'] for c in samples)), samples=samples))
    return dict(members=members, local_thoughts=local_thoughts, events=witnesses, cross_owner_context=context)


def checked(run: Any, job: dict[str, Any], folder: Path,
            validate: Callable[[dict[str, Any]], dict[str, Any]]) -> dict[str, Any]:
    """Repair only this contract, preserving the rejected candidate and exact reason."""
    feedback = ''
    for attempt in range(3):
        target = folder if not attempt else folder/f'contract-{attempt}'
        candidate = run.inspect(dict(job, prompt=job['prompt']+feedback), target)
        try:
            result = validate(candidate)
        except ValueError as error:
            run.save(target/'validation-error.json', dict(error=str(error)))
            if attempt == 2:
                raise
            feedback = ('\nRepair this contract only. Previous output: '+json.dumps(candidate, ensure_ascii=False)
                        +'\nExact validation error: '+str(error))
        else:
            run.save(folder/'validated.json', result)
            return result
    raise AssertionError('Unreachable')


def resolve_cards(value: dict[str, Any], frames: list[dict[str, Any]],
                  window: dict[str, Any]) -> dict[str, Any]:
    result = resolve_event_map(dict(events=value['events'], links=[]), frames)
    if any(e['start_ms'] >= window['core_ms'][1] or e['end_ms'] <= window['core_ms'][0]
           for e in result['events']):
        raise ValueError('Event cards must intersect their core; context-only events belong to another window')
    events = result['events']
    if any(a['start_ms'] > b['start_ms'] or a['end_ms'] > b['start_ms']
           for a, b in zip(events, events[1:])):
        raise ValueError('Local activity cards must be chronological and nonoverlapping')
    for frame in frames:
        t = frame['source_ms']
        if window['core_ms'][0] <= t < window['core_ms'][1] and not any(
                e['start_ms'] <= t < e['end_ms'] for e in events):
            raise ValueError('Local activity cards omit core sample '+frame['id'])
    result['events'] = [dict(e, id=f'w{window["index"]:03}:{e["id"]}') for e in events]
    return result



LOCAL_ACTIVITY_POLICY = """Describe the chronological local activities in the supplied observations,
not a compressed story of their eventual purpose. Account for EVERY sampled frame with in_core=true
exactly once, including ordinary traversal, waiting and menus. Cards must be ordered and must not
overlap; frames with in_core=false are neighboring context, and every emitted card must span at least
one in_core=true sample (a card may extend into context only while that same activity is actually evidenced there).
Choose boundaries where the observed activity changes. Separate ordinary travel from a later
interaction, acquisition, dialogue or combat; do not backdate an event to its approach just because
they share a destination or narrative purpose. Preserve a distinctive approach, environmental reveal
or traversal action when evidenced, rather than flattening all movement into generic travel.
The summary must characterize the card's full span: do not describe a later highlight as though it
occupied earlier travel. Start at the first supplied sample supporting that activity and end at its
last supporting sample, before a different activity begins. Different activities can be related
without belonging to one card. Describe gameplay only, including on-screen character dialogue.
Do not split every strike, movement frame or incidental notification: summarize a continuing fight
or activity until a substantive change. Use actual first/last supplied frame IDs in chronological
order. These are sampled activity extents, not exact cut points or verified speech timing.
Use concise factual Japanese; retain material uncertainty without inventing an unseen resolution.
Do not judge importance, retention, removal, cut locations or relationships. Output events only.
"""


def extract_event_cards(run: Any, packet: dict[str, Any],
                        window: dict[str, Any], folder: Path,
                        reference_facts: list[dict[str, Any]]) -> dict[str, Any]:
    """Reusable canonical local stage; no consolidation or downstream selection."""
    from .editorial_context_format import TABLE_POLICY

    lo, hi = window['scope_ms']
    local_frames = [f for f in packet['frames'] if lo <= f['source_ms'] < hi]
    if not local_frames:
        raise ValueError('Event window has no visual evidence')
    refs = {f['id'] for f in local_frames}
    core_lo, core_hi = window['core_ms']
    evidence = dict(source_id=run.SID, **window,
        frames=[dict(id=f['id'], source_ms=f['source_ms'], in_core=core_lo <= f['source_ms'] < core_hi)
                for f in local_frames],
        observations=[o for o in packet['connected_episode_observations'] if o['frame_id'] in refs],
        reference_facts=reference_facts,
        limitations=['Sparse visual samples cannot establish an unobserved beat or exact transition time.'])
    # At most one card per sample; no arbitrary story-count cap can force phase merging.
    schema = event_map_schema([f['id'] for f in local_frames], len(local_frames))
    schema['properties'].pop('links')
    schema['required'].remove('links')
    job = dict(operation=f'source-event-cards-{window["index"]:03}', model='gpt-6-luna',
        reasoning_effort='high', timeout_sec=300, images=[], schema=schema,
        prompt=LOCAL_ACTIVITY_POLICY+'\n'+TABLE_POLICY+'\n'
        +json.dumps(run.planner_payload(evidence), ensure_ascii=False, separators=(',', ':')))
    return checked(run, job, folder, lambda v: resolve_cards(v, local_frames, window))


def core_owned_cards(cards: list[dict[str, Any]], frames: list[dict[str, Any]],
                     window: dict[str, Any]) -> list[dict[str, Any]]:
    """Project context-supported cards onto their unique collection core, not new timing."""
    core = [f for f in frames if window['core_ms'][0] <= f['source_ms'] < window['core_ms'][1]]
    projected = []
    for card in cards:
        owned = sorted([f for f in core if card['start_ms'] <= f['source_ms'] < card['end_ms']],
                       key=lambda f: f['source_ms'])
        if not owned:
            raise ValueError('Card owns no core sample: '+card['id'])
        first, last = owned[0], owned[-1]
        projected.append(dict(card, first_frame_id=first['id'], last_frame_id=last['id'],
            start_ms=first['source_ms'], end_ms=last['source_ms']+1,
            observed_extent_ms=[card['start_ms'], card['end_ms']],
            evidence_kind=('sampled_moment' if card['first_frame_id'] == card['last_frame_id']
                           else 'sampled_activity')))
    for frame in core:
        if sum(c['start_ms'] <= frame['source_ms'] < c['end_ms'] for c in projected) != 1:
            raise ValueError('Consolidation requires unique core ownership for '+frame['id'])
    return projected


def merge_schema(cards: list[dict[str, Any]], capacity: int) -> dict[str, Any]:
    refs = sorted({c[k] for c in cards for k in ('first_frame_id', 'last_frame_id')})
    schema = event_map_schema(refs, capacity)
    item = schema['properties']['events']['items']
    for key in ('first_frame_id', 'last_frame_id'):
        item['properties'].pop(key)
        item['required'].remove(key)
    # Required keys prevent one omitted card from forcing a full regeneration.
    schema['properties']['card_owners'] = dict(type='object',
        properties={c['id']: dict(type='string') for c in cards},
        required=[c['id'] for c in cards], additionalProperties=False)
    schema['required'].append('card_owners')
    return schema


def resolve_merge(value: dict[str, Any], cards: list[dict[str, Any]],
                  frames: list[dict[str, Any]], observations: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    descriptions = {o['frame_id']: ' '.join(dict.fromkeys(o[k] for k in ('ongoing_state_ja', 'instant_event_ja', 'screen_text_ja')
                                                           if o.get(k) and o[k] != 'なし' and
                                                           (k != 'screen_text_ja' or o.get('dialogue_role') == 'character_subtitle')))
                    for o in observations or []}

    def timed_card(card: dict[str, Any]) -> dict[str, Any]:
        inside = sorted((f for f in frames if card['start_ms'] <= f['source_ms'] < card['end_ms']),
                        key=lambda f: f['source_ms'])
        return dict(id=card['id'], summary_ja=card['summary_ja'], sample_ms=[f['source_ms'] for f in inside],
                    observations=[dict(frame_id=f['id'], source_ms=f['source_ms'], summary_ja=descriptions[f['id']])
                                  for f in inside if descriptions.get(f['id'])])

    lookup = {c['id']: c for c in cards}
    if len(lookup) != len(cards):
        raise ValueError('Source card identities must be unique')
    owners = value['card_owners']
    if owners.keys() != lookup.keys():
        raise ValueError('Card ownership keys differ from input cards')
    identities = {e['id'] for e in value['events']}
    if set(owners.values()) != identities:
        raise ValueError('Card ownership refers to missing events or leaves an event without source evidence')
    events = []
    for event in value['events']:
        refs = [ref for ref in lookup if owners[ref] == event['id']]
        owned = [lookup[ref] for ref in refs]
        first, last = min(owned, key=lambda c: c['start_ms']), max(owned, key=lambda c: c['end_ms'])
        uncovered = next((f for f in frames if first['start_ms'] <= f['source_ms'] < last['end_ms']
                          and not any(c['start_ms'] <= f['source_ms'] < c['end_ms'] for c in owned)), None)
        if uncovered is not None:
            raise ValueError('Merged event '+event['id']+' crosses a sample it does not own: '+uncovered['id'])
        moments = [dict(source_card_id=c['id'], source_ms=c['start_ms'], summary_ja=c['summary_ja'])
                   for c in owned if c.get('evidence_kind') == 'sampled_moment'
                   or ('evidence_kind' not in c and c['first_frame_id'] == c['last_frame_id'])]
        events.append(dict(event, first_frame_id=first['first_frame_id'], last_frame_id=last['last_frame_id'],
            source_card_ids=refs, sampled_moments=moments,
            source_cards=[timed_card(c) for c in owned],
            evidence_kind=('sampled_moment' if first['first_frame_id'] == last['last_frame_id']
                           else 'sampled_activity')))
    result = resolve_event_map(dict(events=events, links=value['links']), frames)
    result['events'].sort(key=lambda e: (e['start_ms'], e['end_ms']))
    return result


def link_task(link: dict[str, Any], events: list[dict[str, Any]],
              packet: dict[str, Any]) -> dict[str, Any]:
    """Keep original citations and endpoint evidence within Decider's eight images."""
    lookup = {e['id']: e for e in events}
    endpoints = [lookup[link[k]] for k in ('from_id', 'to_id')]
    frames = sorted(packet['frames'], key=lambda f: f['source_ms'])
    by_id = {f['id']: f for f in frames}
    selected = list(dict.fromkeys(link['evidence_frame_ids']+
        [e[k] for e in endpoints for k in ('first_frame_id', 'last_frame_id')]))
    for event in endpoints:
        inside = [f for f in frames if event['start_ms'] <= f['source_ms'] < event['end_ms']]
        if inside and len(selected) < 8:
            middle = inside[len(inside)//2]['id']
            if middle not in selected:
                selected.append(middle)
    selected_frames = sorted([by_id[ref] for ref in selected], key=lambda f: f['source_ms'])
    if len(selected_frames) > 8:
        raise ValueError('Link evidence exceeds eight images')
    selected_ids = set(selected)
    return dict(kind='link', link=link, events=[{k: v for k, v in e.items() if k != 'source_cards'} for e in endpoints], frames=selected_frames,
        observations=[o for o in packet['connected_episode_observations'] if o['frame_id'] in selected_ids])


def partition_schema(boundaries: list[dict[str, Any]], duration_ms: int) -> dict[str, Any]:
    ref = dict(type='string', enum=[b['id'] for b in boundaries])
    props = dict(id=dict(type='string'), start_id=ref, end_id=deepcopy(ref),
        kind=dict(type='string', enum=['ordinary', 'wave_retries', 'boss_retries']),
        purpose_ja=dict(type='string'))
    item = dict(type='object', properties=props, required=list(props), additionalProperties=False)
    return dict(type='object', properties=dict(story_ja=dict(type='string'), units=dict(type='array',
        minItems=1, maxItems=max(1, len({b['source_ms'] for b in boundaries})-1), items=item)),
        required=['story_ja', 'units'], additionalProperties=False)



OWNERSHIP_GRANULARITY_POLICY = (
    'Use observed activity changes when choosing ownership edges. Ordinary traversal or waiting can have '
    'its own unit; do not absorb it into acquisition or combat merely to cover the timeline. '
    'Do not group activities merely because they occur consecutively. After a completed conversation, '
    'routine travel is a separate ownership activity unless a specific continuing thought or evidenced '
    'shared task makes them one coherent unit. A purpose that only lists unrelated phases in sequence '
    'does not establish coherence. Apply the same distinction to independent travel before or after '
    'combat or an interaction. Related phases of one task, such as obtaining something and reading its '
    'description, may share a unit.'
)


OWNERSHIP_PRESETS = {
    'shared_decision': (
        'Put adjacent footage under one owner when it requires a shared editing decision. '
        'Consider whether one editor needs to weigh the approach, action and payoff together to decide '
        'what to keep, especially when the outcome changes the value of the approach. '
        'An activity change, brief traversal, menu visit or small event is evidence within a unit '
        'when the surrounding material serves a common viewer expectation. Describe the full interval, '
        'including incidental footage the editor can omit. Split when a new independent episode begins '
        'or an independent stretch offers a separate editorial decision. Keep factual event boundaries '
        'and concrete scene changes available inside each unit.'
    ),
    'episode': (
        'Use an objective, encounter or self-contained episode as the ownership unit. Place a boundary '
        'when the objective resolves or a different one becomes dominant. Keep approaches, incidental detours, '
        'brief menus and exits with that episode when one editor can weigh them against the same outcome. '
        'A change of activity alone does not require another owner. Give independent sustained gameplay '
        'its own unit and describe all material in each unit, including parts an editor might omit.'
    ),
    'cutscene_anchored': (
        'Use a self-contained cutscene as its own ownership unit when the existing evidence supports its start '
        'and end. Keep a short in-game camera flourish with its gameplay episode unless it starts a distinct scene. '
        'Organize gameplay between these anchors into complete editing decisions, so the approach, action and payoff '
        'share an owner when they belong to the same goal. Split when a new independent goal or encounter begins. '
        'Use supplied legal boundaries and keep uncertain scene changes within a coherent unit. Describe the full '
        'owned interval, including incidental travel or waiting.'
    ),
}


def ownership_comparison_request(control: dict[str, Any], preset: str = 'shared_decision') -> dict[str, Any]:
    """Change only how the partitioner chooses which decisions share an owner."""
    policy, separator, evidence = control['prompt'].rpartition('\n')
    if not separator or policy.count(OWNERSHIP_GRANULARITY_POLICY) != 1:
        raise ValueError('Ownership comparison requires the canonical control prompt')
    revision = OWNERSHIP_PRESETS[preset]
    return dict(control,prompt=policy.replace(OWNERSHIP_GRANULARITY_POLICY,revision)+separator+evidence)


def partition_event_map(run: Any, packet: dict[str, Any], thoughts: list[dict[str, Any]],
                        event_map: dict[str, Any], folder: Path) -> dict[str, Any]:
    """Canonical ownership from an already checked factual activity map."""
    from .editorial_encounter_ownership import detect
    spans = detect(run, packet, event_map, folder/"fixed-passages")
    return partition_locked_gaps(run, packet, thoughts, event_map, folder, spans)


def partition_locked_gaps(run: Any, packet: dict[str, Any], thoughts: list[dict[str, Any]],
                          event_map: dict[str, Any], folder: Path,
                          spans: list[dict[str, Any]]) -> dict[str, Any]:
    """Partition ordinary activity around already verified scene and encounter spans."""
    from .editorial_context_format import TABLE_POLICY
    from .editorial_context_recovery import request_identity
    from .editorial_encounter_ownership import (
        GAP_POLICY, assemble, filter_gap_boundaries, fixed_partition, obj, validate_gap,
    )

    if any("members" not in t for t in thoughts):
        thoughts = bind_members(thoughts, packet["semantic_speech"])
    fixed, raw_gaps, boundaries = fixed_partition(spans, packet["boundaries"], run.DURATION)
    gaps = filter_gap_boundaries(raw_gaps, thoughts)
    scopes = [(choices[0]["source_ms"], choices[-1]["source_ms"]) for choices in gaps.values()]
    contexts = [project_evidence(lo, hi, thoughts, event_map.get('events', []),
                                 tuple(b['source_ms'] for b in choices[1:-1]))
                for (lo, hi), choices in zip(scopes, gaps.values(), strict=True)]
    for context in contexts:
        ids = {e['id'] for e in context['events'] + context['cross_owner_context']['events']}
        context['links'] = [link for link in event_map.get('links', [])
                            if link['from_id'] in ids or link['to_id'] in ids]
    summaries = [{k: r[k] for k in ("id", "kind", "purpose_ja")} for r in fixed]
    preceding = {r["end_ms"]: summary for r, summary in zip(fixed, summaries)}
    following = {r["start_ms"]: summary for r, summary in zip(fixed, summaries)}
    base = folder/"locked-partition"

    def partition(item: tuple[int, tuple[str, list[dict[str, Any]]]]) -> tuple[str, list[dict[str, Any]]]:
        index, (name, choices) = item
        lo, hi = scopes[index]
        context = contexts[index]
        target = base/f"gap-{index:03}"
        # A single factual summary can describe a forced owner directly. Multiple
        # activities still need a purpose covering the whole gap, even with fixed edges.
        facts = context["events"] or [m for m in context["members"] if not m["crosses_edge"]]
        if len(choices) == 2 and len(facts) <= 1:
            purpose = "固定区間外のゲームプレイ。"
            if facts:
                purpose = facts[0]["summary_ja" if context["events"] else "text"]
            rows = [dict(id="ordinary", start_id=choices[0]["id"], end_id=choices[-1]["id"],
                         kind="ordinary", purpose_ja=purpose)]
            run.save(target/"validated.json", {name: rows})
            return name, rows
        evidence = dict(source_id=run.SID, scope_ms=[lo, hi], editable_gaps={name: choices},
            preceding_locked=preceding.get(lo), following_locked=following.get(hi),
            event_map=dict(events=context["events"], links=context["links"]),
            local_members=context["members"], local_thoughts=context["local_thoughts"],
            cross_owner_context=context["cross_owner_context"], limitations=packet["limitations"])
        units = partition_schema(choices, hi-lo)["properties"]["units"]
        units["items"]["properties"]["kind"]["enum"] = ["ordinary"]
        job = dict(operation="ownership-around-scenes-and-encounters", model="gpt-6.1-terra",
            reasoning_effort="low", timeout_sec=600, images=[], schema=obj(**{name: units}),
            prompt=GAP_POLICY+" Attribute each proposed unit purpose only to members and sampled observations inside its own half-open interval. A card split between units is context; credit a specific action or line only where sampled.\n"+TABLE_POLICY+"\n"+json.dumps(
                run.planner_payload(evidence), ensure_ascii=False, separators=(",", ":")))
        result = checked(run, job, target/request_identity(dict(version=VERSION, job=job)),
                         lambda v: {name: validate_gap(name, choices, v[name])})
        return name, result[name]

    with ThreadPoolExecutor(max_workers=SOL_WORKERS) as pool:
        partitions = dict(pool.map(partition, enumerate(gaps.items())))
    result = assemble(dict(story_ja="", **partitions), fixed, gaps, boundaries, run.DURATION)
    purposes = [u["purpose_ja"] for u in result["units"]]
    if len(purposes) == 1:
        result["story_ja"] = purposes[0]
    else:
        job = dict(operation="ownership-story-summary", model="gpt-6.1-terra", reasoning_effort="low",
            timeout_sec=300, images=[], schema=obj(story_ja=dict(type="string", minLength=1)),
            prompt="Summarize the overall story in 2–3 concise Japanese sentences from the ordered unit purposes.\n"
            + json.dumps(purposes, ensure_ascii=False))
        def story(value: dict[str, Any]) -> dict[str, Any]:
            if not value["story_ja"].strip():
                raise ValueError("Supply a nonempty story summary")
            return value
        result["story_ja"] = checked(run, job, base/"story"/request_identity(job), story)["story_ja"]
    result['split_structure_version'] = VERSION
    result['event_map'] = event_map
    return result


def consolidation_request(run: Any, owned_cards: list[dict[str, Any]]) -> dict[str, Any]:
    """Build the canonical request for orchestration and fixed-input model comparisons."""
    from .editorial_context_format import TABLE_POLICY

    evidence = dict(source_id=run.SID, scope_ms=[0, run.DURATION], cards=owned_cards)
    job = dict(operation='source-event-consolidation', model='gpt-6.1-terra', reasoning_effort='low',
        timeout_sec=600, images=[], schema=merge_schema(owned_cards, len(owned_cards)),
        prompt='Consolidate local activity cards into a factual whole-source activity map.\n'+TABLE_POLICY+'\n'
        'Every sampled activity is represented, including ordinary traversal, waiting and menus. '
        'Merge only duplicate evidence or adjacent continuing parts of the SAME activity. '
        'Shared destination, narrative purpose or a setup/outcome relationship is not enough to merge. '
        'Keep travel, a distinctive approach, an interaction, acquisition, explanation and resumed travel separate '
        'when they describe different observed phases. A merged summary must accurately characterize its whole span. '
        'Cards are projected onto nonoverlapping collection cores: observed_extent_ms retains the wider context '
        'evidence, but event extents derive only from owned first/last frames. Across collection cores, join '
        'genuinely continuing activity; collection boundaries alone are not activity changes. '
        'Do not combine disjoint parts across intervening cards owned by another event. '
        'Intervals between samples are unresolved transition timing, not proof of an unseen activity or duration. '
        'A sampled_moment is an observation at one sampled instant, not a one-millisecond real-world duration. '
        'Preserve distinct momentary events; duplicate moments may combine, and a moment genuinely belonging '
        'to the same continuing activity may be included without losing its identity (code retains its source note). '
        'Assign EVERY required card_owners key to its final event ID. Every event must own at least one card. '
        'No target event count. Concise factual Japanese; no keep/remove decisions or mandatory dependencies. '
        'Do not invent outcomes/game mechanics or repeat irrelevant uncertainty. '
        'Code derives extents from assigned core cards, not observed_extent_ms; do not calculate endpoints. '
        'Connect distinct activities only with specific evidence, not proximity or fades. '
        +LINK_DIRECTION_POLICY+' Use links for actual responses, explanations, continuations or outcomes '
        'rather than broadening an event to contain related phases. All links are proposals for independent verification.\n'
        +json.dumps(run.planner_payload(evidence), ensure_ascii=False, separators=(',', ':')))
    return job


def build_structure(run: Any, frames: list[dict[str, Any]], observations: list[dict[str, Any]],
                    speech: dict[str, Any], *, stop_after_event_map: bool = False) -> dict[str, Any]:
    from .analysis_decisions import accepted_answers, classify
    from .terminology_products import editorial_references

    started = time.monotonic()
    folder = run.ROOT/'structure'
    packet = run.make_packet(0, run.DURATION, frames, observations, speech, {})
    thoughts_path = run.ROOT/'meaning/validated.json'
    thoughts = validate_thoughts(run.load(thoughts_path), speech['semantic_speech']) if thoughts_path.exists() else []
    if thoughts:
        thoughts = bind_members(thoughts, speech['semantic_speech'])
    references = packet.get('reference_facts', [])
    vocabulary_path = run.ROOT/'features/prepass.json'
    vocabulary = (json.loads(vocabulary_path.read_text(encoding='utf8'))['components']['terminology']['entries']
                  if vocabulary_path.exists() else None)

    def extract(window: dict[str, Any]) -> dict[str, Any]:
        lo, hi = window['scope_ms']
        facts = (editorial_references(vocabulary, source_id=run.SID, scope_ms=(lo, hi))
                 if vocabulary is not None else references)
        return extract_event_cards(run, packet, window,
                                   folder/'event-cards'/f'{window["index"]:03}', facts)

    with ThreadPoolExecutor(max_workers=run.BUDGET.luna_limit) as pool:
        parts = list(pool.map(extract, windows(run.DURATION)))
    cards = [e for part in parts for e in part['events']]
    run.save(folder/'event-cards/combined.json', dict(events=cards, version=VERSION))
    card_seconds = time.monotonic()-started
    if not cards:
        raise ValueError('No event evidence extracted; source partitioning cannot proceed')
    merge_started = time.monotonic()
    owned_cards = [card for window, part in zip(windows(run.DURATION), parts)
                   for card in core_owned_cards(part['events'], frames, window)]
    run.save(folder/'consolidation-cards.json', dict(events=owned_cards, version=VERSION,
        policy='Each source sample belongs to its collection core once. observed_extent_ms retains context evidence; '
               'first/last references own only the core. Sample gaps are not invented durations.'))
    if len(owned_cards) <= 180:
        job = consolidation_request(run, owned_cards)
        proposed = checked(run, job, folder/'event-consolidation', lambda v: resolve_merge(v, owned_cards, frames, observations))
    else:
        chunk_size = 120
        card_chunks = [owned_cards[i:i+chunk_size] for i in range(0, len(owned_cards), chunk_size)]

        def consolidate_chunk(pair: tuple[int, list[dict[str, Any]]]) -> dict[str, Any]:
            idx, chunk_cards = pair
            lo_ms = min(c['start_ms'] for c in chunk_cards)
            hi_ms = max(c['end_ms'] for c in chunk_cards)
            chunk_frames = [f for f in frames if lo_ms <= f['source_ms'] < hi_ms]
            chunk_job = dict(consolidation_request(run, chunk_cards),
                             operation=f'source-event-consolidation-{idx:03}')
            part = checked(run, chunk_job, folder/'event-consolidation'/f'chunk-{idx:03}',
                           lambda v: resolve_merge(v, chunk_cards, chunk_frames, observations))
            prefix = f'c{idx:02}-'
            id_map = {e['id']: prefix+e['id'] for e in part['events']}
            events = [dict(e, id=id_map[e['id']]) for e in part['events']]
            links = [dict(lk, from_id=id_map.get(lk['from_id'], lk['from_id']),
                          to_id=id_map.get(lk['to_id'], lk['to_id'])) for lk in part['links']]
            return dict(events=events, links=links)

        with ThreadPoolExecutor(max_workers=min(6, run.BUDGET.luna_limit)) as pool:
            chunk_results = list(pool.map(consolidate_chunk, enumerate(card_chunks)))
        proposed = dict(
            events=sorted([e for r in chunk_results for e in r['events']], key=lambda e: (e['start_ms'], e['end_ms'])),
            links=[lk for r in chunk_results for lk in r['links']],
        )
    merge_seconds = time.monotonic()-merge_started
    link_started = time.monotonic()

    def verify(item: tuple[int, dict[str, Any]]) -> dict[str, Any]:
        i, link = item
        task = link_task(link, proposed['events'], packet)
        response = classify(folder/'event-links'/f'{i:03}', task['frames'], link_questions(),
            json.dumps(run.model_values({k: v for k, v in task.items() if k != 'frames'}), ensure_ascii=False),
            repo=run.REPO, budget=run.BUDGET, model='pplx-decider-v1.2')
        answer = response['answers'][0]
        return dict(link=link, status=accepted_answers(response['answers']).get('relationship', 'unresolved'),
                    choice=answer.get('choice', 'unresolved'), confidence=answer.get('confidence', 0))

    with ThreadPoolExecutor(max_workers=DECIDER_WORKERS) as pool:
        checks = list(pool.map(verify, enumerate(proposed['links'])))
    # An unresolved check cannot establish that a proposed factual relationship is false.
    event_map = dict(proposed, links=[dict(c['link'], verification=c['status'])
                                      for c in checks if c['status'] != 'contradicted'])
    run.save(folder/'event-links/validated.json', dict(checks=checks,
        policy='Unresolved links remain explicitly proposed, not confirmed facts. '
               'Absent/unresolved links do not prove independence or permit a cut.'))
    run.save(folder/'event-map.json', event_map)
    link_seconds = time.monotonic()-link_started

    if stop_after_event_map:
        run.save(folder/'event-map-metrics.json', dict(version=VERSION, windows=len(parts), cards=len(cards),
            events=len(event_map['events']), links=len(event_map['links']),
            elapsed_sec=time.monotonic()-started,
            phases_sec=dict(event_cards=card_seconds, consolidation=merge_seconds, link_checks=link_seconds)))
        return dict(event_map=event_map)
    from .editorial_gameplay_references import collect_gameplay_references
    graph_first = getattr(run, 'CONFIG', {}).get('gameplay_reference_mode') == 'graph'
    # Both branches read the published inputs and write to separate request folders.
    def collect_references() -> tuple[list[dict[str, Any]], float]:
        branch_started = time.monotonic()
        links = collect_gameplay_references(run, packet, event_map, thoughts, folder/'gameplay-references',
                                            graph_first=graph_first)
        return links, time.monotonic()-branch_started

    def partition() -> tuple[dict[str, Any], float]:
        branch_started = time.monotonic()
        ownership = partition_event_map(run, packet, thoughts, event_map, folder)
        return ownership, time.monotonic()-branch_started

    fork_started = time.monotonic()
    pool = ThreadPoolExecutor(max_workers=2)
    try:
        reference_job = pool.submit(collect_references)
        if reference_job.done():
            reference_job.result()
        partition_job = pool.submit(partition)
        jobs: tuple[Future[Any], ...] = (reference_job, partition_job)
        done, _ = wait(jobs, return_when=FIRST_EXCEPTION)
        for future in done:
            future.result()
        references, reference_seconds = reference_job.result()
        result, partition_seconds = partition_job.result()
    finally:
        # Keep completed child artifacts and wait for running branches to finish writing.
        pool.shutdown(wait=True, cancel_futures=True)
    fork_join_seconds = time.monotonic()-fork_started

    result['gameplay_references'] = references
    run.save(folder/'validated.json', result)
    run.save(folder/'split-metrics.json', dict(version=VERSION, windows=len(parts), cards=len(cards),
        events=len(event_map['events']), proposed_links=len(checks),
        link_status_counts={status: sum(c['status'] == status for c in checks)
                            for status in ('supported', 'contradicted', 'unresolved')},
        units=len(result['units']), elapsed_sec=time.monotonic()-started,
        gameplay_reference_mode='graph' if graph_first else 'legacy',
        phases_sec=dict(event_cards=card_seconds, consolidation=merge_seconds, link_checks=link_seconds,
                        gameplay_references=reference_seconds,
                        partition=partition_seconds, fork_join=fork_join_seconds)))
    return result


