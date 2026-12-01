"""Japanese reading targets with original-text ownership for CTC alignment."""
from __future__ import annotations

from functools import lru_cache
import re
from threading import local
from typing import Any
import unicodedata


@lru_cache(maxsize=1)
def _dictionary() -> Any:
    from sudachipy import Dictionary
    return Dictionary(dict='core')


_thread_state = local()


def _tokenizer() -> Any:
    # Sudachi's dictionary can supply separate tokenizers, but a tokenizer
    # instance cannot be used simultaneously by recognition workers.
    from sudachipy import SplitMode
    if not hasattr(_thread_state, 'tokenizer'):
        _thread_state.tokenizer = _dictionary().tokenizer(mode=SplitMode.A)
    return _thread_state.tokenizer


def japanese_reading_units(text: str) -> list[dict[str, Any]]:
    """Read in sentence context before constructing independently aligned units.

    A trailing sokuon belongs with the following consonant, even across a
    morphological boundary. Original spellings and offsets remain unchanged.
    """
    tokenizer = _tokenizer()
    units: list[dict[str, Any]] = []
    for morpheme in tokenizer.tokenize(text):
        surface = text[morpheme.begin():morpheme.end()]
        reading = morpheme.reading_form()
        if surface.isspace():
            reading = ''
        normalized = unicodedata.normalize('NFKC', surface)
        if re.fullmatch(r'[0-9]+', normalized):
            from num2words import num2words
            reading = ''.join(m.reading_form() for m in tokenizer.tokenize(num2words(int(normalized), lang='ja')))
        if morpheme.part_of_speech()[0] == '助詞':
            reading = {'は': 'ワ', 'へ': 'エ', 'を': 'オ'}.get(surface, reading)
        if (units and re.fullmatch('ー+', surface)
                and units[-1]['end_char'] == morpheme.begin()
                and any(unicodedata.category(c).startswith('L') and c != 'ー' for c in units[-1]['reading'])):
            # A detached long-vowel mark has no pronunciation by itself. Read it
            # with its adjacent lexical stem before romanization.
            units[-1].update(text=units[-1]['text'] + surface,
                             reading=units[-1]['reading'] + surface, end_char=morpheme.end())
        elif units and units[-1]['reading'].endswith('ッ') and not all(
                unicodedata.category(c).startswith(('P', 'Z')) for c in surface):
            units[-1].update(text=units[-1]['text'] + surface,
                             reading=units[-1]['reading'] + reading, end_char=morpheme.end())
        else:
            units.append(dict(text=surface, reading=reading,
                              start_char=morpheme.begin(), end_char=morpheme.end()))
    for unit in units:
        # A clipped utterance ends in a glottal stop, not the syllable "tsu".
        # Internal sokuon was already joined with the following consonant above.
        unit['reading'] = unit['reading'].rstrip('ッ')
    return units


def japanese_alignment_alternatives(text: str) -> dict[int, list[str]]:
    """Dictionary-backed candidates for sentence-final clipped adjectives.

    These are alternatives for acoustic comparison, not forced replacements of
    ordinary noun readings. Labels and recognized text stay unchanged.
    """
    from ctc_forced_aligner.text_utils import get_uroman_tokens
    units = japanese_reading_units(text)
    result = {}
    for index, unit in enumerate(units):
        surface = unit['text']
        following = units[index + 1]['text'] if index + 1 < len(units) else '。'
        if (not surface or not all('\u4e00' <= c <= '\u9fff' for c in surface)
                or not all(unicodedata.category(c).startswith('P') for c in following)):
            continue
        expanded = list(_tokenizer().tokenize(surface + 'い'))
        if (len(expanded) == 1 and expanded[0].part_of_speech()[0] == '形容詞'
                and expanded[0].reading_form().endswith('イ')):
            candidate = get_uroman_tokens([expanded[0].reading_form()[:-1]], 'jpn')[0]
            if candidate:
                result[index + 1] = [candidate]
    return result


def japanese_ownership_groups(text: str) -> list[list[int]]:
    """Anchor a clause-leading dependent fragment with its following content.

    Morphological units remain separate output labels, but a weakly articulated
    connective must not borrow an earlier utterance's sound. Do not bind across
    punctuation or turn a whole sentence into one compulsory speech region.
    Indices include the alignment target list's leading star.
    """
    morphology = {m.begin(): m.part_of_speech()[0:2] for m in _tokenizer().tokenize(text)}
    groups: list[list[int]] = []
    pending: list[int] = []
    clause_start = True
    for index, unit in enumerate(japanese_reading_units(text), 1):
        if not unit['reading'] or all(unicodedata.category(c).startswith('P') for c in unit['text']):
            if not unit['text'].isspace():
                pending = []
                clause_start = True
            continue
        if clause_start and morphology[unit['start_char']][0] in {'助詞', '助動詞'}:
            pending.append(index)
            continue
        if pending:
            groups.append([*pending, index])
            pending = []
        clause_start = False
    # Repetition counts are one expression even when Sudachi splits 一 and 回.
    # Keep their labels/readings unchanged, but do not let 回 borrow a later voice.
    units = japanese_reading_units(text)
    for position, unit in enumerate(units):
        if unit['text'] != '回':
            continue
        first = position
        while first and morphology[units[first - 1]['start_char']][1] == '数詞':
            first -= 1
        if first == position:
            continue
        group = list(range(first + 1, position + 2))
        overlapping = next((existing for existing in groups if existing[-1] == group[0]), None)
        if overlapping is not None:
            overlapping.extend(group[1:])
        else:
            groups.append(group)
    return sorted(groups, key=lambda group: group[0])


def japanese_alignment_targets(text: str) -> tuple[list[str], list[str]]:
    """Prepare the aligner's public target-list input, keeping original labels."""
    from ctc_forced_aligner.text_utils import get_uroman_tokens
    units = japanese_reading_units(text)
    targets = get_uroman_tokens([u['reading'] for u in units], 'jpn')
    return ['<star>', *targets, '<star>'], ['<star>', *(u['text'] for u in units), '<star>']
