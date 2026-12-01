"""Recover saved local alignment context for legacy tokens without retiming them."""
from copy import deepcopy
import math
from typing import Any
import unicodedata


def restore_alignment_regions(segments: list[dict[str, Any]],
                              diagnostics: dict[int, dict[str, Any]]) -> list[dict[str, Any]]:
    result = deepcopy(segments)
    for segment in result:
        tokens = segment.get('tokens', [])
        if not any(t.get('start') == t.get('end') and not t.get('metadata', {}).get('alignment_region_ms')
                   and any(not unicodedata.category(c).startswith(('P', 'Z')) for c in t['text'])
                   for t in tokens):
            continue
        details = diagnostics.get(segment['index'])
        if details is None or segment.get('fallback_timing'):
            continue
        from .japanese_alignment import japanese_alignment_targets
        targets, labels = japanese_alignment_targets(segment['text'])
        emitted = [(i, label.strip()) for i, label in enumerate(labels) if label != '<star>' and label.strip()]
        lexical = [i for i, target in enumerate(targets) if target and labels[i] != '<star>']
        if ([label for _, label in emitted] != [t['text'] for t in tokens]
                or lexical != details['lexical_indices'] or len(lexical) != len(details['owners'])):
            raise ValueError('Saved alignment regions do not match transcript token ownership')
        owners = dict(zip(lexical, details['owners'], strict=True))
        for (index, _), token in zip(emitted, tokens, strict=True):
            if index not in owners or token.get('metadata', {}).get('alignment_region_ms'):
                continue
            owner = owners[index]
            if type(owner) is not int or not 0 <= owner < len(details['windows']):
                raise ValueError('Saved alignment region owner is invalid')
            a, b = details['windows'][owner]
            if (not all(isinstance(v, (float, int)) and math.isfinite(v) for v in [a, b])
                    or not 0 <= a < b <= segment['end']-segment['start']+1e-6):
                raise ValueError('Saved alignment region escapes its transcript chunk')
            token.setdefault('metadata', {}).update(
                alignment_region_ms=[(segment['start']+a)*1000, (segment['start']+b)*1000],
                alignment_region_basis='ctc_region_assignment')
    return result
