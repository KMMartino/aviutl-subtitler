"""Separate literal recognition vocabulary from source-supported editorial facts."""
import re
from typing import Any
import unicodedata

from .source_term_collection import confirmed_source_terms


def public_term_candidates(snapshot: dict[str, Any], *, source_id: str) -> list[dict[str, Any]]:
    """Bind an explicitly selected saved game dictionary to this recognition run."""
    if snapshot.get('version') != 1 or snapshot.get('status') != 'complete' or not snapshot.get('game_title'):
        raise ValueError('Expected a completed public game terminology snapshot')
    rows = []
    for term in snapshot['entries']:
        spelling = term['spelling']
        if not isinstance(spelling, str) or not spelling.strip() or len(spelling) > 40:
            raise ValueError('Invalid public terminology spelling')
        for evidence in term['evidence']:
            if evidence['spelling'] != spelling or not evidence['source_url'].startswith('https://'):
                raise ValueError('Public term requires matching source evidence')
            reading = evidence['reading']
            if reading and not re.fullmatch(r'[ぁ-ゖァ-ヺー]+', reading):
                continue
            kind = evidence['kind']
            category = ('person' if kind in ('character', 'enemy') else 'place' if kind == 'location'
                        else 'game_concept')
            rows.append(dict(term=spelling, reading=reading, reading_status='public_reading' if reading else 'not_collected',
                source_url=evidence['source_url'], source_id=source_id, category=category,
                provenance='public_reference', status='confirmed', vocabulary_version=2))
    return rows


def _kana_reading(readings: set[str]) -> str:
    normalized = {''.join(chr(ord(c) - 96) if 'ァ' <= c <= 'ヶ' else c
                          for c in unicodedata.normalize('NFKC', reading)) for reading in readings}
    return next(iter(normalized)) if len(normalized) == 1 else ''


def enrich_recognition_terms(visual: list[dict[str, Any]], public: list[dict[str, Any]], *,
                             visual_candidates: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Add same-spelling readings and repair candidates without changing primary keywords."""
    attested = {rows[0]['term'] for rows in recognition_candidates(visual_candidates).values()}
    sources: dict[str, list[dict[str, Any]]] = {}
    for row in public:
        if row['reading']:
            sources.setdefault(row['term'], []).append(row)
    readings = {}
    for term, rows in sources.items():
        reading = _kana_reading({row['reading'] for row in rows})
        if reading:
            readings[term] = dict(reading=reading, reading_status='public_reading',
                                  reading_source_urls=sorted({row['source_url'] for row in rows}))
    enriched = [dict(row, **readings[row['term']]) if not row['reading'] and row['term'] in readings
                and row['reading_status'] != 'printed_kana_gloss' else row for row in visual]
    for term, rows in sources.items():
        if term not in attested and term in readings and all(row['category'] == 'person' for row in rows):
            enriched.append(dict(rows[0], **readings[term], persistence='file', recognition_vetted=True))
    return enriched


def vocabulary_products(candidates: list[dict[str, Any]], literals: list[dict[str, Any]],
                        frames: list[dict[str, Any]], *, source_id: str,
                        broad_collection: bool = False) -> list[dict[str, Any]]:
    useful = candidates if broad_collection else [
        c for c in candidates if c['useful_for_recognition'] and c['category'] != 'ordinary']
    entries = confirmed_source_terms(useful, literals, frames, source_id=source_id)
    text = {r['frame_id']: r['legible_text'] for r in literals}
    for entry in entries:
        candidate = next(c for c in useful if c['surface'].strip() == entry['term']
                         and entry['evidence_frame_id'] in c['evidence_frame_ids'])
        entry.update(category=candidate['category'], persistence=candidate['persistence'],
                     vocabulary_version=2)
        quote = candidate['definition_quote'].strip()
        definition = candidate['definition_ja'].strip()
        if definition and quote and quote in text[entry['evidence_frame_id']]:
            entry.update(definition_ja=definition, definition_quote=quote)
    return entries


def recognition_candidates(entries: list[dict[str, Any]]) -> dict[str, list[dict[str, Any]]]:
    """Collect evidence by attested spelling and detach an explicitly printed kana gloss."""
    groups: dict[str, list[dict[str, Any]]] = {}
    for row in entries:
        term = row['term']
        gloss = re.fullmatch(r'(.+[\u4e00-\u9fff]|[\u4e00-\u9fff])【([ぁ-ゖー]+)】', term)
        if gloss:
            term, reading = gloss.groups()
            row = dict(row, term=term, observed_surface=row['term'], reading=reading,
                       reading_status='printed_kana_gloss')
        groups.setdefault(term, []).append(row)
        if not gloss:
            # A verified full label also attests its bracketed name. Offer the
            # shorter form to the reviewer independently of the surrounding UI.
            short_forms = re.findall(r'【([^】]{2,})】', term)
            qualifier = re.fullmatch(r'([^（）]{2,})（[^（）]+）', term)
            if qualifier:
                short_forms.append(qualifier[1])
            for short in short_forms:
                groups.setdefault(short, []).append(dict(
                    row, term=short, observed_surface=term, definition_ja='', definition_quote=''))
    return {f't{i:04}': groups[term] for i, term in enumerate(sorted(groups))}


def vet_recognition_terms(groups: dict[str, list[dict[str, Any]]],
                          decisions: dict[str, dict[str, str]]) -> list[dict[str, Any]]:
    """Use a vetted, attested headword and preserve the evidence times of merged variants."""
    if decisions.keys() != groups.keys():
        raise ValueError('Vetting must account for every candidate')
    kept: dict[str, list[dict[str, Any]]] = {}
    invalid = []
    for key, decision in decisions.items():
        action, target = decision['action'], decision['canonical_id']
        if action == 'discard' and not target:
            continue
        if action in ('file', 'local') and target == key:
            kept.setdefault(key, []).extend(groups[key])
        elif action == 'merge' and target != key and decisions.get(target, {}).get('action') in ('file', 'local'):
            kept.setdefault(target, []).extend(groups[key])
        else:
            target_action = decisions.get(target, {}).get('action', 'missing')
            invalid.append(f'{key}: action={action}, canonical_id={target!r} (target action={target_action})')
    if invalid:
        raise ValueError('Invalid glossary decisions: ' + '; '.join(invalid))
    result = []
    for key, entries in sorted(kept.items()):
        # When vetting has already identified a state label and its bare name
        # as the same term, prefer the attested name with no display suffix.
        label = groups[key][0]['term']
        bare = label.removesuffix('状態')
        term = bare if bare != label and any(e['term'] == bare for e in entries) else label
        printed = {e['reading'] for e in entries if e['term'] == term and e['reading_status'] == 'printed_kana_gloss'}
        reading = _kana_reading(printed)
        seen: set[str] = set()
        for entry in sorted(entries, key=lambda row: (row['term'] != term, not row.get('definition_ja'))):
            identity = entry['evidence_frame_id']
            if identity in seen:
                continue
            seen.add(identity)
            row = dict(entry, observed_surface=entry.get('observed_surface', entry['term']), term=term,
                       reading=reading, reading_status='printed_kana_gloss' if reading else 'not_collected',
                       persistence=decisions[key]['action'], recognition_vetted=True)
            if entry['term'] != term:
                row.pop('definition_ja', None)
                row.pop('definition_quote', None)
            result.append(row)
    return result


def editorial_references(entries: list[dict[str, Any]], *, source_id: str,
                         scope_ms: tuple[int, int]) -> list[dict[str, Any]]:
    """Bare spellings have already served their purpose in transcription."""
    a, b = scope_ms
    result = []
    seen = set()
    # Prefer an explanatory source quote over a repeated bare speaker label.
    for entry in sorted(entries, key=lambda e: len(e.get('definition_quote','')), reverse=True):
        if (entry.get('source_id') != source_id or entry.get('status') != 'confirmed'
                or entry.get('provenance') != 'machine_collected' or not entry.get('definition_ja')):
            continue
        lo, hi = entry['evidence_scope_ms']
        if entry.get('persistence') != 'file' and not (lo < b+30000 and hi > a-30000):
            continue
        key = entry['term']
        if key in seen:
            continue
        seen.add(key)
        result.append(dict(term=entry['term'], meaning_ja=entry['definition_ja'],
                           evidence_frame_id=entry['evidence_frame_id']))
    return result
