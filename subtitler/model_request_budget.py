"""One request ceiling shared across independent audio and editorial workers."""
from contextlib import contextmanager
from collections import deque
import json
from pathlib import Path
import threading
import time
from typing import Any, Iterator

from .editorial_concurrency import DECIDER_WORKERS, QWEN_WORKERS, TRANSCRIPTION_WORKERS


class ModelRequestBudget:
    def __init__(self, limit: int = 4, *, weighted_luna: bool = False, event_journal: Path | None = None,
                 invocation_id: str | None = None):
        if type(limit) is not int or not 1 <= limit <= 16:
            raise ValueError("Model concurrency must be between one and sixteen")
        self.limit = limit
        self.weighted_luna = weighted_luna
        self.luna_limit = limit * 4 if weighted_luna else limit
        self._capacity = limit * 4
        self._lock = threading.Lock()
        self._condition = threading.Condition(self._lock)
        self._queue: deque[tuple[object, str]] = deque()
        self._group_limits = dict(decider=DECIDER_WORKERS, qwen=QWEN_WORKERS,
                                  transcription=TRANSCRIPTION_WORKERS)
        self._group_active = dict.fromkeys(self._group_limits, 0)
        self._group_peak = dict.fromkeys(self._group_limits, 0)
        self._used = 0
        self._peak_units = 0
        self._active = 0
        self._peak = 0
        self._events: list[dict[str, Any]] = []
        self._event_journal = event_journal
        self._invocation_id = invocation_id

    @contextmanager
    def slot(self, kind: str, *, event_journal: Path | None = None) -> Iterator[None]:
        queued = time.monotonic()
        model = kind.rsplit(':', 1)[-1]
        group = ('decider' if model in ('pplx-decider-v1.2', 'pplx-decider-flash-v1.2') else
                 'qwen' if kind in ('native_vocal_classification', 'requested_native_audio') else
                 'transcription' if kind in ('hosted_transcription', 'hosted_terminology_recognition',
                                            'requested_hosted_speech') else '')
        weight = (2 if model in ('pplx-decider-v1.2', 'pplx-decider-flash-v1.2') else
                  1 if self.weighted_luna and model == 'gpt-6-luna' else 4)
        token = object()
        entry = (token, group)
        def eligible() -> bool:
            # A saturated provider must not stall other providers behind it.
            # Otherwise preserve FIFO admission, including full-weight requests.
            for queued_token, queued_group in self._queue:
                if queued_group and self._group_active[queued_group] >= self._group_limits[queued_group]:
                    continue
                return queued_token is token and self._used + weight <= self._capacity
            return False
        with self._condition:
            self._queue.append(entry)
            try:
                self._condition.wait_for(eligible)
            except BaseException:
                self._queue.remove(entry)
                self._condition.notify_all()
                raise
            self._queue.remove(entry)
            started = time.monotonic()
            self._used += weight
            self._peak_units = max(self._peak_units, self._used)
            self._active += 1
            if group:
                self._group_active[group] += 1
                self._group_peak[group] = max(self._group_peak[group], self._group_active[group])
            self._peak = max(self._peak, self._active)
            self._condition.notify_all()
        status = "complete"
        try:
            yield
        except BaseException:
            status = "failed"
            raise
        finally:
            with self._condition:
                self._active -= 1
                if group:
                    self._group_active[group] -= 1
                self._used -= weight
                event = dict(kind=kind, status=status, started=started,
                                         units=weight,
                                         elapsed_sec=time.monotonic()-started,
                                         queue_sec=started-queued, completed_at_unix=time.time())
                if self._invocation_id is not None:
                    event['invocation'] = self._invocation_id
                self._events.append(event)
                self._condition.notify_all()
                journal_path = event_journal or self._event_journal
                if journal_path is not None:
                    journal_path.parent.mkdir(parents=True, exist_ok=True)
                    with journal_path.open('a', encoding='utf8') as journal:
                        journal.write(json.dumps(event) + '\n')

    def snapshot(self) -> dict[str, Any]:
        with self._lock:
            return dict(limit=self.limit, active=self._active, peak=self._peak,
                        weighted_luna=self.weighted_luna, luna_limit=self.luna_limit,
                        used_units=self._used, peak_units=self._peak_units,
                        group_limits=dict(self._group_limits), group_active=dict(self._group_active),
                        group_peak=dict(self._group_peak),
                        events=[dict(e) for e in self._events])


def bind_transcription_budget(adapter: Any, budget: ModelRequestBudget) -> None:
    """Bind request-producing leaves, including adapters behind fallback wrappers."""
    if hasattr(adapter, 'primary'):
        bind_transcription_budget(adapter.primary, budget)
        fallback = getattr(adapter, 'fallback', None)
        if fallback is not None:
            bind_transcription_budget(fallback, budget)
    else:
        adapter.request_budget = budget
