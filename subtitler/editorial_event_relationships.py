"""Compact factual connections; never executable retention dependencies."""
from typing import Any


RELATION_KINDS = ('produces', 'responds_to', 'continues', 'explains')
EVENT_POLICY = """Describe a compact factual event map alongside ownership. Record meaningful
actions, interactions, reactions and outcomes, not every frame or routine movement. Connect events
only when evidence supports produces, responds_to, continues or explains; proximity alone is not
a connection. A rescue, acknowledgement and reward may be connected across fades. An internal
fade is not by itself a new meaningful activity. Use concise Japanese summaries and explanations,
with supplied frame IDs as evidence. Sampled extents are approximate, never exact cut boundaries.
Do not prescribe keep/remove decisions, required setup, value scores or mandatory dependencies.
Leave uncertain relationships absent rather than inventing causality or completion.
"""

RELATIONSHIP_PLANNING_POLICY = """Select whether an activity earns screen time before trimming its process.
Compare retaining a worthwhile activity with sufficient setup/outcome, an independently worthwhile
outcome alone, and omitting the whole activity including its introduction and conclusion. A state
change or a decision to do nothing need not survive merely because it happened or echoes a later
remark. Judge whether that later remark actually needs the earlier footage in the selected edit.
A retained intention needs enough fulfillment or resolution; an omitted intention creates no such
obligation. Do not leave a low-value conclusion as the sole remnant of an unestablished activity.
After an interruption, resumed purposeful action can establish a return without an announcement;
jumping straight to an activity's conclusion may fail even when its sentence is self-contained.
Judge neighboring retained scenes together. For a meaning gap compare restoring essential context
with omitting the dependent activity, rather than automatically restoring footage. Stop at the next
independently worthwhile scene; connected activities can receive different treatments.
event_context, episode roles and shared story describe evidence, not compulsory retention. A fade
supplies splice timing, not a reason for omission. Explain consequential choices in existing reasons
and episode_choices; no extra audit, obligatory narration or cut quota. Outside-owner events provide
context, not local edit authority.
Connections may run between an observed action, visible item/display, spoken observation and later
reaction. Consider those together even when they cross owners or have no explicit graph edge.
Use the most strongly supported relationship without requiring certainty; describe interpretations as
such rather than converting them into facts. When the later payoff is omitted, reassess whether its
earlier acquisition or introduction still earns time independently. Neither side is automatically kept.
Read each link with from_id as subject: A produces B, A responds to B, A continues B, A explains B.
Unresolved verification labels describe proposed connections, not established causal facts.
"""


def event_map_schema(frame_ids: list[str], capacity: int) -> dict[str, Any]:
    def obj(properties: dict[str, Any]) -> dict[str, Any]:
        return dict(type='object', properties=properties, required=list(properties), additionalProperties=False)
    text = dict(type='string')
    ref = dict(type='string', enum=frame_ids)
    return obj(dict(
        events=dict(type='array', maxItems=capacity, items=obj(dict(
            id=text, first_frame_id=ref, last_frame_id=ref,
            summary_ja=dict(type='string', maxLength=220)))),
        links=dict(type='array', maxItems=capacity*2, items=obj(dict(
            from_id=text, to_id=text, kind=dict(type='string', enum=list(RELATION_KINDS)),
            explanation_ja=dict(type='string', maxLength=180),
            evidence_frame_ids=dict(type='array', minItems=1, maxItems=3, items=ref))))))


def resolve_event_map(value: dict[str, Any], frames: list[dict[str, Any]]) -> dict[str, Any]:
    """Keep source references auditable without certifying sampled event edges."""
    lookup = {f['id']: f['source_ms'] for f in frames}
    events = []
    for row in value['events']:
        if not row['id'] or row['first_frame_id'] not in lookup or row['last_frame_id'] not in lookup:
            raise ValueError('Event identity or frame reference is invalid')
        a, b = lookup[row['first_frame_id']], lookup[row['last_frame_id']]
        if b < a or not row['summary_ja'].strip() or len(row['summary_ja']) > 220:
            raise ValueError('Event extent or summary is invalid')
        events.append(dict(row, start_ms=a, end_ms=b+1))
    identities = {e['id'] for e in events}
    if len(identities) != len(events):
        raise ValueError('Event identities must be unique')
    seen = set()
    for link in value['links']:
        key = (link['from_id'], link['to_id'], link['kind'])
        if (link['from_id'] not in identities or link['to_id'] not in identities
                or link['from_id'] == link['to_id'] or link['kind'] not in RELATION_KINDS
                or key in seen or not link['explanation_ja'].strip()
                or len(link['explanation_ja']) > 180 or not 1 <= len(link['evidence_frame_ids']) <= 3
                or any(ref not in lookup for ref in link['evidence_frame_ids'])):
            raise ValueError(f'Event connection {key!r} has invalid endpoints, duplicate identity or evidence')
        seen.add(key)
    return dict(events=events, links=value['links'], authority='sampled_factual_context_not_retention_rules')


def event_context(event_map: dict[str, Any], scope: list[float]) -> dict[str, Any]:
    """One hop only; do not copy the whole-source graph into every local packet."""
    a, b = scope
    local = {e['id'] for e in event_map['events'] if e['start_ms'] < b and e['end_ms'] > a}
    links = [link for link in event_map['links'] if link['from_id'] in local or link['to_id'] in local]
    needed = local | {link[key] for link in links for key in ('from_id', 'to_id')}
    events = [{key: event[key] for key in ('id', 'start_ms', 'end_ms', 'summary_ja',
                                               'evidence_kind', 'sampled_moments') if key in event}
              for event in event_map['events'] if event['id'] in needed]
    # Full evidence provenance stays in the source map; local summaries carry no hidden image citations.
    return dict(events=events, links=[{k: v for k, v in link.items() if k != 'evidence_frame_ids'} for link in links])
