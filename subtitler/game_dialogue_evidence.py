"""Conservative sampled dialogue guards, distinct from mixed-track VAD."""
from collections.abc import Callable, Sequence
from fractions import Fraction
from math import ceil, floor
from pathlib import Path
import re
import subprocess
from typing import Any, TypeVar

Frame = TypeVar('Frame')
DIALOGUE_EDGE_BRACKET_MS = 500


def sampled_dialogue_guards(observations: list[dict[str, Any]], *,
                            source_id: str, source_digest: str,
                            max_sample_gap_ms: int = 1500) -> list[dict[str, Any]]:
    """Protect dense dialogue runs; item/HUD text never becomes speech protection.

    These are uncertain display envelopes, not word alignments or exact voice
    boundaries. Sparse/open ends require inspection rather than invented coverage.
    """
    if not source_id or len(source_digest) != 64 or max_sample_gap_ms <= 0:
        raise ValueError('Dialogue needs source-owned sample context')
    ordered = sorted(observations, key=lambda r: r['source_ms'])
    if len({r['source_ms'] for r in ordered}) != len(ordered):
        raise ValueError('Duplicate dialogue sample timestamp')
    output: list[dict[str, Any]] = []
    index = 0
    while index < len(ordered):
        row = ordered[index]
        if row['text_role'] != 'character_dialogue':
            index += 1
            continue
        first = last = index
        while (last + 1 < len(ordered)
               and ordered[last+1]['text_role'] == 'character_dialogue'
               and ordered[last+1]['source_ms']-ordered[last]['source_ms'] <= max_sample_gap_ms):
            last += 1
        preceding = ordered[first-1] if first else None
        following = ordered[last+1] if last+1 < len(ordered) else None
        closed_start = bool(preceding and preceding['text_role'] != 'character_dialogue'
                            and row['source_ms']-preceding['source_ms'] <= max_sample_gap_ms)
        closed_end = bool(following and following['text_role'] != 'character_dialogue'
                          and following['source_ms']-ordered[last]['source_ms'] <= max_sample_gap_ms)
        output.append({'id': f'game-dialogue-{len(output):03}', 'source_id': source_id,
            'source_digest': source_digest,
            'start_ms': preceding['source_ms'] if closed_start and preceding is not None else row['source_ms'],
            'end_ms': following['source_ms'] if closed_end and following is not None else ordered[last]['source_ms'],
            'open_start': not closed_start, 'open_end': not closed_end,
            'evidence_frame_ids': [r['frame_id'] for r in ordered[first:last+1]],
            'timing_basis': 'sampled_dialogue_display_envelope',
            'voice_alignment_verified': False, 'exact_cut_authority': False})
        index = last + 1
    return output


def cut_safe_dialogue_guards(packet: dict[str, Any]) -> list[dict[str, Any]]:
    """Return both relevance lanes for endpoint safety."""
    return packet.get('protected_game_dialogue', []) + packet.get('optional_game_dialogue', [])


def assert_game_dialogue_boundary(point_ms: float, guards: list[dict[str, Any]]) -> None:
    """Original game audio cannot start/end inside a protected dialogue display."""
    for row in guards:
        if (row['start_ms'] < point_ms < row['end_ms']
                or (row.get('open_start', False) and point_ms == row['start_ms'])
                or (row.get('open_end', False) and point_ms == row['end_ms'])):
            raise ValueError(
                f"Original game-audio boundary splits sampled character dialogue "
                f"{row.get('id', '')} ({round(row['start_ms'])}..{round(row['end_ms'])}ms) at {round(point_ms)}ms"
            )


def refine_dialogue_display_edges(
    guard: dict[str, Any], positive_ms: tuple[int, int], *,
    read_frames: Callable[[int, int], Sequence[Frame]],
    same_subtitle: Callable[[Frame, Frame], Callable[[Frame], bool | None]],
    rate: int = 60,
) -> dict[str, Any]:
    """Tighten two closed brackets only when each has one unambiguous native-frame step.

    The predicate is calibrated to positive and outside frames. True means the
    same stationary subtitle, False means a matching blank, and None means
    that the comparison cannot establish either state.
    """
    first, last = positive_ms
    start, end = guard['start_ms'], guard['end_ms']
    if (guard['open_start'] or guard['open_end']
            or not 0 < first - start <= DIALOGUE_EDGE_BRACKET_MS
            or not 0 < end - last <= DIALOGUE_EDGE_BRACKET_MS or first > last):
        return guard

    def step(outside, inside, *, opening):
        a, b = sorted((outside, inside))
        lo, hi = round(a * rate / 1000), round(b * rate / 1000)
        if lo >= hi or any(abs(t - f * 1000 / rate) > 1 for t, f in ((a, lo), (b, hi))):
            return None
        frames = read_frames(lo, hi)
        if len(frames) != hi - lo + 1:
            return None
        positive, blank = (frames[-1], frames[0]) if opening else (frames[0], frames[-1])
        predicate = same_subtitle(positive, blank)
        if predicate(positive) is not True or predicate(blank) is not False:
            return None
        states = [not opening]
        states.extend(predicate(frame) for frame in frames[1:-1])
        states.append(opening)
        if None in states or sum(a != b for a, b in zip(states, states[1:])) != 1:
            return None
        return lo + states.index(opening)

    try:
        onset = step(start, first, opening=True)
        if onset is None:
            return guard
        offset = step(end, last, opening=False)
        if offset is None:
            return guard
    except (OSError, subprocess.SubprocessError):
        return guard
    # Round outwards on the integer-millisecond packet clock.
    refined_start = max(start, floor(onset * 1000 / rate))
    refined_end = ceil(offset * 1000 / rate)
    while int(refined_end / 1000 * rate) < offset:
        refined_end += 1
    refined_end = min(end, refined_end)
    if not refined_start < refined_end or (refined_start, refined_end) == (start, end):
        return guard
    return dict(guard, start_ms=refined_start, end_ms=refined_end,
                coarse_display_ms=[start, end], timing_basis='native_subtitle_display_step',
                voice_alignment_verified=False, exact_cut_authority=False)


def read_native_dialogue_crop(
    source: Path, region: Sequence[float], first: int, last: int, rate: int,
    *, frame_bounds: tuple[int, int, int, int] | None = None,
) -> list[Any]:
    """Decode one inclusive native-frame bracket and verify its source PTS."""
    from PIL import Image

    if len(region) != 4:
        return []
    left, top, right, bottom = region
    if last < first or not (0 <= left < right <= 1 and 0 <= top < bottom <= 1):
        return []
    count = last - first + 1
    crop = f'crop=iw*{right-left}:ih*{bottom-top}:iw*{left}:ih*{top}:exact=1'
    if frame_bounds is not None:
        x, y, width, height = frame_bounds
        if min(x, y) < 0 or min(width, height) <= 0:
            return []
        crop = f'crop={width}:{height}:{x}:{y}:exact=1,{crop}'
    result = subprocess.run(
        ['ffmpeg', '-hide_banner', '-loglevel', 'info', '-nostdin', '-copyts',
         '-ss', f'{max(0, first / rate - .002):.9f}', '-i', str(source), '-map', '0:v:0', '-an',
         '-vf', f'{crop},format=gray,showinfo', '-frames:v', str(count), '-fps_mode', 'passthrough',
         '-threads:v', '1', '-f', 'rawvideo', 'pipe:1'],
        capture_output=True, check=True, timeout=30,
    )
    log = result.stderr.decode('utf-8', errors='replace')
    time_base = re.search(r'config in time_base:\s*(\d+/\d+)', log)
    rows = re.findall(r'\bn:\s*\d+\s+pts:\s*(-?\d+)[^\r\n]*?\bs:(\d+)x(\d+)', log)[:count]
    if time_base is None or len(rows) != count:
        return []
    tick = Fraction(time_base[1])
    width, height = map(int, rows[0][1:])
    if (len(result.stdout) != count * width * height
            or any(row[1:] != rows[0][1:] or abs(int(row[0])*tick - Fraction(i, rate)) > Fraction(1, 1000)
                   for i, row in enumerate(rows, first))):
        return []
    size = width * height
    return [Image.frombytes('L', (width, height), result.stdout[i:i+size])
            for i in range(0, len(result.stdout), size)]


def stationary_subtitle_predicate(positive: Any, blank: Any) -> Callable[[Any], bool | None]:
    """Compare a greyscale subtitle crop to two fixed-position visual witnesses."""
    import numpy as np
    from PIL import Image, ImageFilter

    text = np.asarray(positive, dtype=np.int16)
    empty = np.asarray(blank, dtype=np.int16)
    if text.shape != empty.shape:
        return lambda _: None
    darkest = np.asarray(positive.filter(ImageFilter.MinFilter(5)), dtype=np.int16)
    strokes = (text > 170) & (text - darkest > 65) & (text - empty > 65)
    count = int(strokes.sum())
    if count < 24:
        return lambda _: None
    # Restrict replacement/motion checks to the local stroke footprint so moving
    # 3D gameplay scenery elsewhere in the crop does not invalidate a sharp step.
    footprint = np.asarray(Image.fromarray(strokes).filter(ImageFilter.MaxFilter(9)))
    blank_darkest = np.asarray(blank.filter(ImageFilter.MinFilter(5)), dtype=np.int16)
    replacement = (empty > 170) & (empty - blank_darkest > 65) & (empty - text > 65) & footprint
    if int(replacement.sum()) > max(4, count // 10):
        return lambda _: None
    halo = footprint & ~strokes

    def classify(frame: Any) -> bool | None:
        current = np.asarray(frame, dtype=np.int16)
        if current.shape != text.shape:
            return None
        cur_darkest = np.asarray(frame.filter(ImageFilter.MinFilter(5)), dtype=np.int16)
        foreign = int(((current > 170) & (current - cur_darkest > 65) & (current - text > 65) & halo).sum())
        if foreign > max(4, int(count * 0.15)):
            return None
        matched = int(((abs(current - text) <= 35) & (current > 150) & (current - cur_darkest > 45) & strokes).sum())
        ratio = matched / count
        if ratio >= 0.75:
            return True
        if ratio <= 0.10:
            return False
        return None

    return classify


def project_dialogue_guards(
    guards: list[dict[str, Any]], frames: list[dict[str, Any]], scope_ms: tuple[float, float]
) -> list[dict[str, Any]]:
    """Display only envelopes with actual positive evidence inside the excerpt."""
    a, b = scope_ms
    if not a < b:
        raise ValueError('Invalid dialogue display scope')
    stamps = {f['id']: f['source_ms'] for f in frames}
    result = []
    for guard in guards:
        ids = guard['evidence_frame_ids']
        if not ids or set(ids) - stamps.keys():
            raise ValueError('Dialogue projection lacks owned positive frames')
        if not any(a <= stamps[i] < b for i in ids):
            continue
        lo, hi = max(a, guard['start_ms']), min(b, guard['end_ms'])
        if hi > lo:
            result.append(dict(guard, display_start_ms=lo, display_end_ms=hi))
    return result


def editorial_dialogue_guards(
    guards: list[dict[str, Any]], decisions: list[dict[str, Any]]
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Separate generic barks from protected story; uncertainty stays protected."""
    mapping = {r['guard_id']: r for r in decisions}
    if len(mapping) != len(decisions) or set(mapping) != {g['id'] for g in guards}:
        raise ValueError('Dialogue relevance ownership is incomplete or duplicated')
    protected: list[dict[str, Any]] = []
    optional: list[dict[str, Any]] = []
    for guard in guards:
        decision = mapping[guard['id']]
        if decision['relevance'] not in {'story_dialogue', 'generic_combat_bark', 'uncertain'}:
            raise ValueError('Unknown dialogue relevance')
        ids = decision['evidence_frame_ids']
        if not ids or set(ids) - set(guard['evidence_frame_ids']):
            raise ValueError('Dialogue relevance cites foreign subtitle evidence')
        row = dict(guard, relevance=decision['relevance'], relevance_reason=decision['reason_ja'])
        (optional if row['relevance'] == 'generic_combat_bark' else protected).append(row)
    return protected, optional
