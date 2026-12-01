"""Concurrent independent observations with deterministic source-order reduction."""
from concurrent.futures import ThreadPoolExecutor
from typing import Callable, Iterable, TypeVar


T = TypeVar('T')
R = TypeVar('R')


def ordered_collection(function: Callable[[T], R], items: Iterable[T], *, workers: int = 4) -> list[R]:
    if type(workers) is not int or not 1 <= workers <= 32:
        raise ValueError('Collection workers must be between one and thirty-two')
    with ThreadPoolExecutor(max_workers=workers) as pool:
        # Workers only return observations. The caller owns the chronological merge.
        return list(pool.map(function, items))
