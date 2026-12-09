"""Export Auto-Edit EXO objects as native KTIUTL modules."""

from __future__ import annotations

import configparser
import json
from math import ceil, gcd, isfinite
from pathlib import Path
import re
import subprocess
import tempfile
import tomllib


MAX_OBJECTS = 15_000
MAX_LAYER = 100
MAX_KUP_FRAMES = 10_368_000
MAX_KUP_EFFECTS = 12
_OBJECT_TYPES = ("video", "audio", "text", "シーンチェンジ")

_TomlValue = str | int | float | dict[str, "_TomlValue"]
_Effect = dict[str, _TomlValue]


def _quote(value: str) -> str:
    # JSON's basic string escapes also work in TOML, which additionally forbids raw DEL.
    return json.dumps(value, ensure_ascii=False).replace("\x7f", r"\u007f")


def _key(value: str) -> str:
    return value if re.fullmatch(r"[A-Za-z0-9_-]+", value) else _quote(value)


def _toml(value: _TomlValue) -> str:
    if isinstance(value, dict):
        fields = ", ".join(f"{_key(key)} = {_toml(item)}" for key, item in value.items())
        return "{ " + fields + " }"
    if isinstance(value, str):
        return _quote(value)
    if isinstance(value, float) and not isfinite(value):
        raise ValueError("Effect values must be finite")
    return str(value)


def _seconds(frames: int, rate: int, scale: int) -> str:
    numerator = frames * scale
    divisor = gcd(numerator, rate)
    numerator //= divisor
    denominator = rate // divisor
    return f"{numerator}s" if denominator == 1 else f"{numerator}/{denominator}s"


def _draw(section: configparser.SectionProxy | None, *, text: bool = False) -> _Effect:
    effect: _Effect = {"type": "draw"}
    if section is None:
        return effect
    defaults = {"x": 0.0, "y": 0.0, "z": 0.0, "拡大率": 100.0, "透明度": 0.0}
    keys = ("x", "y", "透明度") if text else tuple(defaults)
    tracks: _Effect = {}
    changed = False
    for key in keys:
        if key in section:
            value = float(section[key])
            nondefault = value != defaults[key]
            changed |= nondefault
            if nondefault or not text:
                tracks[key] = value
    if changed:
        effect["tracks"] = tracks
    return effect


def _parse_fraction(text: str | None) -> tuple[int, int] | None:
    if not text or "/" not in text:
        return None
    numerator_text, _, denominator_text = text.partition("/")
    try:
        numerator = int(numerator_text)
        denominator = int(denominator_text)
    except ValueError:
        return None
    if numerator <= 0 or denominator <= 0:
        return None
    divisor = gcd(numerator, denominator)
    return numerator // divisor, denominator // divisor


def _probe_video_settings(
    file_path: str,
    *,
    min_frames: int,
    fallback_fps: tuple[int, int],
) -> dict[str, int]:
    rate, scale = fallback_fps
    frames = max(1, min_frames)
    candidate = Path(file_path)
    if candidate.is_file():
        try:
            completed = subprocess.run(
                [
                    "ffprobe",
                    "-v",
                    "error",
                    "-select_streams",
                    "v:0",
                    "-show_entries",
                    "stream=nb_frames,r_frame_rate,avg_frame_rate,duration:format=duration",
                    "-of",
                    "json",
                    str(candidate),
                ],
                check=True,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
            )
            payload = json.loads(completed.stdout)
            streams = payload.get("streams") or []
            if streams:
                stream = streams[0]
                parsed_fps = (
                    _parse_fraction(stream.get("r_frame_rate"))
                    or _parse_fraction(stream.get("avg_frame_rate"))
                )
                if parsed_fps is not None:
                    rate, scale = parsed_fps
                nb_frames_raw = stream.get("nb_frames")
                probed_frames = 0
                if nb_frames_raw is not None:
                    try:
                        probed_frames = int(nb_frames_raw)
                    except (TypeError, ValueError):
                        probed_frames = 0
                if probed_frames <= 0:
                    duration_raw = stream.get("duration") or payload.get("format", {}).get("duration")
                    if duration_raw is not None:
                        try:
                            duration = float(duration_raw)
                        except (TypeError, ValueError):
                            duration = 0.0
                        if isfinite(duration) and duration > 0:
                            probed_frames = max(1, round(duration * rate / scale))
                if probed_frames > frames:
                    frames = probed_frames
        except (OSError, subprocess.SubprocessError, json.JSONDecodeError, KeyError, IndexError, TypeError, ValueError):
            pass
    return {"frames": frames, "rate": rate, "scale": scale}


def _video(
    source: configparser.SectionProxy,
    filters: dict[str, configparser.SectionProxy],
    video_settings: dict[str, int] | None = None,
) -> list[_Effect]:
    position = source.getint("再生位置", fallback=1)
    if position < 1:
        raise ValueError("Video source frames must be at least 1")
    tracks: _Effect = {"再生位置": position}
    speed = source.getfloat("再生速度", fallback=100.0)
    if speed != 100.0:
        tracks["再生速度"] = speed
    video_effect: _Effect = {"type": "video", "file": source["file"], "tracks": tracks}
    if video_settings is not None:
        video_effect["settings"] = {
            "frames": video_settings["frames"],
            "rate": video_settings["rate"],
            "scale": video_settings["scale"],
        }
    effects: list[_Effect] = [video_effect]
    if (crop := filters.get("クリッピング")) is not None:
        clipping: _Effect = {"type": "クリッピング", "tracks": {
            key: crop.getint(key, fallback=0) for key in ("上", "下", "左", "右")
        }}
        if (move_center := crop.getint("中心の位置を変更", fallback=0)) != 0:
            if move_center != 1:
                raise ValueError("Clipping center option must be 0 or 1")
            clipping["checks"] = {"中心の位置を変更": move_center}
        effects.append(clipping)
    effects.append(_draw(filters.get("標準描画")))
    return effects


def _audio(source: configparser.SectionProxy, playback: configparser.SectionProxy | None) -> list[_Effect]:
    linked = source.getint("動画ファイルと連携", fallback=0)
    if linked not in (0, 1):
        raise ValueError("Audio linkage must be 0 or 1")
    volume = 100.0 if playback is None else playback.getfloat("音量", fallback=100.0)
    effect: _Effect = {"type": "playback"}
    if volume != 100.0:
        effect["tracks"] = {"音量": volume}
    return [{
        "type": "audio",
        "file": source["file"],
        "tracks": {"再生位置": source.getfloat("再生位置", fallback=0.0)},
        "checks": {"動画ファイルと連携": linked},
    }, effect]


def _text(source: configparser.SectionProxy, draw: configparser.SectionProxy | None) -> list[_Effect]:
    content = bytes.fromhex(source["text"]).decode("utf-16-le").rstrip("\0")
    settings: _Effect = {"font": source.get("font", "")}
    if color := source.get("color"):
        settings["color"] = "#" + color.removeprefix("#")
    return [{
        "type": "text", "content": content, "tracks": {"サイズ": int(source["サイズ"])}, "settings": settings,
    }, _draw(draw, text=True)]


def _effects(
    sections: list[configparser.SectionProxy],
    *,
    video_settings: dict[str, int] | None = None,
) -> tuple[str, list[_Effect]]:
    source = sections[0] if sections else None
    if source is None:
        raise ValueError("Missing EXO effect stack")
    filters = {section.get("_name", ""): section for section in reversed(sections[1:])}
    kind = source.get("_name", "")
    match kind:
        case "動画ファイル":
            return "video", _video(source, filters, video_settings=video_settings)
        case "音声ファイル":
            return "audio", _audio(source, filters.get("標準再生"))
        case "テキスト":
            return "text", _text(source, filters.get("標準描画"))
        case "シーンチェンジ":
            return kind, [{
                "type": kind,
                "settings": {"type": source.getint("type", fallback=0)},
                "tracks": {"調整": source.getfloat("調整", fallback=28.0)},
            }]
        case _:
            raise ValueError(f"Unsupported EXO object type: {kind!r}")


def _parse_exo(exo_text: str) -> configparser.ConfigParser:
    config = configparser.ConfigParser(interpolation=None, delimiters=("=",))
    try:
        config.read_string(exo_text)
    except configparser.Error as exc:
        raise ValueError("Invalid EXO header or section syntax") from exc
    if "exedit" not in config:
        raise ValueError("Invalid EXO header or section syntax")
    return config


def _render_objects(
    config: configparser.ConfigParser,
    *,
    timeline_fps: tuple[int, int],
    module_fps: tuple[int, int] | None = None,
) -> list[str]:
    objects = [section for section in config.sections() if section.isdecimal()]
    if module_fps is not None and not 1 <= len(objects) <= MAX_OBJECTS:
        raise ValueError(f"KTM requires between 1 and {MAX_OBJECTS} objects")
    if len(objects) > MAX_OBJECTS:
        raise ValueError(f"KUP supports at most {MAX_OBJECTS} objects")
    stacks: dict[str, list[tuple[int, configparser.SectionProxy]]] = {}
    for section in config.sections():
        owner, _, slot = section.partition(".")
        if owner.isdecimal() and slot.isdecimal():
            stacks.setdefault(owner, []).append((int(slot), config[section]))

    # Pre-scan video objects so KTIUTL video decoder metadata (frames/rate/scale)
    # is populated once per referenced media file.
    video_min_frames: dict[str, int] = {}
    for section in objects:
        obj = config[section]
        stack = [effect for _, effect in sorted(stacks.get(section, []), key=lambda entry: entry[0])]
        if not stack or stack[0].get("_name", "") != "動画ファイル":
            continue
        source = stack[0]
        file_path = source.get("file", "")
        if not file_path:
            continue
        try:
            start, end = int(obj["start"]), int(obj["end"])
            position = source.getint("再生位置", fallback=1)
            speed = source.getfloat("再生速度", fallback=100.0)
        except (KeyError, ValueError):
            continue
        if start >= 1 and end >= start and position >= 1:
            duration_frames = end - start + 1
            speed_factor = speed / 100.0 if isfinite(speed) and speed > 100.0 else 1.0
            required_frames = position + ceil(duration_frames * speed_factor) - 1
            previous = video_min_frames.get(file_path, 1)
            if required_frames > previous:
                video_min_frames[file_path] = required_frames

    probed_video_settings: dict[str, dict[str, int]] = {
        file_path: _probe_video_settings(file_path, min_frames=min_frames, fallback_fps=timeline_fps)
        for file_path, min_frames in video_min_frames.items()
    }

    lines: list[str] = []
    for index, section in enumerate(objects, start=1):
        obj = config[section]
        try:
            start, end, layer = int(obj["start"]), int(obj["end"]), int(obj["layer"])
            if not 1 <= layer <= MAX_LAYER:
                raise ValueError(f"layer must be in 1..{MAX_LAYER}")
            if not 1 <= start <= end:
                raise ValueError("EXO start must be at least 1 and duration must be positive")
            stack = [effect for _, effect in sorted(stacks.get(section, []), key=lambda entry: entry[0])]
            group = obj.getint("group", fallback=0)
            source = stack[0] if stack else None
            video_settings: dict[str, int] | None = None
            if source is not None and source.get("_name", "") == "動画ファイル":
                file_path = source.get("file", "")
                video_settings = probed_video_settings.get(file_path)
            kind, effects = _effects(stack, video_settings=video_settings)
            start_frame, duration_frames = start - 1, end - start + 1
            if module_fps is None:
                start_value, duration_value = str(start_frame), str(duration_frames)
            else:
                start_value = _quote(_seconds(start_frame, *module_fps))
                duration_value = _quote(_seconds(duration_frames, *module_fps))
            lines.extend((
                "",
                f"[{_key(kind)}.o{index:04d}]",
                f"layer = {layer}",
                f"start = {start_value}",
                f"duration = {duration_value}",
            ))
            if kind in ("video", "audio") and group:
                lines.append(f'group = "g{group}"')
            lines.append("effects = [")
            lines.extend(f"    {_toml(effect)}," for effect in effects)
            lines.append("]")
        except (KeyError, ValueError) as exc:
            raise ValueError(f"EXO object [{section}]: {exc}") from exc
    return lines


def exo_to_ktm(exo_text: str, *, name: str | None = None) -> str:
    """Convert supported EXO media, text and scene-change objects to KTM."""
    config = _parse_exo(exo_text)
    header = config["exedit"]
    try:
        rate = header.getint("rate", fallback=60)
        scale = header.getint("scale", fallback=1)
    except ValueError as exc:
        raise ValueError("Invalid EXO header or section syntax") from exc
    if rate <= 0 or scale <= 0:
        raise ValueError("EXO rate and scale must be positive")

    lines = ['format = "ktm/1"']
    if name is not None:
        lines.append(f"name = {_quote(name)}")
    lines.extend(_render_objects(config, timeline_fps=(rate, scale), module_fps=(rate, scale)))
    return "\n".join(lines) + "\n"


def _verify_kup(content: str) -> None:
    document = tomllib.loads(content)
    if document.get("format") != "kup/1" or not isinstance(project := document.get("project"), dict):
        raise ValueError("KUP format or project table is missing")
    size = project.get("size")
    if not isinstance(size, list) or len(size) != 2 or any(
        type(dimension) is not int or not 1 <= dimension <= 32767 for dimension in size
    ):
        raise ValueError("KUP project size must contain two integer dimensions in 1..32767")
    fps = project.get("fps")
    if not isinstance(fps, list) or len(fps) != 2 or any(type(part) is not int for part in fps):
        raise ValueError("KUP project fps must be an integer rate and scale")
    rate, scale = fps
    if not (1 <= scale <= 10_000 and scale <= rate <= min(240_000, 240 * scale)):
        raise ValueError("KUP project fps must be in 1..240 with a valid rate and scale")
    audio_rate = project.get("audio_rate")
    if type(audio_rate) is not int or audio_rate != 48_000:
        raise ValueError("KUP project audio_rate must be 48000")

    count = 0
    for kind in _OBJECT_TYPES:
        for identity, obj in document.get(kind, {}).items():
            count += 1
            if count > MAX_OBJECTS:
                raise ValueError(f"KUP supports at most {MAX_OBJECTS} objects")
            start, duration, layer = obj.get("start"), obj.get("duration"), obj.get("layer")
            if (
                type(start) is not int or type(duration) is not int
                or start < 0 or duration < 1 or start + duration > MAX_KUP_FRAMES
            ):
                raise ValueError(f"KUP object {identity} has a frame range outside 0..{MAX_KUP_FRAMES - 1}")
            if type(layer) is not int or not 1 <= layer <= MAX_LAYER:
                raise ValueError(f"KUP object {identity} must use a layer in 1..{MAX_LAYER}")
            effects = obj.get("effects")
            if not isinstance(effects, list) or not 1 <= len(effects) <= MAX_KUP_EFFECTS:
                raise ValueError(f"KUP object {identity} must have between 1 and {MAX_KUP_EFFECTS} effects")


def exo_to_kup(exo_text: str, *, name: str | None = None) -> str:
    """Convert supported EXO objects to a validated, frame-based KUP project."""
    config = _parse_exo(exo_text)
    header = config["exedit"]
    try:
        width, height, rate, scale, audio_rate = (
            int(header[key]) for key in ("width", "height", "rate", "scale", "audio_rate")
        )
    except (KeyError, ValueError) as exc:
        raise ValueError("KUP requires integer EXO width, height, rate, scale and audio_rate") from exc
    lines = [
        'format = "kup/1"',
        "",
        "[project]",
        f"size = [{width}, {height}]",
        f"fps = [{rate}, {scale}]",
        f"audio_rate = {audio_rate}",
    ]
    if name is not None:
        lines.append(f"name = {_quote(name)}")
    lines.extend(_render_objects(config, timeline_fps=(rate, scale)))
    content = "\n".join(lines) + "\n"
    _verify_kup(content)
    return content


def _write_export(destination: Path, content: str) -> Path:
    destination.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=destination.parent, delete=False) as handle:
        pending = Path(handle.name)
    try:
        pending.write_bytes(content.encode("utf-8"))
        pending.replace(destination)
    finally:
        pending.unlink(missing_ok=True)
    return destination


def convert_exo_file_to_ktm(exo_path: Path, ktm_path: Path | None = None, *, name: str | None = None) -> Path:
    """Validate and atomically write a UTF-8 KTM beside the EXO by default."""
    destination = exo_path.with_suffix(".ktm") if ktm_path is None else ktm_path
    content = exo_to_ktm(exo_path.read_text(encoding="cp932"), name=name)
    tomllib.loads(content)
    return _write_export(destination, content)


def convert_exo_file_to_kup(exo_path: Path, kup_path: Path | None = None, *, name: str | None = None) -> Path:
    """Validate and atomically write a UTF-8 KUP beside the EXO by default."""
    destination = exo_path.with_suffix(".kup") if kup_path is None else kup_path
    content = exo_to_kup(exo_path.read_text(encoding="cp932"), name=name)
    return _write_export(destination, content)
