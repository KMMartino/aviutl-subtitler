"""Append per-invocation timing across restarts."""
from contextlib import contextmanager
import json
from pathlib import Path
import time
import threading
from typing import Any, Iterator

_LOCK = threading.Lock()


@contextmanager
def measure(root: Path, invocation: str, component: str, **metadata: Any) -> Iterator[dict[str, Any]]:
    start = time.monotonic()
    outcome: dict[str, Any] = {}
    try:
        yield outcome
    except BaseException as error:
        outcome.update(status='failed', category=getattr(error, 'category', type(error).__name__))
        raise
    finally:
        end = time.monotonic()
        record = dict(invocation=invocation, component=component, started=start, completed=end,
                      elapsed_sec=end-start, completed_at_unix=time.time(), status='complete')
        record.update(metadata)
        record.update(outcome)
        root.mkdir(parents=True, exist_ok=True)
        with _LOCK, (root/'component-timings.jsonl').open('a', encoding='utf8') as journal:
            journal.write(json.dumps(record, ensure_ascii=False)+'\n')
