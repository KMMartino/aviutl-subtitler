"""Carry microphone sound classes alongside words without inventing event timing."""
from __future__ import annotations

from dataclasses import dataclass
from copy import deepcopy
import hashlib
import json
from pathlib import Path
from typing import Any


INCIDENTAL_VOCALS = frozenset({'breath', 'sniff', 'cough', 'throat_clear'})
EXPRESSIVE_VOCALS = frozenset({'scream', 'laugh'})


@dataclass(frozen=True)
class VocalAudio:
    source_id: str
    source_digest: str
    pcm_sha256: str
    start_ms: int
    end_ms: int
    role: str = 'mic'

    def __post_init__(self) -> None:
        if (not self.source_id or self.role != 'mic' or self.start_ms < 0
                or self.end_ms <= self.start_ms
                or any(len(value) != 64 or any(c not in '0123456789abcdef' for c in value)
                       for value in (self.source_digest, self.pcm_sha256))):
            raise ValueError('Vocal classification needs owned microphone audio')


def project_vocal_observations(audio: VocalAudio, pcm_path: Path,
                               result: dict[str, Any], *,
                               accepted_kinds: frozenset[str] = frozenset()
                               ) -> list[dict[str, Any]]:
    """Class presence is useful context, independently of transcribed word count.

    These records cannot supply a sound's exact start/end, delete words, or
    automatically keep/remove media. Caller acceptance confirms class presence
    only; an inexact source clip never becomes an exact vocal-event extent.
    """
    if hashlib.sha256(pcm_path.read_bytes()).hexdigest() != audio.pcm_sha256:
        raise ValueError('Vocal PCM changed after classification')
    if (result.get('source_id') != audio.source_id
            or result.get('source_digest') != audio.source_digest
            or result.get('audio_sha256') != audio.pcm_sha256
            or result.get('audio_role') != audio.role
            or result.get('source_interval_ms') != [audio.start_ms, audio.end_ms]):
        raise ValueError('Vocal result borrows another source or audio scope')
    classification = result['classification']
    allowed = {'scream', 'laugh', 'throat_clear', 'cough', 'sniff', 'breath', 'other'}
    kinds = set(classification['nonword_events'])
    if not kinds.issubset(allowed):
        raise ValueError('Unknown vocal class')
    if classification['delivery'] == 'screamed':
        kinds.add('scream')
    if not accepted_kinds.issubset(kinds):
        raise ValueError('Acceptance does not match observed class')
    # A subtle incidental sound can explain energy mistaken for speech.
    selected = kinds if classification['salience'] == 'obvious' else accepted_kinds | (kinds & INCIDENTAL_VOCALS)
    observations = []
    for kind in sorted(selected):
        identity = hashlib.sha256(
            f'{audio.source_id}:{audio.pcm_sha256}:{audio.start_ms}:{audio.end_ms}:{kind}'.encode()
        ).hexdigest()[:16]
        observations.append({'id': f'vocal-observation-{identity}',
            'source_id': audio.source_id, 'source_digest': audio.source_digest,
            'audio_sha256': audio.pcm_sha256, 'audio_role': audio.role,
            'source_interval_ms': [audio.start_ms, audio.end_ms], 'kind': kind,
            'salience': classification['salience'],
            'authority': ('accepted_class_presence' if kind in accepted_kinds
                          else 'model_classification_observation'),
            'event_extent_ms': None, 'exact_cut_authority': False,
            'lexical_replacement_allowed': False, 'automatic_selection_permission': False})
    return observations


def attach_vocal_observations(handoff: dict[str, Any], observations: list[dict[str, Any]], *,
                              microphone_source_digest: str,
                              source_duration_ms: int) -> dict[str, Any]:
    """Add class-presence context to planner audio, keeping exact words separate."""
    if source_duration_ms <= 0:
        raise ValueError('Vocal handoff requires source duration')
    rows = deepcopy(handoff.get('vocal_observations', [])) + deepcopy(observations)
    if len({r['id'] for r in rows}) != len(rows):
        raise ValueError('Duplicate vocal observation identity')
    for row in rows:
        a, b = row['source_interval_ms']
        if (row['source_id'] != handoff['source_id']
                or row['source_digest'] != microphone_source_digest or row['audio_role'] != 'mic'
                or not 0 <= a < b <= source_duration_ms
                or row['event_extent_ms'] is not None or row['exact_cut_authority']
                or row['lexical_replacement_allowed'] or row['automatic_selection_permission']):
            raise ValueError('Vocal presence cannot borrow source or grant precise edit authority')
    result = deepcopy(handoff)
    result['vocal_observations'] = rows
    result['vocal_observation_contract'] = (
        'These are classes present somewhere inside an inspection clip, alongside exact words. '
        'Judge their editorial significance independently of word count. '
        'Obtain event boundaries before treating the whole clip as a reaction or making a cut.')
    result['evidence_revision'] = hashlib.sha256(json.dumps(
        {k: v for k, v in result.items() if k != 'evidence_revision'},
        sort_keys=True, ensure_ascii=False).encode()).hexdigest()
    return result


def attach_reviewed_vocal_extent(handoff: dict[str, Any], observation: dict[str, Any], *,
                                extent_ms: tuple[float, float], reviewer: str,
                                review_evidence_digest: str,
                                microphone_source_digest: str) -> dict[str, Any]:
    """Attach a reviewed sound extent separately from class-presence context.

    Reviewing its bounds does not authorize a cut or replace adjacent words.
    """
    a, b = extent_ms
    low, high = observation['source_interval_ms']
    if (observation['source_id'] != handoff['source_id']
            or observation['source_digest'] != microphone_source_digest
            or observation['audio_role'] != 'mic'
            or observation['authority'] != 'accepted_class_presence'
            or observation['event_extent_ms'] is not None
            or not low <= a < b <= high
            or not reviewer or len(review_evidence_digest) != 64):
        raise ValueError('Reviewed vocal extent needs accepted owned class and bounded review evidence')
    event = {'id': observation['id'] + '-reviewed', 'source_id': handoff['source_id'],
             'kind': observation['kind'], 'start_ms': a, 'end_ms': b,
             'meaningful_audio_event': True, 'quote_as_spoken_words': False,
             'timing_basis': 'human_reviewed_acoustic_episode', 'exact_cut_authority': False,
             'reviewer': reviewer, 'review_evidence_digest': review_evidence_digest,
             'audio_sha256': observation['audio_sha256']}
    result = deepcopy(handoff)
    events = result.setdefault('vocal_events', [])
    if any(r['id'] == event['id'] for r in events):
        raise ValueError('Duplicate reviewed vocal event')
    events.append(event)
    result['evidence_revision'] = hashlib.sha256(json.dumps(
        {k: v for k, v in result.items() if k != 'evidence_revision'},
        sort_keys=True, ensure_ascii=False).encode()).hexdigest()
    return result
