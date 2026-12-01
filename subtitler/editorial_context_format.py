"""Lossless prompt records and shared, locally validated schema definitions."""
from collections import Counter
from copy import deepcopy
import json
from typing import Any

from .errors import SubtitlerError


FORMAT_POLICY = """The supplied packet uses lossless shared records. Resolve record_ref through
record_registry; shared values can be records, lists or text. A registry key is not an output
evidence ID. Use original id/frame_id values for citations. Terminology entry_defaults apply to every entry. Voice cut envelope
overrides extend their corresponding protected_audio record; native and padded ends remain distinct.
An object with row_defaults and rows represents the original list: merge row_defaults into each row.
These are shared representations of the same evidence, not summaries or weakened timing authority.
"""

TABLE_POLICY = """A record table {columns:[...],rows:[[...],...]} represents objects: pair each
column name with the corresponding row value. All values and evidence IDs retain their meaning.
Resolve nested record_ref and row_defaults normally. Table rows are records, not new observations.
"""


def planner_records(value: Any) -> dict[str, Any]:
    """Use lossless column tables only where they reduce serialized context."""
    def table(x: Any) -> Any:
        if isinstance(x, dict):
            return {k: table(v) for k, v in x.items()}
        if not isinstance(x, list):
            return x
        rows = [table(v) for v in x]
        if len(rows) < 3 or not all(isinstance(v, dict) for v in rows):
            return rows
        columns = list(rows[0])
        if not columns or not all(set(v) == set(columns) for v in rows):
            return rows
        candidate = dict(columns=columns, rows=[[row[k] for k in columns] for row in rows])
        def size(v: Any) -> int:
            return len(json.dumps(v, ensure_ascii=False, separators=(',', ':')))
        return candidate if size(candidate) < size(rows) else rows
    result = table(prompt_records(value))
    if restore_prompt_records(result) != value:
        raise SubtitlerError('Compact planner records changed source evidence')
    return result


def prompt_records(value: Any) -> dict[str, Any]:
    def factor(x: Any) -> Any:
        if isinstance(x, list):
            return [factor(y) for y in x]
        if not isinstance(x, dict):
            return x
        out = {k: factor(v) for k, v in x.items()}
        terms = out.get('terminology')
        if isinstance(terms, dict) and terms.get('entries'):
            rows = terms['entries']
            defaults = {k: rows[0][k] for k in rows[0] if all(r.get(k) == rows[0][k] for r in rows)}
            terms['entry_defaults'] = defaults
            terms['entries'] = [{k: v for k, v in r.items() if k not in defaults} for r in rows]
        if 'voice_cut_envelopes' in out and 'protected_audio' in out:
            voices = {r['id']: r for r in out['protected_audio']}
            out['voice_cut_envelope_overrides'] = [dict(id=r['id'], **{
                k: v for k, v in r.items() if k not in voices[r['id']] or voices[r['id']][k] != v
            }) for r in out.pop('voice_cut_envelopes')]
        for field, rows in list(out.items()):
            if (field == 'entries' or not isinstance(rows, list) or len(rows) < 3
                    or not all(isinstance(row, dict) for row in rows)):
                continue
            defaults = {k: v for k, v in rows[0].items()
                        if k not in {'id', 'frame_id', 'start_ms', 'end_ms', 'source_ms'}
                        and isinstance(v, (str, int, float, bool))
                        and all(k in row and row[k] == v for row in rows)}
            if defaults:
                shared = dict(row_defaults=defaults,
                              rows=[{k: v for k, v in row.items() if k not in defaults} for row in rows])
                if len(json.dumps(shared, ensure_ascii=False)) < len(json.dumps(rows, ensure_ascii=False)):
                    out[field] = shared
        return out

    factored = factor(value)
    counts: Counter[str] = Counter()

    def key(x: Any) -> str:
        return json.dumps(x, ensure_ascii=False, sort_keys=True)

    def count(x: Any) -> None:
        if isinstance(x, dict):
            if 'id' in x or 'frame_id' in x or len(key(x)) >= 256:
                counts[key(x)] += 1
            for y in x.values():
                count(y)
        elif isinstance(x, list):
            if len(key(x)) >= 256:
                counts[key(x)] += 1
            for y in x:
                count(y)
        elif isinstance(x, str) and len(key(x)) >= 256:
            counts[key(x)] += 1

    count(factored)
    lookup = {k: f'record-{i}' for i, (k, n) in enumerate(counts.items()) if n > 1}
    registry: dict[str, Any] = {}

    def visit(x: Any) -> Any:
        if isinstance(x, dict):
            signature = key(x)
            if signature in lookup:
                ref = lookup[signature]
                if ref not in registry:
                    registry[ref] = {k: visit(v) for k, v in x.items()}
                return {'record_ref': ref}
            return {k: visit(v) for k, v in x.items()}
        if isinstance(x, list):
            signature = key(x)
            if signature in lookup:
                ref = lookup[signature]
                if ref not in registry:
                    registry[ref] = [visit(y) for y in x]
                return {'record_ref': ref}
            return [visit(y) for y in x]
        if isinstance(x, str) and key(x) in lookup:
            ref = lookup[key(x)]
            registry[ref] = x
            return {'record_ref': ref}
        return x

    views = visit(factored)
    return dict(record_registry=registry, views=views)


def restore_prompt_records(value: dict[str, Any]) -> Any:
    def restore(x: Any) -> Any:
        if isinstance(x, list):
            return [restore(y) for y in x]
        if not isinstance(x, dict):
            return x
        if set(x) == {'record_ref'}:
            return restore(value['record_registry'][x['record_ref']])
        if set(x) == {'columns', 'rows'}:
            columns, rows = x['columns'], x['rows']
            if (not isinstance(columns, list) or len(set(columns)) != len(columns)
                    or not all(isinstance(k, str) for k in columns)
                    or not isinstance(rows, list)
                    or any(not isinstance(row, list) or len(row) != len(columns) for row in rows)):
                raise SubtitlerError('Invalid compact planner record table')
            return [restore(dict(zip(columns, row, strict=True))) for row in rows]
        if set(x) == {'row_defaults', 'rows'}:
            defaults = restore(x['row_defaults'])
            return [{**defaults, **row} for row in restore(x['rows'])]
        out = {k: restore(v) for k, v in x.items()}
        terms = out.get('terminology')
        if isinstance(terms, dict) and 'entry_defaults' in terms:
            defaults = terms.pop('entry_defaults')
            terms['entries'] = [{**defaults, **r} for r in terms['entries']]
        if 'voice_cut_envelope_overrides' in out:
            voices = {r['id']: r for r in out['protected_audio']}
            out['voice_cut_envelopes'] = [{**voices[r['id']], **r}
                                        for r in out.pop('voice_cut_envelope_overrides')]
        return out

    return restore(value['views'])


def compact_prompt_json(text: str) -> str:
    """Remove formatting whitespace from embedded JSON; preserve prose and JSON values."""
    decoder = json.JSONDecoder()
    parts: list[str] = []
    cursor = 0
    while cursor < len(text):
        positions = [p for token in ('{', '[') if (p := text.find(token, cursor)) >= 0]
        if not positions:
            parts.append(text[cursor:])
            break
        start = min(positions)
        parts.append(text[cursor:start])
        try:
            value, length = decoder.raw_decode(text[start:])
        except ValueError:
            parts.append(text[start])
            cursor = start + 1
        else:
            parts.append(json.dumps(value, ensure_ascii=False, separators=(',', ':')))
            cursor = start + length
    return ''.join(parts)


def expand_schema(schema: dict[str, Any]) -> dict[str, Any]:
    if not isinstance(schema, dict):
        raise SubtitlerError('Schema must be an object')
    definitions = schema.get('$defs', {})
    if not isinstance(definitions, dict):
        raise SubtitlerError('Schema definitions must be an object')

    def resolve(node: Any, stack: tuple[str, ...] = (), *, root: bool = False) -> Any:
        if not isinstance(node, dict):
            raise SubtitlerError('Schema definition must be an object')
        if '$ref' in node:
            ref = node['$ref']
            if set(node) != {'$ref'} or not isinstance(ref, str) or not ref.startswith('#/$defs/'):
                raise SubtitlerError('Only local standalone schema references are supported')
            name = ref[len('#/$defs/'):].replace('~1', '/').replace('~0', '~')
            if name not in definitions or name in stack:
                raise SubtitlerError('Missing or recursive schema reference')
            return resolve(definitions[name], stack + (name,))
        out = deepcopy(node)
        if '$defs' in out and not root:
            raise SubtitlerError('Schema definitions must be declared at the root')
        out.pop('$defs', None)
        if 'properties' in out:
            out['properties'] = {k: resolve(v, stack) for k, v in out['properties'].items()}
        if 'items' in out:
            out['items'] = resolve(out['items'], stack)
        if 'anyOf' in out:
            out['anyOf'] = [resolve(v, stack) for v in out['anyOf']]
        return out

    for name in definitions:
        resolve({'$ref': '#/$defs/' + name})
    return resolve(schema, root=True)


def compact_schema(schema: dict[str, Any]) -> dict[str, Any]:
    """Share identical large allowed-ID enums; preserve the complete output shape."""
    if '$defs' in schema:
        return deepcopy(schema)
    counts: Counter[str] = Counter()

    def visit(node: Any, replace: bool = False) -> Any:
        if isinstance(node, dict):
            signature = json.dumps(node, sort_keys=True)
            if isinstance(node.get('enum'), list) and len(signature) >= 256:
                if not replace:
                    counts[signature] += 1
                elif signature in names:
                    return {'$ref': '#/$defs/' + names[signature]}
            return {k: visit(v, replace) for k, v in node.items()}
        if isinstance(node, list):
            return [visit(v, replace) for v in node]
        return node

    visit(schema)
    names = {k: f'allowed_ids_{i}' for i, (k, n) in enumerate(counts.items()) if n > 1}
    result = visit(schema, True)
    if names:
        result['$defs'] = {name: json.loads(k) for k, name in names.items()}
    return result
