"""Native linked-media review exports for the opt-in selection experiment."""
from __future__ import annotations

from pathlib import Path
import re
import textwrap
from typing import Any

from .editorial_exo import _canvas_settings, _source_layout
from .editorial_timing import audible_utterances
from .exo import generate_exo_file, time_to_frame, write_exo
from .media_layout import cover_placement, top_right_overlay_placement
from .models import ExoCompositeMediaClip, ExoMarker, ExoMediaSegment, Subtitle


def speech_review_markers(piece: dict[str, Any], speech: list[dict[str, Any]],
                          output_start: float, output_end: float, original: bool) -> list[ExoMarker]:
    """Show transcript boundaries only for original speech retained in the edit."""
    if piece['decision'] != 'keep':
        return []
    start, end = piece['start_ms'], piece['end_ms']
    scale = (output_end-output_start)/(end-start)
    def stamp(ms: int) -> float:
        return output_start+(ms-start)*scale
    markers = []
    for utterance in sorted(speech, key=lambda u: u.get('start_ms', 0)):
        if 'start_ms' not in utterance or 'end_ms' not in utterance:
            continue
        text = '\n'.join(textwrap.wrap(utterance.get('text', ''), width=38))
        spans = utterance['speech_spans'] if utterance.get('timing_basis') else [utterance]
        for span in spans:
            a, b = max(start, span['start_ms']), min(end, span['end_ms'])
            if a >= b:
                continue
            flags = 'SPEECH '
            if a > span['start_ms'] or b < span['end_ms']:
                flags += 'PARTIAL / 境界で分割 '
            markers.append(ExoMarker(stamp(a), stamp(b),
                f"{flags}{utterance.get('id', '')} | source {a/1000:.2f}-{b/1000:.2f}s\n{text}"))
    return markers


def write_selection_exos(prefix: Path, source: dict[str, Any], evidence: dict[str, Any],
                         plan: dict[str, Any], pieces: list[dict[str, Any]]) -> dict[str, str]:
    settings = _canvas_settings([source])
    vw, vh, aw, ah, _ = _source_layout(source)
    primary = cover_placement(settings.width, settings.height, vw, vh)
    overlay = top_right_overlay_placement(settings.width, settings.height, aw, ah)
    reviewed_speech = audible_utterances(evidence.get('speech', []), evidence.get('acoustic_timing'))
    def export(path: Path, selected: list[dict[str, Any]], original: bool) -> None:
        clips, markers, captions, utterances = [], [], [], []
        frame = 1
        section_ranges: dict[int, list[float]] = {}
        for group, piece in enumerate(selected, 1):
            source_frame = time_to_frame(piece['start_ms']/1000, settings.rate)
            count = max(1, time_to_frame(piece['end_ms']/1000, settings.rate)-source_frame)
            segment = ExoMediaSegment(frame, frame+count-1, source_frame, group)
            clips.append(ExoCompositeMediaClip(
                video_path=Path(source['visual_path']),
                audio_path=Path(source.get('export_audio', {}).get('primary_path') or source['visual_path']),
                overlay_video_path=Path(source['audio_path']),
                overlay_audio_path=Path(source.get('export_audio', {}).get('overlay_path') or source['audio_path']),
                segment=segment, video_crop=primary.crop, video_scale_percent=primary.scale_percent,
                video_x=primary.x, video_y=primary.y, overlay_crop=overlay.crop,
                overlay_scale_percent=overlay.scale_percent, overlay_x=overlay.x, overlay_y=overlay.y,
                overlay_audio_volume=0 if piece['decision'] == 'condense' and not original else 100))
            a, b = (frame-1)/settings.rate, (frame+count-1)/settings.rate
            sid = piece['section']
            section_ranges.setdefault(sid, [a, b])[1] = b
            note = piece.get('safety_override', '') or piece.get('uncertainty', '')
            wrapped = '\n'.join(textwrap.wrap(note or piece['reason'], width=32))
            markers.append(ExoMarker(a, b, f"{sid:02} {piece['decision'].upper()} | source {piece['start_ms']/1000:.2f}-{piece['end_ms']/1000:.2f}s\n{wrapped}"))
            utterances.extend(speech_review_markers(piece, reviewed_speech, a, b, original))
            frame += count
        if not original:
            for sid, (a, b) in section_ranges.items():
                section = plan['sections'][sid-1]
                if section['decision'] != 'condense':
                    continue
                sentences = [dict(s) for s in section['narration']]
                sentences[0]['text'] = section.get('narration_lead_in', '') + sentences[0]['text']
                sentences[-1]['text'] += section.get('narration_handoff', '')
                weight = sum(len(s['text']) for s in sentences)
                cursor = a
                for sentence in sentences:
                    end = cursor+(b-a)*len(sentence['text'])/weight
                    wrapped = '\n'.join(textwrap.wrap(sentence['text'], width=28))
                    captions.append(Subtitle(cursor, end, '【ナレーション要点・要収録】\n'+wrapped))
                    cursor = end
        content = generate_exo_file(captions, settings, (frame-1)/settings.rate,
            insert_initial_empty=False, composite_media_clips=clips, subtitle_background=False,
            additional_marker_layers=[markers], reference_marker_layers=[utterances], segment_number_markers=[])
        # The generic writer converts a duration to a one-based position. This
        # assembly already owns an exact frame count; avoid a blank trailing frame.
        content = re.sub(r'(?m)^length=\d+$', f'length={frame-1}', content, count=1)
        write_exo(path, content)

    edited = prefix.with_name(prefix.name+'-edited.exo')
    original = prefix.with_name(prefix.name+'-source.exo')
    export(edited, pieces, False)
    source_pieces = []
    for i, section in enumerate(plan['sections'], 1):
        common = {'section': i, 'decision': section['decision'], 'reason': section['reason'],
                  'safety_override': section.get('safety_override', ''), 'uncertainty': section['uncertainty']}
        cursor = section['start_ms']
        for kept in section.get('kept_ranges', []):
            if cursor < kept['start_ms']:
                source_pieces.append({**common, 'start_ms': cursor, 'end_ms': kept['start_ms'],
                                      'decision': 'remove', 'reason': 'Within-event trim: '+section['reason']})
            source_pieces.append({**common, **kept})
            cursor = kept['end_ms']
        if cursor < section['end_ms']:
            source_pieces.append({**common, 'start_ms': cursor, 'end_ms': section['end_ms'],
                                  'decision': 'remove' if section.get('kept_ranges') else section['decision']})
    export(original, source_pieces, True)
    return {'edited_exo': str(edited), 'source_exo': str(original)}
