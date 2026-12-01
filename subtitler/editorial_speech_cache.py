"""Exact native recognition identity, independent of editorial ownership and paths."""
import hashlib
import json
from typing import Any


def speech_cache_key(identity: dict[str, Any]) -> str:
    payload = {"recipe_version": 1, "identity": identity}
    return hashlib.sha256(json.dumps(payload, sort_keys=True, ensure_ascii=False,
                                    separators=(",", ":")).encode("utf-8")).hexdigest()
