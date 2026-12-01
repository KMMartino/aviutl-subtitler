"""Source-local vocabulary readiness and isolated hosted transcription requests."""
from collections.abc import Callable
from copy import copy
from dataclasses import asdict, replace
import hashlib
import json
from pathlib import Path
import threading
from typing import Any

from .api_usage import ApiUsageLedger
from .artifact_io import write_json_artifact
from .errors import TranscriptionError
from .glossary import GlossaryEntry
from .models import AudioChunk, TranscriptChunk
from .scoped_game_terms import scoped_term_hints


class RegionalTermsUnavailable(RuntimeError):
    """An upstream collection failure cannot be repaired by splitting audio."""


class RegionalTerms:
    """Wait outside model slots until all neighboring visual regions are verified."""

    def __init__(self, duration_ms: int, region_ms: int = 210000):
        self.duration_ms = duration_ms
        self.region_ms = region_ms
        self._condition = threading.Condition()
        self._regions: dict[int, list[dict[str, Any]]] = {}
        self._error: BaseException | None = None

    def publish(self, index: int, entries: list[dict[str, Any]]) -> None:
        with self._condition:
            self._regions[index] = entries
            self._condition.notify_all()

    def fail(self, error: BaseException) -> None:
        with self._condition:
            self._error = error
            self._condition.notify_all()

    def for_scope(self, scope_ms: tuple[int, int]) -> list[dict[str, Any]]:
        a, b = scope_ms
        if not 0 <= a < b <= self.duration_ms + 1:
            raise ValueError('Vocabulary request escapes the source')
        lo, hi = max(0, a-30000), min(self.duration_ms, b+30000)
        required = range(lo//self.region_ms, (hi-1)//self.region_ms+1)
        with self._condition:
            self._condition.wait_for(lambda: self._error is not None or all(i in self._regions for i in required))
            if self._error is not None:
                raise RegionalTermsUnavailable('Required visual terminology collection failed') from self._error
            return [entry for i in required for entry in self._regions[i]]


class WholeFileTerms(RegionalTerms):
    """Release recognition only after the complete visual dictionary is verified."""

    def for_scope(self, scope_ms: tuple[int, int]) -> list[dict[str, Any]]:
        if not 0 <= scope_ms[0] < scope_ms[1] <= self.duration_ms + 1:
            raise ValueError('Vocabulary request escapes the source')
        with self._condition:
            self._condition.wait_for(lambda: self._error is not None or 0 in self._regions)
            if self._error is not None:
                raise RegionalTermsUnavailable('Whole-file vocabulary collection failed') from self._error
            return self._regions[0]


class ScopedTranscriber:
    """Keep concurrent requests' glossary state separate; preserve successful calls."""

    def __init__(self, adapter: Any, entries: Callable[[tuple[int, int]], list[dict[str, Any]]],
                 source_id: str, folder: Path, *, repair_names: bool = False):
        self.adapter = adapter
        self.entries = entries
        self.source_id = source_id
        self.folder = folder
        self.provider = adapter.provider
        self.model = adapter.model
        self.repair_names = repair_names
        self._accounted: set[str] = set()
        self._lock = threading.Lock()

    def transcribe(self, chunk: AudioChunk, previous_transcript: str | None = None) -> TranscriptChunk:
        scope = (round(chunk.start*1000), round(chunk.end*1000))
        entries = self.entries(scope)
        hints = scoped_term_hints(entries, source_id=self.source_id,
                                  scope_ms=scope, evidence_margin_ms=30000)
        original = list(self.adapter.glossary or [])
        known = {entry.term for entry in original}
        pcm = chunk.wav_path.read_bytes() if chunk.wav_path else memoryview(chunk.samples).tobytes()
        pcm_hash = hashlib.sha256(pcm).hexdigest()
        result = self._recognize(chunk, previous_transcript, original + [entry for entry in hints
                                 if entry.term not in known], scope, pcm_hash)
        if not self.repair_names or not result.text or result.error or self.model != 'gpt-transcribe':
            return result

        from .recognition_name_repair import corroborated_replacements, name_candidates, replace_names, retry_target

        by_term = {hint.term: hint for hint in hints}
        visual = [entry for entry in entries if entry.get('recognition_vetted') and entry['term'] in by_term]
        candidates = name_candidates(result.text, visual)
        if not candidates:
            public = [entry for entry in entries if entry.get('recognition_vetted')
                      and entry.get('provenance') == 'public_reference'
                      and entry.get('source_id') == self.source_id]
            candidates = name_candidates(result.text, visual + public)
        target = retry_target(candidates)
        if target is None:
            return result
        report = self.folder/'name-repair'/f'{scope[0]:09}-{scope[1]:09}-{pcm_hash[:16]}.json'
        try:
            hint = by_term.get(target) or GlossaryEntry(target, '')
            focused = self._recognize(chunk, previous_transcript, [hint], scope, pcm_hash)
        except TranscriptionError as error:
            write_json_artifact(report, dict(term=target, status='transcription_failed', error=type(error).__name__))
            return result
        spots = corroborated_replacements(result.text, focused.text, candidates, target)
        write_json_artifact(report, dict(term=target, status='repaired' if spots else 'unconfirmed',
            candidates=[asdict(spot) for spot in candidates], replacements=[asdict(spot) for spot in spots]))
        return replace(result, text=replace_names(result.text, spots))

    def _recognize(self, chunk: AudioChunk, previous_transcript: str | None, hints: list[GlossaryEntry],
                   scope: tuple[int, int], pcm_hash: str) -> TranscriptChunk:
        local = copy(self.adapter)
        local.glossary = hints
        binding = dict(version=1, source_id=self.source_id, scope_ms=list(scope), model=self.model,
                       language=local.language, pcm_sha256=pcm_hash,
                       glossary=[asdict(entry) for entry in local.glossary], previous_transcript=previous_transcript)
        key = hashlib.sha256(json.dumps(binding, sort_keys=True, ensure_ascii=False).encode()).hexdigest()
        path = self.folder/f'{scope[0]:09}-{scope[1]:09}-{key[:16]}.json'
        local.usage = ApiUsageLedger()
        if path.exists():
            saved = json.loads(path.read_text(encoding='utf8'))
            if saved['binding'] != binding:
                raise ValueError('Saved transcription binding changed')
            with self._lock:
                if key not in self._accounted:
                    for row in saved['usage']:
                        self.adapter.usage.add(**{k: v for k, v in row.items() if k != 'request_index'})
                    self._accounted.add(key)
            return TranscriptChunk(chunk, saved['text'])
        try:
            result = local.transcribe(chunk, previous_transcript)
        finally:
            for row in local.usage.rows:
                self.adapter.usage.add(**{k: v for k, v in asdict(row).items() if k != 'request_index'})
        self.folder.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(dict(binding=binding, text=result.text,
            usage=[asdict(row) for row in local.usage.rows]), ensure_ascii=False, indent=2), encoding='utf8')
        with self._lock:
            self._accounted.add(key)
        return result
