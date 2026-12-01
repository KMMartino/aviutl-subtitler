"""Conservative local acoustic cut handles, independent of semantic utterances."""
from __future__ import annotations

import re
import subprocess
from pathlib import Path
from typing import Any

from .errors import SubtitlerError


def quiet_cores(log: str, start_ms: int, end_ms: int, *, margin_ms: int = 150,
                minimum_core_ms: int = 600) -> list[tuple[int, int]]:
    """Keep 150ms of measured quiet beside sound on both sides of a cut handle."""
    result = []
    opening: float | None = None
    for kind, value in re.findall(r'silence_(start|end):\s*(-?[\d.]+)', log):
        position = start_ms + float(value)*1000
        if kind == 'start':
            opening = position
        elif opening is not None:
            a, b = max(start_ms, round(opening)+margin_ms), min(end_ms, round(position)-margin_ms)
            if b-a >= minimum_core_ms:
                result.append((a, b))
            opening = None
    if opening is not None and end_ms-round(opening) >= minimum_core_ms + 2*margin_ms:
        result.append((max(start_ms, round(opening)+margin_ms), end_ms))
    return result


def occupied_ranges(start_ms: int, end_ms: int, quiet: list[tuple[int, int]]) -> list[tuple[int, int]]:
    cursor = start_ms
    result = []
    for a, b in sorted(quiet):
        a, b = max(start_ms, a), min(end_ms, b)
        if a >= b:
            continue
        if cursor < a:
            result.append((cursor, a))
        cursor = max(cursor, b)
    if cursor < end_ms:
        result.append((cursor, end_ms))
    return result


def inspect_timing(media: Path, start_ms: int, end_ms: int, ffmpeg: str = 'ffmpeg', *,
                   minimum_quiet_ms: int = 900) -> dict[str, Any]:
    if minimum_quiet_ms < 500:
        raise ValueError('Acoustic handles require at least 500ms of quiet')
    command = [ffmpeg, '-hide_banner', '-nostats', '-ss', f'{start_ms/1000:.3f}',
               '-i', str(media), '-t', f'{(end_ms-start_ms)/1000:.3f}', '-map', '0:a:0',
               '-af', 'aformat=sample_fmts=flt:sample_rates=16000:channel_layouts=mono,'
               f'silencedetect=noise=-40dB:d={minimum_quiet_ms/1000}', '-f', 'null', '-']
    try:
        process = subprocess.run(command, capture_output=True, timeout=180, check=False,
                                 creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise SubtitlerError('Local commentary timing analysis failed') from exc
    if process.returncode:
        raise SubtitlerError('FFmpeg could not analyze commentary timing')
    quiet = quiet_cores(process.stderr.decode('utf-8', errors='replace'), start_ms, end_ms,
                        minimum_core_ms=minimum_quiet_ms-300)
    return {'method': f'mono -40dB quiet >={minimum_quiet_ms}ms, 150ms retained margins',
            'start_ms': start_ms, 'end_ms': end_ms, 'quiet_cores': quiet,
            'protected_sound': occupied_ranges(start_ms, end_ms, quiet),
            'limitation': 'Sound activity, not word recognition. Semantic continuity requires a separate decision.'}


def audible_utterances(speech: list[dict[str, Any]], timing: dict[str, Any] | None) -> list[dict[str, Any]]:
    """Trim measured quiet from marker edges; preserve parent meaning and provenance."""
    if not timing:
        return speech
    result = []
    for utterance in speech:
        if utterance.get('timing_basis'):
            result.append(utterance)
            continue
        start, end = utterance['start_ms'], utterance['end_ms']
        sounding = [(max(start, a), min(end, b)) for a, b in timing['protected_sound']
                    if a < end and start < b]
        if sounding:
            result.append({**utterance, 'semantic_start_ms': start, 'semantic_end_ms': end,
                           'start_ms': sounding[0][0], 'end_ms': sounding[-1][1]})
    return result
