"""Source-bound operational fixtures and paired review export."""

from dataclasses import replace
from pathlib import Path
import hashlib
import json
import math
import re
import subprocess
from .preflight import ffmpeg_binary

import soundfile as sf

from subtitler.editorial_exo import _canvas_settings, _source_layout
from subtitler.exo import generate_exo_file, time_to_frame, write_exo
from subtitler.media_layout import cover_placement, top_right_overlay_placement, wide_recording_placements
from subtitler.models import ExoCompositeMediaClip, ExoMarker, ExoMediaSegment


def load(path):
    return json.loads(Path(path).read_text(encoding="utf-8"))


def save(path, value):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2), encoding="utf-8")


CROSSFADE = Path(__file__).with_name("assets") / "crossfade.exo"


def nested_marker_layers(markers: list[ExoMarker], *, rate: int = 60) -> list[list[ExoMarker]]:
    """Keep complete overlapping annotations on separate EXO layers."""
    layers: list[list[ExoMarker]] = [[]]
    layer_ends = [0]

    def frame_time(frame: int) -> float:
        # Prevent a grid-aligned boundary from flooring to the preceding frame.
        seconds = frame / rate
        return math.nextafter(seconds, math.inf) if time_to_frame(seconds, rate) <= frame else seconds

    for marker in sorted(markers, key=lambda m: (m.start_time, m.end_time)):
        if marker.end_time <= marker.start_time:
            continue
        start = math.floor(marker.start_time * rate + 1e-7)
        end = max(start + 1, math.floor(marker.end_time * rate + 1e-7))
        for i, layer_end in enumerate(layer_ends):
            if layer_end <= start:
                break
        else:
            i = len(layers)
            layers.append([])
            layer_ends.append(0)
        layers[i].append(replace(marker, start_time=frame_time(start), end_time=frame_time(end)))
        layer_ends[i] = end
    return layers


def extract(s, role, a, b, destination, rate=16000):
    """Extract an excerpt from explicitly supplied source metadata."""
    path = Path(s["visual_path"] if role == "game" else s["audio_path"])
    if not 1000 <= a < b <= s["duration_ms"]:
        raise ValueError("Invalid excerpt coverage")
    destination = Path(destination)
    destination.parent.mkdir(parents=True, exist_ok=True)
    if not destination.exists():
        subprocess.run(
            [
                ffmpeg_binary(),
                "-v",
                "error",
                "-nostdin",
                "-y",
                "-ss",
                str(a / 1000 - 1),
                "-i",
                str(path),
                "-t",
                str((b - a) / 1000 + 1.2),
                "-map",
                "0:a:0",
                "-af",
                f"aresample={rate},atrim=start_sample={rate}:end_sample={round((b - a + 1000) * rate / 1000)}",
                "-ar",
                str(rate),
                "-c:a",
                "pcm_f32le",
                str(destination),
            ],
            check=True,
        )
    pcm, sr = sf.read(destination, dtype="float32", always_2d=True)
    if sr != rate or len(pcm) != round((b - a) * rate / 1000):
        raise ValueError("Native fixture coverage mismatch")
    return pcm, {
        "source_id": s["source_id"],
        "audio_role": role,
        "source_path": str(path),
        "source_interval_ms": [a, b],
        "audio_track": 0,
        "sample_rate": rate,
        "audio_path": str(destination.resolve()),
        "audio_sha256": hashlib.sha256(destination.read_bytes()).hexdigest(),
        "source_fingerprint": s["fingerprint"] if role == "game" else s["audio_fingerprint"],
    }


def review(workspace, s, name, sections, marker_rows=(), *, show_labels=True, mute_game=False, mute_mic=False):
    """Render (start_ms, end_ms, label) sections from one explicit source."""
    settings = _canvas_settings([s])
    vw, vh, aw, ah, wide_layout = _source_layout(s)
    video_path = Path(s["visual_path"])
    if wide_layout is not None:
        primary, overlay = wide_recording_placements(wide_layout)
        overlay_path = video_path
    else:
        primary = cover_placement(settings.width, settings.height, vw, vh)
        overlay = top_right_overlay_placement(settings.width, settings.height, aw, ah)
        overlay_path = Path(s["audio_path"]) if s["media_mode"] == "paired" else None
    clips, labels, mappings = [], [], []
    cursor = 1
    for a, b, label in sections:
        first, after = time_to_frame(a / 1000, 60), time_to_frame(b / 1000, 60)
        count = after - first
        clips.append(
            ExoCompositeMediaClip(
                video_path=video_path,
                audio_path=video_path,
                overlay_video_path=overlay_path,
                overlay_audio_path=overlay_path,
                overlay_audio_volume=0.0 if wide_layout is not None else 100.0,
                segment=ExoMediaSegment(cursor, cursor + count - 1, first, len(clips) + 1),
                video_crop=primary.crop,
                video_scale_percent=primary.scale_percent,
                video_x=primary.x,
                video_y=primary.y,
                overlay_crop=overlay.crop,
                overlay_scale_percent=overlay.scale_percent,
                overlay_x=overlay.x,
                overlay_y=overlay.y,
            )
        )
        if show_labels:
            labels.append(ExoMarker((cursor - 1) / 60, (cursor + count - 1) / 60, label))
        mappings.append(
            {
                "source_id": s["source_id"],
                "source_interval_ms": [a, b],
                "review_interval_sec": [(cursor - 1) / 60, (cursor + count - 1) / 60],
                "label": label,
            }
        )
        cursor += count
    # Keep the first lane of each annotation type in its established position.
    annotation_layers = [nested_marker_layers(list(markers), rate=settings.rate) for markers in marker_rows]
    base_layers = [layers[0] for layers in annotation_layers]
    extra_layers = [lane for layers in annotation_layers for lane in layers[1:]]
    text = generate_exo_file(
        [],
        settings,
        (cursor - 1) / 60,
        insert_initial_empty=False,
        composite_media_clips=clips,
        segment_number_markers=[],
        event_marker_layers=[labels, *base_layers, *extra_layers],
    )
    text = re.sub(r"(?m)^length=\d+$", f"length={cursor - 1}", text, count=1)
    if mute_game or mute_mic:
        blocks = re.split(r"(?=\[\d+\]\r?\n)", text)
        text = "".join(
            block.replace("音量=100.0", "音量=0.0")
            if (
                (mute_game and re.search(r"(?m)^layer=2\r?$", block))
                or (mute_mic and re.search(r"(?m)^layer=4\r?$", block))
            )
            else block
            for block in blocks
        )
    path = workspace / "reviews" / (name + ".exo")
    write_exo(path, text)
    save(
        path.with_suffix(".json"),
        {"sections": mappings, "frames": cursor - 1, "game_muted": mute_game, "mic_muted": mute_mic},
    )
    return path
