"""Semantic connections across transcript objects; never acoustic cut authority."""
from typing import Any


THOUGHT_POLICY = """Group supplied approximate transcript passages into local coherent spoken thoughts.
Questions and their answers, an introduced list, a comparison and its conclusion, and a reaction
and its spoken explanation can cross text-object boundaries. Identify those relationships from
the actual words; do not treat every menu topic or long conversation as one indivisible thought.
Each thought is a local spoken completion unit, not a file-wide topic. If unrelated remarks
intervene before the speaker returns to an earlier idea, make separate local thoughts and a
callback from the later thought to the earlier thought. Use the supplied timestamps to distinguish
a continued utterance from a later return; elapsed time alone is not a mandatory split threshold.
Callbacks require a specific spoken connection (such as answering, correcting or explicitly
referring back), not merely the same subject. Summarize that connection briefly in meaning_ja.
Use an empty callbacks list when none are supported. Each thought must own consecutive passages
in chronological source order; do not wrap intervening thoughts inside a spanning group.
Do not infer unheard completion. Mark uncertainty or an open source edge explicitly. Each passage
must occur once in the groups. These groups describe meaning, not exact word timings or mandatory
retention. A callback does not require keeping the intervening footage. Use Japanese summaries,
without invented words or corrected game terms.
"""


def thought_input(source_id: str, rows: list[dict[str, Any]]) -> dict[str, Any]:
    """Project meaning-only inputs without changing stored timing or diagnostics."""
    return dict(source_id=source_id, passages=[
        {key: row[key] for key in ('id', 'text', 'start_ms', 'end_ms')} for row in rows])


def thought_schema(rows: list[dict[str, Any]]) -> dict[str, Any]:
    fields = dict(id=dict(type='string'), member_ids=dict(type='array', minItems=1,
        items=dict(type='string', enum=[r['id'] for r in rows])), meaning_ja=dict(type='string'),
        status=dict(type='string', enum=['complete', 'open', 'uncertain']))
    item = dict(type='object', properties=fields, required=list(fields), additionalProperties=False)
    callback_fields = dict(later_thought_id=dict(type='string'), earlier_thought_id=dict(type='string'),
                           meaning_ja=dict(type='string'))
    callback = dict(type='object', properties=callback_fields, required=list(callback_fields), additionalProperties=False)
    return dict(type='object', properties=dict(thoughts=dict(type='array', items=item),
                                             callbacks=dict(type='array', items=callback)),
                required=['thoughts', 'callbacks'], additionalProperties=False)


def validate_callbacks(value: dict[str, Any], groups: list[dict[str, Any]]) -> list[dict[str, str]]:
    """Validate saved callback metadata; legacy downstream consumers still receive groups only."""
    refs = {group['id']: group for group in groups}
    seen: set[tuple[str, str]] = set()
    output = []
    for link in value.get('callbacks', []):
        later, earlier = link['later_thought_id'], link['earlier_thought_id']
        if later not in refs or earlier not in refs or later == earlier:
            raise ValueError('Callback must reference two distinct existing thoughts')
        if refs[earlier]['end_ms'] > refs[later]['start_ms']:
            raise ValueError('Callback must refer backward to an earlier, non-overlapping thought')
        if (later, earlier) in seen or not link['meaning_ja'].strip():
            raise ValueError('Callback needs a unique reference pair and its spoken connection')
        seen.add((later, earlier))
        output.append(dict(later_thought_id=later, earlier_thought_id=earlier, meaning_ja=link['meaning_ja']))
    return output


def validate_thoughts(value: dict[str, Any], rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    refs = {r['id']: r for r in rows}
    positions = {r['id']: index for index, r in enumerate(sorted(rows, key=lambda r: (r['start_ms'], r['end_ms'])))}
    seen: set[str] = set()
    names: set[str] = set()
    output = []
    for group in value['thoughts']:
        ids = group['member_ids']
        if group['id'] in names or not ids or len(set(ids)) != len(ids) or set(ids) - refs.keys() or seen.intersection(ids):
            raise ValueError('Thought grouping has duplicate, missing or foreign passage ownership')
        members = [refs[i] for i in ids]
        if members != sorted(members, key=lambda r: (r['start_ms'], r['end_ms'])):
            raise ValueError('Thought member passages must be chronological')
        # New callback-aware outputs have local ownership. Historical comparison
        # artifacts remain readable without retroactively changing their grouping.
        if 'callbacks' in value and [positions[i] for i in ids] != list(
                range(positions[ids[0]], positions[ids[-1]] + 1)):
            raise ValueError('Local thoughts cannot skip intervening passages; use a callback instead')
        if group['status'] not in {'complete', 'open', 'uncertain'} or not group['meaning_ja'].strip():
            raise ValueError('Thought context needs its meaning and epistemic status')
        output.append(dict(group, start_ms=min(r['start_ms'] for r in members),
                           end_ms=max(r['end_ms'] for r in members),
                           timing_authority='semantic_context_only_not_cut_timing'))
        seen.update(ids)
        names.add(group['id'])
    if seen != refs.keys():
        raise ValueError('Thought grouping must account for every supplied passage')
    validate_callbacks(value, output)
    return output
