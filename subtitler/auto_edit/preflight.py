"""Readiness and credential isolation for the auto-edit process."""

from __future__ import annotations

import os
import shutil
import subprocess
from pathlib import Path
from typing import TypedDict
from urllib.parse import urlsplit

from subtitler.errors import SubtitlerError
from subtitler.qwen import qwen_base_url

BLOCKED_ENV = {
    "OPENAI_API_KEY",
    "CODEX_API_KEY",
    "CODEX_ACCESS_TOKEN",
    "CODEX_HOME",
    "OPENAI_BASE_URL",
    "OPENAI_API_BASE",
    "OPENAI_ORG_ID",
    "OPENAI_ORGANIZATION",
    "OPENAI_PROJECT_ID",
    "CHATGPT_BASE_URL",
    "CODEX_CHATGPT_BASE_URL",
}
ENV_FILE_SETTINGS = {
    "CODEX_CLI_PATH",
    "CODEX_SUBUTL_HOME",
    "DASHSCOPE_API_KEY",
    "DASHSCOPE_BASE_URL",
    "PERPLEXITY_API_KEY",
    "FFMPEG_PATH",
    "FFPROBE_PATH",
    "SUBUTL_ALIGNMENT_MODEL",
}


class ProviderStatus(TypedDict):
    status: str
    detail: str
    remediation: str


class PreflightResult(TypedDict):
    ready: bool
    providers: dict[str, ProviderStatus]
    codex_home: str


def clean_environment(env: dict[str, str]) -> dict[str, str]:
    return {key: value for key, value in env.items() if key.upper() not in BLOCKED_ENV}


def auto_edit_environment(env_file: Path | None = None) -> dict[str, str]:
    env = clean_environment(dict(os.environ))
    if env_file is not None and env_file.is_file():
        for line in env_file.read_text(encoding="utf-8-sig").splitlines():
            key, separator, value = line.strip().partition("=")
            key = key.strip()
            if separator and key in ENV_FILE_SETTINGS and key not in env:
                value = value.strip()
                if len(value) >= 2 and value[0] == value[-1] and value[0] in ('"', "'"):
                    value = value[1:-1]
                env[key] = value
    return env


def _executable(name: str, path: str | None) -> Path | None:
    located = shutil.which(name, path=path)
    return Path(located).resolve() if located else None


def resolve_codex_cli(env: dict[str, str] | None = None) -> Path:
    env = dict(os.environ) if env is None else env
    configured = env.get("CODEX_CLI_PATH")
    path = env.get("PATH")
    if configured:
        command = _executable(str(Path(configured).expanduser()), path)
    else:
        command = _executable("codex.exe" if os.name == "nt" else "codex", path)
        if command is None and (shim := _executable("codex.cmd", path)):
            package = shim.parent / "node_modules" / "@openai" / "codex" / "node_modules" / "@openai"
            candidates = list(package.glob("codex-win32-*/vendor/*/bin/codex.exe"))
            command = candidates[0] if len(candidates) == 1 else None
    if command is None or command.suffix.lower() in {".cmd", ".bat", ".ps1", ".js"}:
        raise SubtitlerError("Native Codex CLI executable was not found.")
    return command


def resolve_media_tools(env: dict[str, str], ffmpeg: str | Path | None = None) -> tuple[Path, Path]:
    configured = ffmpeg or env.get("FFMPEG_PATH")
    search = env.get("PATH")
    if configured and Path(configured).expanduser().is_dir():
        configured = Path(configured).expanduser() / ("ffmpeg.exe" if os.name == "nt" else "ffmpeg")
    encoder = _executable(str(Path(configured).expanduser()) if configured else "ffmpeg", search)
    if encoder is None:
        raise SubtitlerError("FFmpeg executable was not found.")
    probe = env.get("FFPROBE_PATH")
    if probe:
        decoder = _executable(str(Path(probe).expanduser()), search)
    else:
        decoder = _executable(str(encoder.with_name("ffprobe" + encoder.suffix)), search)
        decoder = decoder or _executable("ffprobe", search)
    if decoder is None:
        raise SubtitlerError("FFprobe executable was not found.")
    return encoder, decoder


def ffmpeg_binary() -> str:
    return os.environ.get("FFMPEG_PATH", "ffmpeg")


def native_audio_endpoint(configured: str | None = None) -> str:
    base = qwen_base_url(configured)
    host = urlsplit(base).hostname or ""
    if not host.endswith(".ap-southeast-1.maas.aliyuncs.com"):
        raise SubtitlerError("Auto-edit audio evidence requires a Singapore Model Studio workspace endpoint.")
    return base


def _check(command: list[str], env: dict[str, str]) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        command,
        env=env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=20,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )


def _status(status: str, detail: str, remediation: str = "") -> ProviderStatus:
    return {"status": status, "detail": detail, "remediation": remediation}


def preflight_auto_edit(
    env_file: Path | None = None,
    codex_home: Path | None = None,
    ffmpeg: str | Path | None = None,
    *,
    environment: dict[str, str] | None = None,
) -> PreflightResult:
    providers: dict[str, ProviderStatus] = {}
    try:
        env = auto_edit_environment(env_file) if environment is None else clean_environment(environment)
    except (OSError, UnicodeError, ValueError):
        env = clean_environment(dict(os.environ))
        providers["configuration"] = _status(
            "invalid", "Could not read the auto-edit environment file.", "Choose a readable UTF-8 env file."
        )
    home = Path(codex_home or env.get("CODEX_SUBUTL_HOME") or Path.home() / ".codex-subutl").expanduser().resolve()
    try:
        executable = resolve_codex_cli(env)
    except SubtitlerError as exc:
        providers["codex_cli"] = _status(
            "missing", str(exc), "Install Codex CLI or set CODEX_CLI_PATH to its native executable."
        )
    else:
        if any((home / name).exists() for name in ("AGENTS.override.md", "AGENTS.md")):
            providers["codex_cli"] = _status(
                "invalid",
                "The inference home contains agent instructions.",
                "Choose a dedicated Codex home without AGENTS files.",
            )
        else:
            try:
                home.mkdir(parents=True, exist_ok=True)
                login = _check([str(executable), "login", "status"], dict(env, CODEX_HOME=str(home)))
                signed_in = login.returncode == 0 and any(
                    line.strip().lower().startswith("logged in using chatgpt")
                    for line in (login.stdout + "\n" + login.stderr).splitlines()
                )
            except (OSError, subprocess.SubprocessError):
                signed_in = False
            providers["codex_cli"] = (
                _status("ready", "ChatGPT subscription login verified.")
                if signed_in
                else _status(
                    "unauthenticated",
                    "Codex did not confirm a ChatGPT login.",
                    f"New-Item -ItemType Directory -Force -Path '{home}' | Out-Null; $env:CODEX_HOME = '{home}'; codex login",
                )
            )

    qwen_ready = bool(env.get("DASHSCOPE_API_KEY", "").strip())
    providers["qwen"] = (
        _status("ready", "DashScope key is configured for Qwen transcription and native audio evidence.")
        if qwen_ready
        else _status(
            "missing", "DASHSCOPE_API_KEY is missing.", "Set DASHSCOPE_API_KEY in the environment or env file."
        )
    )
    try:
        if qwen_ready:
            native_audio_endpoint(env.get("DASHSCOPE_BASE_URL", ""))
    except SubtitlerError as exc:
        providers["qwen"] = _status(
            "invalid",
            str(exc),
            "Set DASHSCOPE_BASE_URL to https://<workspace>.ap-southeast-1.maas.aliyuncs.com/compatible-mode/v1.",
        )
        qwen_ready = False
    providers["perplexity"] = (
        _status(
            "ready", "Perplexity receives vocabulary text, gameplay screenshots and subtitle images. Usage can incur charges."
        )
        if env.get("PERPLEXITY_API_KEY", "").strip()
        else _status(
            "missing", "PERPLEXITY_API_KEY is missing.", "Set PERPLEXITY_API_KEY in the environment or env file."
        )
    )
    providers["transcription"] = _status(
        "ready" if qwen_ready else "unavailable",
        "Initial and requested speech use Qwen ASR and local alignment. DashScope usage can incur charges. "
        "OpenAI API transcription and local Whisper are disabled.",
        "" if qwen_ready else "Configure DashScope to enable transcription.",
    )
    try:
        encoder, decoder = resolve_media_tools(env, ffmpeg)
        if any(_check([str(binary), "-version"], env).returncode for binary in (encoder, decoder)):
            raise SubtitlerError("FFmpeg or FFprobe failed to start.")
    except (OSError, subprocess.SubprocessError, SubtitlerError) as exc:
        providers["ffmpeg"] = _status("unavailable", str(exc), "Install both media tools or pass --ffmpeg.")
    else:
        providers["ffmpeg"] = _status("ready", f"FFmpeg and FFprobe are executable ({encoder}, {decoder}).")
    return {
        "ready": all(item["status"] == "ready" for item in providers.values()),
        "providers": providers,
        "codex_home": str(home),
    }
