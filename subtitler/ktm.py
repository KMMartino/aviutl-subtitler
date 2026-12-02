"""Export Auto-Edit EXO objects as native KTIUTL modules."""

from __future__ import annotations

import configparser
import json
from math import gcd, isfinite
from pathlib import Path
import re
import tempfile
import tomllib


MAX_OBJECTS = 15_000
MAX_LAYER = 100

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
        raise ValueError("KTM effect values must be finite")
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


def _video(source: configparser.SectionProxy, filters: dict[str, configparser.SectionProxy]) -> list[_Effect]:
    position = source.getint("再生位置", fallback=1)
    if position < 1:
        raise ValueError("Video source frames must be at least 1")
    tracks: _Effect = {"再生位置": position}
    speed = source.getfloat("再生速度", fallback=100.0)
    if speed != 100.0:
        tracks["再生速度"] = speed
    effects: list[_Effect] = [{"type": "video", "file": source["file"], "tracks": tracks}]
    if (crop := filters.get("クリッピング")) is not None:
        effects.append({"type": "クリッピング", "tracks": {
            key: crop.getint(key, fallback=0) for key in ("上", "下", "左", "右")
        }})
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


def _effects(sections: list[configparser.SectionProxy]) -> tuple[str, list[_Effect]]:
    source = sections[0] if sections else None
    if source is None:
        raise ValueError("Missing EXO effect stack")
    filters = {section.get("_name", ""): section for section in reversed(sections[1:])}
    kind = source.get("_name", "")
    match kind:
        case "動画ファイル":
            return "video", _video(source, filters)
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


def exo_to_ktm(exo_text: str, *, name: str | None = None) -> str:
    """Convert supported EXO media, text and scene-change objects to KTM."""
    config = configparser.ConfigParser(interpolation=None, delimiters=("=",))
    try:
        config.read_string(exo_text)
        header = config["exedit"]
        rate = header.getint("rate", fallback=60)
        scale = header.getint("scale", fallback=1)
    except (configparser.Error, KeyError, ValueError) as exc:
        raise ValueError("Invalid EXO header or section syntax") from exc
    if rate <= 0 or scale <= 0:
        raise ValueError("EXO rate and scale must be positive")

    objects = [section for section in config.sections() if section.isdecimal()]
    if not 1 <= len(objects) <= MAX_OBJECTS:
        raise ValueError(f"KTM requires between 1 and {MAX_OBJECTS} objects")
    stacks: dict[str, list[tuple[int, configparser.SectionProxy]]] = {}
    for section in config.sections():
        owner, _, slot = section.partition(".")
        if owner.isdecimal() and slot.isdecimal():
            stacks.setdefault(owner, []).append((int(slot), config[section]))

    lines = ['format = "ktm/1"']
    if name is not None:
        lines.append(f"name = {_quote(name)}")
    for index, section in enumerate(objects, start=1):
        obj = config[section]
        try:
            start, end, layer = int(obj["start"]), int(obj["end"]), int(obj["layer"])
            if not 1 <= layer <= MAX_LAYER:
                raise ValueError(f"KTM layer must be in 1..{MAX_LAYER}")
            if not 1 <= start <= end:
                raise ValueError("EXO start must be at least 1 and duration must be positive")
            stack = [effect for _, effect in sorted(stacks.get(section, []), key=lambda entry: entry[0])]
            kind, effects = _effects(stack)
            lines.extend((
                "",
                f"[{_key(kind)}.o{index:04d}]",
                f"layer = {layer}",
                f'start = "{_seconds(start - 1, rate, scale)}"',
                f'duration = "{_seconds(end - start + 1, rate, scale)}"',
            ))
            if kind in ("video", "audio") and (group := obj.getint("group", fallback=0)):
                lines.append(f'group = "g{group}"')
            lines.append("effects = [")
            lines.extend(f"    {_toml(effect)}," for effect in effects)
            lines.append("]")
        except (KeyError, ValueError) as exc:
            raise ValueError(f"EXO object [{section}]: {exc}") from exc
    return "\n".join(lines) + "\n"


def convert_exo_file_to_ktm(exo_path: Path, ktm_path: Path | None = None, *, name: str | None = None) -> Path:
    """Validate and atomically write a UTF-8 KTM beside the EXO by default."""
    destination = exo_path.with_suffix(".ktm") if ktm_path is None else ktm_path
    content = exo_to_ktm(exo_path.read_text(encoding="cp932"), name=name)
    tomllib.loads(content)
    destination.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=destination.parent, delete=False) as handle:
        pending = Path(handle.name)
    try:
        pending.write_bytes(content.encode("utf-8"))
        pending.replace(destination)
    finally:
        pending.unlink(missing_ok=True)
    return destination
