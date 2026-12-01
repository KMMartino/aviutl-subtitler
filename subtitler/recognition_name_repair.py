"""Find plausible name errors and splice a corroborating single-keyword result."""

from collections import defaultdict
from dataclasses import dataclass
import re
from typing import Any
import unicodedata

from .japanese_alignment import japanese_reading_units


@dataclass(frozen=True)
class NameCandidate:
    term: str
    start: int
    end: int
    distance: int


def morae(text: str) -> tuple[str, ...]:
    text = ''.join(chr(ord(c) + 96) if 'ぁ' <= c <= 'ゖ' else c for c in text)
    if not re.fullmatch(r'[ァ-ヺー]+', text):
        return ()
    return tuple(''.join(ch for ch in unicodedata.normalize('NFD', value) if not unicodedata.combining(ch))
                 for value in re.findall(r'[ァ-ヺ][ァィゥェォャュョヮ]?|ー', text))


def one_edit(left: tuple[str, ...], right: tuple[str, ...]) -> bool:
    if len(left) > len(right):
        left, right = right, left
    if len(left) == len(right):
        return sum(a != b for a, b in zip(left, right)) == 1
    if len(right) != len(left) + 1:
        return False
    first = next((i for i, (a, b) in enumerate(zip(left, right)) if a != b), len(left))
    return left[first:] == right[first+1:]


def name_candidates(text: str, terms: list[dict[str, Any]]) -> list[NameCandidate]:
    options: dict[tuple[str, ...], set[str]] = defaultdict(set)
    seen: set[str] = set()
    for entry in terms:
        term = entry['term']
        if term in seen or entry['category'] != 'person':
            continue
        seen.add(term)
        reading = entry['reading'] or ''.join(row['reading'] for row in japanese_reading_units(term))
        sounds = morae(reading)
        if len(sounds) >= 5:
            options[sounds].add(term)
    by_prefix: dict[tuple[str, ...], list[tuple[tuple[str, ...], str]]] = defaultdict(list)
    for sounds, names in options.items():
        if len(names) == 1:
            by_prefix[sounds[:3]].append((sounds, next(iter(names))))
    if not by_prefix:
        return []

    units = japanese_reading_units(text)
    candidates: list[NameCandidate] = []
    known_names = list(seen)
    longest = max(map(len, options))
    # Record complete recognized names once. Candidate spans inside those names
    # never trigger a retry for a similarly pronounced term.
    protected = [(m.start(), m.end()) for term in known_names for m in re.finditer(re.escape(term), text)]
    for i, first in enumerate(units):
        reading = ''
        for unit in units[i:]:
            reading += unit['reading']
            sounds = morae(reading)
            if not sounds or len(sounds) > longest + 1:
                break
            start, end = first['start_char'], unit['end_char']
            if len(sounds) < 4 or any(start < b and a < end for a, b in protected):
                continue
            if not all(c.isalnum() or c == 'ー' for c in text[start:end]):
                break
            matches = [(int(expected != sounds), term) for expected, term in by_prefix.get(sounds[:3], ())
                       if expected == sounds or one_edit(expected, sounds)]
            matches.sort()
            if matches and (len(matches) == 1 or matches[0][0] < matches[1][0]):
                distance, term = matches[0]
                candidates.append(NameCandidate(term, start, end, distance))
    return candidates


def retry_target(candidates: list[NameCandidate]) -> str | None:
    ranks: dict[str, int] = {}
    for candidate in candidates:
        ranks[candidate.term] = min(candidate.distance, ranks.get(candidate.term, 2))
    ordered = sorted(ranks, key=ranks.__getitem__)
    if not ordered or (len(ordered) > 1 and ranks[ordered[0]] == ranks[ordered[1]]):
        return None
    return ordered[0]


def corroborated_replacements(original: str, focused: str, candidates: list[NameCandidate],
                              target: str) -> list[NameCandidate]:
    # Exact neighboring characters must flank the focused spelling. Ignoring
    # punctuation allows the provider to repunctuate without granting edit scope.
    clean = ''.join(c for c in focused if c.isalnum())
    term = ''.join(c for c in target if c.isalnum())
    approved = []
    for spot in set(candidates):
        if spot.term != target:
            continue
        before = ''.join(c for c in original[:spot.start] if c.isalnum())[-5:]
        after = ''.join(c for c in original[spot.end:] if c.isalnum())[:5]
        if len(before) + len(after) >= 6 and clean.count(before + term + after) == 1:
            approved.append(spot)
    approved.sort(key=lambda spot: spot.start)
    if any(a.end > b.start for a, b in zip(approved, approved[1:])):
        return []
    return approved


def replace_names(text: str, spots: list[NameCandidate]) -> str:
    for spot in reversed(spots):
        text = text[:spot.start] + spot.term + text[spot.end:]
    return text
