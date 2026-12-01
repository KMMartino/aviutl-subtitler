"""Shared runtime resources for one bound auto-edit invocation."""

import threading
from uuid import uuid4

from subtitler.editorial_concurrency import LUNA_WORKERS, SOL_WORKERS
from subtitler.frame_cache import FrameCacheLocks
from subtitler.model_request_budget import ModelRequestBudget


def resources(root, config):
    invocation_id = uuid4().hex
    sol = config.get("model_limit", SOL_WORKERS)
    budget = ModelRequestBudget(
        sol,
        weighted_luna=config.get("luna_concurrency", LUNA_WORKERS) > sol,
        event_journal=root / "request-timings.jsonl",
        invocation_id=invocation_id,
    )
    return budget, threading.BoundedSemaphore(4), threading.Lock(), FrameCacheLocks(), invocation_id
