"""Prevent concurrent extraction of the same source-frame artifact."""
from collections import Counter
from contextlib import contextmanager
from pathlib import Path
import threading
from typing import Callable, Iterator
from uuid import uuid4


class FrameCacheLocks:
    def __init__(self) -> None:
        self._guard = threading.Lock()
        self._locks: dict[Path, threading.Lock] = {}
        self._raw_hits: Counter[tuple[Path, str]] = Counter()
        self._raw_misses: Counter[tuple[Path, str]] = Counter()

    @contextmanager
    def writing(self, path: Path) -> Iterator[None]:
        resolved = str(path.resolve())
        # Windows realpath can add this prefix once a missing parent is created.
        # Both spellings must own the same lock, including UNC network paths.
        if resolved.startswith('\\\\?\\UNC\\'):
            resolved = '\\\\'+resolved[8:]
        elif resolved.startswith('\\\\?\\'):
            resolved = resolved[4:]
        key = Path(resolved)
        with self._guard:
            lock = self._locks.setdefault(key, threading.Lock())
        with lock:
            yield

    @staticmethod
    def _publish(path: Path, write: Callable[[Path], object]) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        temporary = path.with_name(f'{path.stem}.{uuid4().hex}.tmp{path.suffix}')
        try:
            write(temporary)
            if not temporary.is_file() or not temporary.stat().st_size:
                raise ValueError('Frame extraction did not produce an image')
            temporary.replace(path)
        finally:
            temporary.unlink(missing_ok=True)

    def materialize(self, path: Path, extract: Callable[[Path], None]) -> bool:
        """Publish a nonempty image once and return whether it already existed."""
        with self.writing(path):
            if path.is_file() and path.stat().st_size:
                return True
            self._publish(path, extract)
            return False

    @contextmanager
    def raw_frame(self, canonical: Path, destination: Path, extract: Callable[[Path], None],
                  output_root: Path, prefix: str) -> Iterator[None]:
        """Publish an independent caller copy and guard it while the caller reads it."""
        hit = self.materialize(canonical, extract)
        with self._guard:
            counts = self._raw_hits if hit else self._raw_misses
            counts[output_root, prefix] += 1
        with self.writing(destination):
            raw = canonical.read_bytes()
            if not destination.is_file() or destination.read_bytes() != raw:
                self._publish(destination, lambda temporary: temporary.write_bytes(raw))
            yield

    def raw_stats(self) -> dict[tuple[Path, str], dict[str, int]]:
        with self._guard:
            return {caller: dict(hits=self._raw_hits[caller], misses=self._raw_misses[caller])
                    for caller in self._raw_hits.keys() | self._raw_misses.keys()}
