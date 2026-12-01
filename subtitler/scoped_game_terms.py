"""Feed confirmed local vocabulary into recognition retries."""

from typing import Any
from .glossary import GlossaryEntry


def scoped_term_hints(
    entries: list[dict[str, Any]],
    *,
    source_id: str,
    scope_ms: tuple[int, int],
    limit: int = 20,
    allow_user_supplied: bool = False,
    evidence_margin_ms: int = 0,
) -> list[GlossaryEntry]:
    a, b = scope_ms
    if not source_id or not 0 <= a < b or type(limit) is not int or not 1 <= limit <= 80:
        raise ValueError("Invalid vocabulary selection scope")
    if type(evidence_margin_ms) is not int or not 0 <= evidence_margin_ms <= 30000:
        raise ValueError("Vocabulary neighborhood must be bounded to thirty seconds")
    structured = [e for e in entries if e.get('vocabulary_version') == 2
                  and e.get('source_id') == source_id and e.get('status') == 'confirmed'
                  and e.get('provenance') == 'machine_collected']
    if structured:
        # Small dictionaries travel whole-file; large ones favor recurring terms and local evidence.
        count = len({e['term'] for e in structured})
        frequency: dict[str, int] = {}
        for entry in structured:
            frequency[entry['term']] = frequency.get(entry['term'], 0)+1
        def priority(entry: dict[str, Any]) -> tuple[Any, ...]:
            bounds = entry.get('evidence_scope_ms')
            local = bool(bounds and bounds[0] < b+evidence_margin_ms and bounds[1] > a-evidence_margin_ms)
            relevance = (not local, entry.get('category') not in ('person','place')) if entry.get(
                'recognition_vetted') else (entry.get('category') not in ('person','place'), not local)
            return (*relevance, len(entry['term']) > 8, -frequency[entry['term']], len(entry['term']), entry['term'])
        structured.sort(key=priority)
        entries = structured
        limit = 80
    else:
        count = 0
    selected: list[GlossaryEntry] = []
    seen: set[str] = set()
    for entry in entries:
        if entry.get("status") != "confirmed" or entry.get("source_id") != source_id:
            continue
        provenance = entry.get("provenance")
        if provenance != "machine_collected" and not (allow_user_supplied and provenance == "user_supplied"):
            continue
        bounds = entry.get('evidence_scope_ms')
        if not bounds or not 0 <= bounds[0] < bounds[1]:
            raise ValueError("Vocabulary needs bounded source evidence")
        term, reading = entry["term"], entry["reading"]
        if not isinstance(term, str) or not term.strip() or not isinstance(reading, str):
            raise ValueError("Confirmed term spelling missing or invalid reading")
        eligible = (entry.get('vocabulary_version') == 2
                    and (entry.get('persistence') == 'file' or (count <= 80 and not entry.get('recognition_vetted'))))
        local = bool(bounds and bounds[0] < b + evidence_margin_ms and bounds[1] > a - evidence_margin_ms)
        if (eligible or local) and term not in seen:
            description = "現在の音声で聞こえた場合の表記確認にだけ使用。"
            if reading.strip():
                description = f"読み「{reading}」。" + description
            selected.append(GlossaryEntry(term, description))
            seen.add(term)
            if len(selected) == limit:
                break
    return selected
