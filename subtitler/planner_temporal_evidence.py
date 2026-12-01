"""Native-time semantic passages; context projection never relabels text timing."""
from typing import Any
from copy import deepcopy
import math


SEMANTIC_PROJECTION_VERSION = 2


def _point_region(group: list[dict[str, Any]], segment: dict[str, Any]) -> list[float] | None:
    """An assigned region bounds uncertainty; it never supplies word/sound timing."""
    regions = []
    for token in group:
        metadata = token.get('metadata', {})
        region = metadata.get('alignment_region_ms')
        if metadata.get('alignment_region_basis') != 'ctc_region_assignment' or not isinstance(region, list) or len(region) != 2:
            return None
        a, b = region
        if (not all(isinstance(t, (int, float)) and math.isfinite(t) for t in region)
                or not segment['start']*1000 <= a < b <= segment['end']*1000
                or not a <= token['start']*1000 <= b):
            return None
        regions.append(region)
    return regions[0] if regions and all(r == regions[0] for r in regions) else None


def aligned_semantic_passages(segments: list[dict[str, Any]], *,
                              maximum_ms: int = 20000) -> list[dict[str, Any]]:
    """Group existing CTC text, not new recognition or exact acoustic ownership.

    The target duration splits at token boundaries. A long individual aligned
    token keeps its original extent and is explicitly uncertain, never shortened.
    Standalone lexical points use their assigned local region as context when
    available. Unaligned/fallback segments retain their true broad context instead.
    """
    if maximum_ms <= 0:
        raise ValueError("Positive semantic passage duration required")
    output: list[dict[str, Any]] = []
    for segment in segments:
        raw_tokens = segment.get("tokens", [])
        tokens: list[dict[str, Any]] = []
        leading = ""
        for original in raw_tokens:
            token = dict(original)
            # CTC punctuation is textual context, not a zero-length sound.
            if (token.get("start") is not None and token.get("start") == token.get("end")
                    and all(c in "。、！？!?.,:;：；…・（）()「」『』　 \n" for c in token["text"])):
                if tokens:
                    tokens[-1]["text"] += token["text"]
                else:
                    leading += token["text"]
                continue
            if leading:
                token["text"] = leading + token["text"]
                leading = ""
            tokens.append(token)
        valid = bool(tokens) and not segment.get("fallback_timing", False)
        previous = float("-inf")
        for token in tokens:
            a, b = token.get("start"), token.get("end")
            if (not isinstance(a, (float, int)) or not isinstance(b, (float, int))
                    or not math.isfinite(a) or not math.isfinite(b)
                    or not previous <= a <= b):
                valid = False
                break
            previous = b
        if not valid:
            output.append(dict(start_ms=segment["start"] * 1000,
                               end_ms=segment["end"] * 1000,
                               text=segment["text"], timing_basis="unaligned_source_context"))
            continue
        group: list[dict[str, Any]] = []

        def flush() -> None:
            if group:
                if group[0]["start"] == group[-1]["end"]:
                    region = _point_region(group, segment)
                    output.append(dict(start_ms=segment["start"] * 1000,
                                       end_ms=segment["end"] * 1000,
                                       text="".join(t["text"] for t in group),
                                       timing_basis="unaligned_source_context"))
                    if region is not None:
                        output[-1].update(start_ms=region[0], end_ms=region[1],
                            timing_basis='assigned_alignment_region_context', contains_zero_duration_lexical=True)
                    group.clear()
                    return
                output.append(dict(start_ms=group[0]["start"] * 1000,
                                   end_ms=group[-1]["end"] * 1000,
                                   text="".join(t["text"] for t in group),
                                   timing_basis="approximate_ctc_passage",
                                   contains_stretched_token=any(
                                       t["end"] - t["start"] > 1.5 for t in group),
                                   contains_zero_duration_lexical=any(
                                       t["start"] == t["end"] for t in group)))
                group.clear()

        for token in tokens:
            if group and ((token["end"] - group[0]["start"]) * 1000 > maximum_ms
                          or token["start"] - group[-1]["end"] > 0.4):
                flush()
            group.append(token)
            if token["text"].endswith(("。", "！", "？", "!", "?")):
                flush()
        flush()
    return output


def refresh_semantic_projection(segments: list[dict[str, Any]],
                                existing: list[dict[str, Any]] | None = None) -> list[dict[str, Any]]:
    """Migrate exact old point projections without losing later recognition/term edits."""
    fresh = aligned_semantic_passages(segments)
    if existing is None:
        return fresh
    legacy = deepcopy(segments)
    for segment in legacy:
        for token in segment.get('tokens', []):
            token.pop('metadata', None)
    old = aligned_semantic_passages(legacy)
    if len(old) != len(fresh):
        raise ValueError('Point context migration changed passage ownership')
    replacements: dict[tuple[float, float, str], list[dict[str, Any]]] = {}
    for prior, current in zip(old, fresh, strict=True):
        if current['timing_basis'] == 'assigned_alignment_region_context':
            replacements.setdefault((prior['start_ms'], prior['end_ms'], prior['text']), []).append(current)
    result = deepcopy(existing)
    for row in result:
        if row.get('timing_basis') != 'unaligned_source_context':
            continue
        candidates = replacements.get((row['start_ms'], row['end_ms'], row['text']), [])
        # Identical repeated reactions in one old chunk have lost distinct IDs;
        # do not pick an arbitrary location when the saved row is ambiguous.
        if len(candidates) == 1:
            row.update(candidates[0])
    return result


def project_semantic_context(rows: list[dict[str, Any]], *,
                             scope_ms: tuple[int, int]) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Keep complete local text as evidence; crossing text is exterior context.

    A timestamp-only crop would falsely claim all the unchanged words occurred
    within that crop. Preserve true native times and separate evidence authority.
    """
    a, b = scope_ms
    if not 0 <= a < b:
        raise ValueError("Invalid semantic scope")
    local, crossing = [], []
    for row in rows:
        lo, hi = row["start_ms"], row["end_ms"]
        if not math.isfinite(lo) or not math.isfinite(hi) or not lo < hi:
            raise ValueError("Invalid semantic source times")
        if lo >= b or hi <= a:
            continue
        copied = dict(row)
        if a <= lo < hi <= b:
            local.append(copied)
        else:
            copied["scope_role"] = "crossing_context_not_local_event_proof"
            crossing.append(copied)
    return local, crossing
