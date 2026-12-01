"""Bounded, persistent game knowledge shared by editorial projects."""

from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Protocol

from .errors import SubtitlerError
from .artifact_io import write_json_artifact
from .editorial_locale import editorial_locale, output_language_instruction
from .game_wiki import game_title_matches
from .game_reference_terms import lookup_reference_terms


GAME_KNOWLEDGE_SCHEMA_VERSION = 2
GAME_KNOWLEDGE_FIELDS = (
    "visual_signatures",
    "locations",
    "bosses_enemies",
    "menus_and_upgrade_states",
    "retry_patterns",
    "objectives_and_mechanics",
    "progress_and_result_cues",
    "terminology",
)
MAX_GAMES = 80
MAX_ITEMS_PER_FIELD = 16
MAX_ITEM_LENGTH = 240
GAME_KNOWLEDGE_MAX_OUTPUT_TOKENS = 8_192
GAME_KNOWLEDGE_RESPONSE_SCHEMA = {
    "type": "object",
    "properties": {
        field: {"type": "array", "items": {"type": "string"}}
        for field in GAME_KNOWLEDGE_FIELDS
    },
    "required": list(GAME_KNOWLEDGE_FIELDS),
    "additionalProperties": False,
}


class StructuredProvider(Protocol):
    def complete_structured(
        self,
        prompt: str,
        *,
        max_tokens: int,
        operation: str,
        response_schema: dict[str, Any] | None = None,
    ) -> str: ...


def normalize_game_key(title: str) -> str:
    return " ".join(title.casefold().split())


def load_game_profile(path: Path | None, title: str) -> dict[str, Any]:
    if path is None or not title.strip():
        return _empty_profile(title)
    store = _load_store(path)
    key = normalize_game_key(title)
    for profile in store["games"]:
        if isinstance(profile, dict) and profile.get("key") == key:
            return _normalized_profile(profile, title)
    return _empty_profile(title)


def update_public_terminology(
    path: Path, title: str, *, sources: list[str] | None = None, source_title: str = "",
) -> dict[str, Any]:
    """Fetch and store public term evidence independently of a media or model run."""
    if not title.strip():
        raise ValueError("A game title is required")
    terminology = lookup_reference_terms(title, sources, source_title=source_title)
    if terminology["status"] != "complete":
        return terminology
    store = _load_store(path)
    key = normalize_game_key(title)
    profile = next((item for item in store["games"] if isinstance(item, dict) and item.get("key") == key), None)
    if profile is None:
        profile = _empty_profile(title)
        profile["last_used_at_utc"] = datetime.now(timezone.utc).isoformat()
        store["games"].append(profile)
    reference = profile.get("reference_context")
    profile["reference_context"] = dict(reference if isinstance(reference, dict) else {}, terminology=terminology)
    write_json_artifact(path, store, indent=2)
    return terminology


def _reference_summary(reference: dict[str, Any]) -> dict[str, Any]:
    return {key: value for key, value in reference.items() if key != "terminology"}


def update_game_profile(
    *,
    path: Path | None,
    title: str,
    provider: StructuredProvider,
    visual_summary: dict[str, Any],
    transcript_excerpt: list[dict[str, Any]],
    temporal_bursts: list[dict[str, Any]],
    reference_context: dict[str, Any] | None = None,
    output_locale: str = "en",
) -> dict[str, Any]:
    """Learn durable game-specific cues without letting context grow without bound."""
    current = load_game_profile(path, title)
    prompt = f"""Task: maintain a compact, reusable game knowledge profile for long-form video editing.

Output language: {output_language_instruction(output_locale)}

Game key: {title}
Existing profile:
{json.dumps(current.get('knowledge', {}), ensure_ascii=False, separators=(',', ':'))}

New visual analysis:
{json.dumps(visual_summary, ensure_ascii=False, separators=(',', ':'))[:60000]}

Representative transcript evidence:
{json.dumps(transcript_excerpt, ensure_ascii=False, separators=(',', ':'))[:20000]}

Temporal transition bursts:
{json.dumps(temporal_bursts, ensure_ascii=False, separators=(',', ':'))[:20000]}

Bounded public reference context (may be unavailable or imperfect; prefer recording evidence on conflict):
{json.dumps(_reference_summary(reference_context or {}), ensure_ascii=False, separators=(',', ':'))[:6000]}

Rules:
- Merge useful existing knowledge with supported new findings.
- Actively remove or replace existing claims contradicted by stronger new evidence; do not preserve a claim merely because it was already stored.
- Learn recurring HUD/state cues, named places and enemies, retry/reset patterns, menus/upgrades, objectives, mechanics, stable progress/result cues, and terminology.
- Each entry must be a concise standalone fact useful to a later editorial analysis.
- Mark uncertainty in the text instead of presenting guesses as facts.
- Prefer stable, reusable knowledge over a chronological recap of this recording.
- Do not store the outcome of this particular recording as game knowledge. In bosses_enemies, retain stable identity, mechanics, phases, and visible signatures, never whether this run won, lost, survived, or returned to a menu afterward.
- Put stable result-screen semantics in progress_and_result_cues: record what recurring epilogue, statistics, clear, game-over, unlock, credits, or title-return cues mean when combined evidence establishes that meaning. Name the visible or spoken evidence that distinguishes a clear from a failure or an ordinary transition. Keep the general cue; omit what happened in this recording.
- Never infer victory or defeat from empty HUD/party slots, a dark transition, a statistics screen, or a title/menu return alone. Explicit transcript statements and later continuity outweigh an earlier visual guess; omit a disputed outcome instead of choosing one.
- Complete all schema arrays, including progress_and_result_cues. An empty array is correct when no stable cue is established; never fill it with a run-specific guess.
- Return at most {MAX_ITEMS_PER_FIELD} entries per array.

Completion: every existing claim has been retained, revised, or removed based on the combined evidence; return only the JSON object required by the response schema.
"""
    raw = provider.complete_structured(
        prompt,
        max_tokens=GAME_KNOWLEDGE_MAX_OUTPUT_TOKENS,
        operation="editorial_game_learning",
        response_schema=GAME_KNOWLEDGE_RESPONSE_SCHEMA,
    )
    parsed = _json_object(raw)
    knowledge = {
        field: _bounded_strings(parsed.get(field))
        for field in GAME_KNOWLEDGE_FIELDS
    }
    now = datetime.now(timezone.utc).isoformat()
    profile = {
        "key": normalize_game_key(title),
        "title": title.strip(),
        "revision": int(current.get("revision", 0)) + 1,
        "created_at_utc": str(current.get("created_at_utc") or now),
        "updated_at_utc": now,
        "last_used_at_utc": now,
        "knowledge": knowledge,
        "output_locale": editorial_locale(output_locale),
        "reference_context": reference_context or current.get("reference_context", {}),
    }
    if path is not None:
        store = _load_store(path)
        games = [
            item for item in store["games"]
            if isinstance(item, dict) and item.get("key") != profile["key"]
        ]
        games.append(profile)
        games.sort(key=lambda item: str(item.get("last_used_at_utc") or ""), reverse=True)
        store["games"] = games[:MAX_GAMES]
        write_json_artifact(path, store, indent=2)
    return profile


def game_profile_context(profile: dict[str, Any], *, max_characters: int = 9000) -> str:
    raw_knowledge = profile.get("knowledge")
    knowledge = raw_knowledge if isinstance(raw_knowledge, dict) else {}
    compact = {field: _bounded_strings(knowledge.get(field)) for field in GAME_KNOWLEDGE_FIELDS}
    raw_reference = profile.get("reference_context")
    reference = raw_reference if isinstance(raw_reference, dict) else {}
    return json.dumps(
        {"learned": compact, "public_reference": _reference_summary(reference)},
        ensure_ascii=False,
        separators=(",", ":"),
    )[:max_characters]


def _empty_profile(title: str) -> dict[str, Any]:
    return {
        "key": normalize_game_key(title),
        "title": title.strip(),
        "revision": 0,
        "knowledge": {field: [] for field in GAME_KNOWLEDGE_FIELDS},
        "reference_context": {},
    }


def _normalized_profile(value: dict[str, Any], fallback_title: str) -> dict[str, Any]:
    profile = dict(value)
    profile["key"] = normalize_game_key(str(value.get("title") or fallback_title))
    profile["title"] = str(value.get("title") or fallback_title).strip()
    profile["revision"] = max(0, int(value.get("revision") or 0))
    raw_knowledge = value.get("knowledge")
    knowledge = raw_knowledge if isinstance(raw_knowledge, dict) else {}
    profile["knowledge"] = {field: _bounded_strings(knowledge.get(field)) for field in GAME_KNOWLEDGE_FIELDS}
    profile["reference_context"] = (
        value.get("reference_context") if isinstance(value.get("reference_context"), dict) else {}
    )
    reference = profile["reference_context"]
    if reference.get("status") == "complete" and not game_title_matches(
        fallback_title, str(reference.get("page_title") or "")
    ):
        # The learned claims may have absorbed the wrong game's reference.
        # Quarantine both in memory; preserve the original store until a normal
        # successful learning update publishes a replacement revision.
        profile["knowledge"] = {field: [] for field in GAME_KNOWLEDGE_FIELDS}
        profile["reference_context"] = {
            "status": "unavailable",
            "detail": "Cached reference identity mismatch; associated learned knowledge withheld.",
            "rejected_page_title": str(reference.get("page_title") or ""),
            "rejected_profile_revision": profile["revision"],
        }
        terminology = reference.get("terminology")
        if isinstance(terminology, dict) and game_title_matches(
            fallback_title, str(terminology.get("game_title") or "")
        ):
            profile["reference_context"]["terminology"] = terminology
    return profile


def _load_store(path: Path) -> dict[str, Any]:
    if not path.is_file():
        return {"schema_version": GAME_KNOWLEDGE_SCHEMA_VERSION, "games": []}
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        raise SubtitlerError(f"Could not read editorial game knowledge store {path}: {exc}") from exc
    games = value.get("games") if isinstance(value, dict) else None
    return {
        "schema_version": GAME_KNOWLEDGE_SCHEMA_VERSION,
        "games": games if isinstance(games, list) else [],
    }


def _bounded_strings(value: Any) -> list[str]:
    if not isinstance(value, list):
        return []
    result: list[str] = []
    seen: set[str] = set()
    for item in value:
        text = " ".join(str(item or "").split())[:MAX_ITEM_LENGTH]
        key = text.casefold()
        if text and key not in seen:
            result.append(text)
            seen.add(key)
        if len(result) >= MAX_ITEMS_PER_FIELD:
            break
    return result


def _json_object(raw: str) -> dict[str, Any]:
    value = raw.strip()
    if value.startswith("```"):
        value = value.split("\n", 1)[-1]
        if value.endswith("```"):
            value = value[:-3]
    try:
        parsed = json.loads(value.strip())
    except json.JSONDecodeError as exc:
        raise SubtitlerError("Game learning returned malformed JSON") from exc
    if not isinstance(parsed, dict):
        raise SubtitlerError("Game learning must return a JSON object")
    return parsed
