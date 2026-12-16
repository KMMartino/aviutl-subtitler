"""Managed checkpoint and product entry point for the canonical auto-edit stages."""

from __future__ import annotations

import argparse
from contextlib import contextmanager
from dataclasses import asdict
from fractions import Fraction
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import time
from typing import Any, Iterator, Literal

from subtitler.artifact_io import write_json_artifact
from subtitler.config import project_root
from subtitler.editorial_canonical_profile import PLANNER_CONTEXT
from subtitler.editorial_project import (
    EDITORIAL_STAGE_VERSIONS,
    EditorialProjectOptions,
    EditorialSourceInput,
    create_editorial_project,
    load_editorial_checkpoint,
    unresolved_editorial_sources,
    write_editorial_checkpoint,
)
from subtitler.editorial_resume import inspect_editorial_resume
from subtitler.editorial_test_pipeline import STAGES, completed_prefix, execute_stages
from subtitler.errors import SubtitlerError
from subtitler.ktm import convert_exo_file_to_ktm, convert_exo_file_to_kup
from subtitler.media_identity import fingerprint_source
from subtitler.media_layout import GAMEPLAY_ASPECT, VideoGeometry, WideRecordingLayout, analyze_wide_recording

from .preflight import (
    auto_edit_environment,
    clean_environment,
    preflight_auto_edit,
    resolve_codex_cli,
    resolve_media_tools,
)
from .verify_review import verify

# Dialogue detection and consolidation feed terminology before the first transcription.
AUTO_EDIT_VERSIONS = dict(
    EDITORIAL_STAGE_VERSIONS,
    source_probe=EDITORIAL_STAGE_VERSIONS["source_probe"] + 1,
    transcription=EDITORIAL_STAGE_VERSIONS["transcription"] + 7,
)
# Wide sources bind a new source-probe contract. Existing workspaces retain their evidence.
WIDE_AUTO_EDIT_VERSIONS = dict(AUTO_EDIT_VERSIONS, source_probe=AUTO_EDIT_VERSIONS["source_probe"] + 1)
FORMAT_VERSION = 1
ALIGNMENT_MODEL = "MahmoudAshraf/mms-300m-1130-forced-aligner"
STAGE_BOUNDARIES = dict(
    zip(
        STAGES,
        (
            "transcription",
            "visual_learning",
            "semantic_spans",
            "local_reconciliation",
            "global_reconciliation",
            "action_planning",
            "action_planning",
            "action_planning",
            "action_planning",
            "action_planning",
            "action_planning",
            "editorial_assets",
        ),
    )
)


def _read(path: Path) -> dict[str, Any]:
    value = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(value, dict):
        raise SubtitlerError(f"Expected a JSON object in {path}.")
    return value


def is_managed_checkpoint(path: Path) -> bool:
    try:
        return "auto_edit" in _read(path)
    except (OSError, ValueError, SubtitlerError):
        return False  # The regular checkpoint loader reports the original error.


def _metadata(project: dict[str, Any]) -> dict[str, Any]:
    value = project.get("auto_edit")
    if not isinstance(value, dict) or value.get("version") != FORMAT_VERSION:
        raise SubtitlerError("Unsupported auto-edit checkpoint format.")
    return value


def _canonical_state(project: dict[str, Any]) -> dict[str, Any]:
    meta = _metadata(project)
    root = Path(meta["workspace"])
    path = root / "canonical-state.json"
    if not path.exists():
        return {}
    _check_workspace(root, project)
    state = _read(path)
    if state.get("source_id") != project["sources"][0]["source_id"]:
        raise SubtitlerError("Canonical workspace is bound to a different source.")
    return state


def _stage_versions(source: dict[str, Any]) -> dict[str, int]:
    return WIDE_AUTO_EDIT_VERSIONS if source.get("wide_layout") else AUTO_EDIT_VERSIONS


def _view(project: dict[str, Any]) -> dict[str, Any]:
    meta = _metadata(project)
    canonical = _canonical_state(project)
    stages = canonical.get("stages", {})
    status = canonical.get("status", "pending")
    if status == "running":
        # An OS-level stop may leave the last atomic state marked running.
        status = "running" if _workspace_active(Path(meta["workspace"])) else "interrupted"
    return {
        "workspace": meta["workspace"],
        "output": meta["output"],
        "status": status,
        "stages": {name: stages.get(name, {}).get("status", "pending") for name in STAGES},
        "outputs": canonical.get("outputs", {}),
        "compatible": not canonical or canonical.get("versions") == _stage_versions(project["sources"][0]),
    }


def inspect_checkpoint(project: dict[str, Any], specs: list[dict[str, object]] | None) -> dict[str, Any]:
    source = project["sources"][0]
    if source["media_mode"] == "single" and specs is not None:
        # Both roles identify the same stream in the single-file workflow.
        specs = [
            dict(spec, speechSource=source["speech_source"]) if spec.get("mode") == "single" else spec for spec in specs
        ]
    response = inspect_editorial_resume(project, specs)
    view = _view(project)
    durations = source["auto_edit_media"]
    response["project_request"]["sources"][0].update(
        durationSeconds=durations["visual_duration_ms"] / 1000,
        visualDurationSeconds=durations["visual_duration_ms"] / 1000,
        audioDurationSeconds=durations["audio_duration_ms"] / 1000,
        width=source["width"],
        height=source["height"],
        audioWidth=source["audio_width"],
        audioHeight=source["audio_height"],
    )
    if specs is not None:
        bound = (
            len(specs) == 1
            and specs[0].get("visualPath")
            and specs[0].get("audioPath")
            and Path(str(specs[0]["visualPath"])).resolve() == Path(source["visual_path"])
            and Path(str(specs[0]["audioPath"])).resolve() == Path(source["audio_path"])
        )
        if not bound and response["matches_sources"]:
            response.update(
                matches_sources=False,
                match_kind="none",
                matched_source_count=0,
                matched_selected_indices=[],
                source_error="Auto-edit requires the original bound source paths.",
            )
    incomplete = next((name for name, status in view["stages"].items() if status != "complete"), None)
    next_incomplete = None
    if incomplete or view["status"] != "complete":
        next_incomplete = dict(
            source_id=source["source_id"],
            source_name=source["original_name"],
            stage=STAGE_BOUNDARIES[incomplete or "export"],
            status=view["stages"][incomplete] if incomplete else view["status"],
        )
    response.update(
        artifact_status=view["status"],
        next_incomplete=next_incomplete,
        available_restart_from=["compatible"] if view["compatible"] else [],
        recommended_restart_from="compatible",
        required_restart_from=None,
        artifact_versions=_canonical_state(project).get("versions", _stage_versions(source)),
        current_versions=_stage_versions(source),
        auto_edit=view,
    )
    return response


def checkpoint_status(project: dict[str, Any]) -> dict[str, Any]:
    view = _view(project)
    source = project["sources"][0]
    return dict(
        project_id=project["project_id"],
        status=view["status"],
        pipeline_versions=_stage_versions(source),
        sources=[
            dict(
                source_id=source["source_id"],
                order=source["order"],
                name=source["original_name"],
                media_mode=source["media_mode"],
                audio_name=source["audio_original_name"],
                visual_name=source["visual_original_name"],
                status=view["status"],
                stages=view["stages"],
            )
        ],
        unresolved_sources=unresolved_editorial_sources(project),
        auto_edit=view,
    )


def _source_selection(args: argparse.Namespace) -> dict[str, Any] | None:
    if len(args.source) + len(args.source_spec) > 1:
        raise SubtitlerError("Auto-edit accepts one source file or one paired source.")
    if args.source:
        return dict(mode="single", visualPath=args.source[0], audioPath=args.source[0])
    if not args.source_spec:
        return None
    spec = json.loads(args.source_spec[0])
    if not isinstance(spec, dict) or spec.get("mode") not in ("single", "paired"):
        raise SubtitlerError("Auto-edit source specification requires single or paired mode.")
    if not all(isinstance(spec.get(key), str) and spec[key].strip() for key in ("visualPath", "audioPath")):
        raise SubtitlerError("Auto-edit source specification requires visualPath and audioPath.")
    if spec.get("roleConfirmed") is False or spec.get("speechSource", "facecam") not in ("facecam", "gameplay"):
        raise SubtitlerError("Confirm the source roles before starting auto-edit.")
    if spec["mode"] == "paired" and spec.get("speechSource") == "gameplay":
        raise SubtitlerError(
            "Paired auto-edit uses the audioPath recording for speech. Select that role before starting."
        )
    return spec


def launch(args: argparse.Namespace) -> int:
    """Validate provider readiness before spawning the isolated, resumable worker."""
    checkpoint = Path(args.checkpoint).resolve()
    selection = _source_selection(args)
    meta: dict[str, Any] = {}
    if checkpoint.exists():
        project = load_editorial_checkpoint(checkpoint)
        if "auto_edit" not in project:
            raise SubtitlerError("Use a new checkpoint path for auto-edit.")
        meta = _metadata(project)
    elif args.command == "start" or selection is not None:
        if selection is None or not args.title or not args.title.strip() or not args.output:
            raise SubtitlerError("Starting auto-edit requires --source or --source-spec, --title, and --output.")
    else:
        raise SubtitlerError(f"Auto-edit checkpoint not found: {checkpoint}")
    if getattr(args, "restart_from", "compatible") != "compatible" or getattr(args, "extend_project_spec", None):
        raise SubtitlerError("Auto-edit supports compatible resume of one source. Use a fresh workspace to restart.")

    env_file = args.env_file or meta.get("env_file")
    env_path = Path(env_file).resolve() if env_file else project_root() / ".env"
    env = auto_edit_environment(env_path)
    home = args.codex_home or meta.get("codex_home")
    media_tool = args.ffmpeg or meta.get("ffmpeg")
    result = preflight_auto_edit(codex_home=Path(home) if home else None, ffmpeg=media_tool, environment=env)
    if not result["ready"]:
        reasons = [
            f"{item['detail']} {item['remediation']}"
            for item in result["providers"].values()
            if item["status"] != "ready"
        ]
        raise SubtitlerError("Auto-edit preflight failed. " + " ".join(reasons))

    ffmpeg, ffprobe = resolve_media_tools(env, media_tool)
    workspace = Path(
        args.workspace or meta.get("workspace") or checkpoint.with_suffix(".files") / "auto-edit"
    ).resolve()
    output = Path(args.output or meta["output"]).resolve()
    if output.suffix.lower() != ".exo":
        raise SubtitlerError("Choose an .exo output path for auto-edit.")
    if meta and workspace != Path(meta["workspace"]):
        raise SubtitlerError(f"This checkpoint is bound to workspace {meta['workspace']}.")
    env.update(
        CODEX_SUBUTL_HOME=result["codex_home"],
        CODEX_CLI_PATH=str(resolve_codex_cli(env)),
        FFMPEG_PATH=str(ffmpeg),
        FFPROBE_PATH=str(ffprobe),
        PYTHONUTF8="1",
        PATH=os.pathsep.join([str(ffmpeg.parent), str(ffprobe.parent), env.get("PATH", "")]),
    )
    options = dict(
        checkpoint=str(checkpoint),
        workspace=str(workspace),
        source=selection,
        layout=getattr(args, "layout", "auto"),
        title=args.title,
        output=str(output),
        env_file=str(env_path) if env_path else None,
    )
    print(
        "Auto-edit preflight passed. Codex uses ChatGPT login. Qwen audio and Perplexity vocabulary, loading screen and subtitle analysis can incur provider charges.",
        flush=True,
    )
    try:
        result_code = subprocess.run(
            [sys.executable, "-u", "-m", "subtitler.auto_edit.bridge", json.dumps(options, ensure_ascii=True)],
            env=env,
            check=False,
        ).returncode
    except KeyboardInterrupt:
        return 2
    return 2 if result_code in (-2, 0xC000013A) else result_code


def _probe(path: Path) -> dict[str, int]:
    if not path.is_file():
        raise SubtitlerError(f"Recording not found: {path}")
    try:
        result = subprocess.run(
            [os.environ["FFPROBE_PATH"], "-v", "error", "-show_format", "-show_streams", "-of", "json", str(path)],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            check=True,
            timeout=60,
        )
        data = json.loads(result.stdout)
        video = next(stream for stream in data["streams"] if stream["codec_type"] == "video")
        rate = Fraction(video["avg_frame_rate"])
        if abs(rate - 60) > Fraction(1, 1000):
            raise SubtitlerError(f"Auto-edit requires 60 fps video: {path}")
        audio_streams = [stream for stream in data["streams"] if stream["codec_type"] == "audio"]
        if not audio_streams:
            raise SubtitlerError(f"Auto-edit requires an audio track: {path}")
        duration = round(float(data["format"]["duration"]) * 1000)
        return dict(
            duration_ms=duration,
            width=int(video["width"]),
            height=int(video["height"]),
            audio_tracks=len(audio_streams),
        )
    except (KeyError, ValueError, ZeroDivisionError, StopIteration, subprocess.SubprocessError) as exc:
        raise SubtitlerError(f"Could not probe a video and audio stream in {path}.") from exc


@contextmanager
def _lock(path: Path) -> Iterator[None]:
    """Release the interprocess lock even when the worker is terminated by the OS."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a+b") as handle:
        handle.seek(0)
        try:
            if sys.platform == "win32":
                import msvcrt

                msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl

                fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as exc:
            raise SubtitlerError(f"Auto-edit is already running for {path.parent}.") from exc
        yield


def _workspace_active(root: Path) -> bool:
    lock = root / ".auto-edit.lock"
    if not lock.is_file():
        return False
    try:
        with _lock(lock):
            return False
    except SubtitlerError:
        return True


def _check_workspace(root: Path, project: dict[str, Any], *, checkpoint: Path | None = None) -> None:
    binding = root / "auto-edit-binding.json"
    expected = dict(project_id=project["project_id"], source_id=project["sources"][0]["source_id"])
    if binding.exists():
        if _read(binding) != expected:
            raise SubtitlerError(f"Workspace belongs to another auto-edit checkpoint: {root}")
    elif checkpoint is not None:
        _check_empty_workspace(root, checkpoint)
        write_json_artifact(binding, expected)
    else:
        raise SubtitlerError(f"Auto-edit workspace binding is missing: {root}")


def _check_empty_workspace(root: Path, checkpoint: Path) -> None:
    if (root / "auto-edit-binding.json").exists():
        raise SubtitlerError(f"Workspace belongs to another auto-edit checkpoint: {root}")
    allowed = {root / ".auto-edit.lock", checkpoint, checkpoint.with_name(checkpoint.name + ".lock")}
    if any(entry not in allowed for entry in root.iterdir()):
        raise SubtitlerError(f"Choose an empty workspace for a new auto-edit project: {root}")


def _new_project(spec: dict[str, Any], title: str, *, layout: str = "auto") -> dict[str, Any]:
    game, mic = Path(spec["visualPath"]).resolve(), Path(spec["audioPath"]).resolve()
    paired = spec["mode"] == "paired"
    if paired != (game != mic):
        raise SubtitlerError("Select distinct files for paired mode and one file for single mode.")
    gp = _probe(game)
    mp = _probe(mic) if paired else gp
    wide_layout = None
    if not paired and layout != "standard":
        geometry = VideoGeometry(gp["width"], gp["height"], 60, gp["duration_ms"] / 1000)
        wide_layout = analyze_wide_recording(game, geometry)
        gameplay_width = round(geometry.height * GAMEPLAY_ASPECT)
        if wide_layout is None and layout == "wide" and geometry.width > gameplay_width:
            wide_layout = WideRecordingLayout(
                source_width=geometry.width,
                source_height=geometry.height,
                gameplay_width=gameplay_width,
                facecam_left=gameplay_width,
                facecam_bottom=geometry.height // 2,
            )
    duration = min(gp["duration_ms"], mp["duration_ms"])
    if abs(gp["duration_ms"] - mp["duration_ms"]) > 1000:
        raise SubtitlerError("Paired auto-edit recordings differ in duration by more than one second.")
    mode: Literal["single", "paired"] = "paired" if paired else "single"
    # The generic review project enforces a stricter pairing tolerance than the canonical runner.
    # Bind its shared coverage to the shorter file, and keep measured durations for display.
    source = EditorialSourceInput(
        game,
        duration,
        visual_path=game,
        audio_path=mic,
        frame_rate=60,
        width=gp["width"],
        height=gp["height"],
        audio_width=mp["width"],
        audio_height=mp["height"],
        media_mode=mode,
        pairing_basis="manual" if paired else "single",
    )
    project = create_editorial_project(
        [source],
        EditorialProjectOptions(
            title, "Auto-edit", 1000, max(1000, duration), output_locale="ja", processing_locale="ja"
        ),
    )
    single_multitrack = not paired and gp.get("audio_tracks", 1) >= 3
    project["sources"][0]["wide_layout"] = wide_layout.to_dict() if wide_layout is not None else None
    project["sources"][0]["auto_edit_media"] = dict(
        visual_duration_ms=gp["duration_ms"],
        audio_duration_ms=mp["duration_ms"],
        mic_audio_track=1 if single_multitrack else 0,
        game_audio_track=2 if single_multitrack else 0,
    )
    return project


def _prepare(root: Path, source: dict[str, Any], title: str) -> tuple[dict[str, Any], dict[str, Any]]:
    for role in ("visual", "audio"):
        path = Path(source[f"{role}_path"])
        actual = asdict(fingerprint_source(path))
        if actual != source[f"{role}_fingerprint"]:
            raise SubtitlerError(f"Bound {role} recording has changed: {path}")
    model = os.environ.get("SUBUTL_ALIGNMENT_MODEL") or ALIGNMENT_MODEL
    config_path = root / "configuration.json"
    stored = _read(config_path) if config_path.exists() else {}
    alignment = str(Path(model).resolve()) if Path(model).is_dir() else model
    config = dict(
        game=source["visual_path"],
        facecam=source["audio_path"],
        wide_layout=source.get("wide_layout"),
        title=title,
        duration_ms=source["duration_ms"],
        source_id=source["source_id"],
        model_limit=8,
        luna_concurrency=32,
        decider_concurrency=8,
        qwen_concurrency=8,
        visual_evidence_mode="standard",
        gameplay_reference_mode="legacy",
        planner_evidence_handoff="preanalysis",
        planner_object_actions=True,
        planner_speech_links=False,
        editor_fact_verification=False,
        fact_verification_evidence="frames",
        planner_conversation_effort="medium",
        dialogue_relevance_model="gpt-6-luna",
        planner_context=PLANNER_CONTEXT,
        alignment_model=stored.get("alignment_model", alignment),
        alignment_offline=stored.get("alignment_offline", Path(alignment).is_dir()),
    )
    media = source.get("auto_edit_media", {})
    if media.get("mic_audio_track") or media.get("game_audio_track"):
        config["mic_audio_track"] = int(media.get("mic_audio_track", 0))
        config["game_audio_track"] = int(media.get("game_audio_track", 0))
    if stored and {"wide_layout": None, **stored} != config:
        raise SubtitlerError("Workspace configuration differs from this auto-edit checkpoint.")
    if stored != config:
        write_json_artifact(config_path, config)
    state_path = root / "run-state.json"
    state = (
        _read(state_path)
        if state_path.exists()
        else dict(
            status="initialized",
            source_id=source["source_id"],
            duration_ms=source["duration_ms"],
            game_fingerprint=source["visual_fingerprint"],
            mic_fingerprint=source["audio_fingerprint"],
            stages={},
            failures=[],
        )
    )
    write_json_artifact(state_path, state)
    source["stages"]["source_probe"]["output"] = dict(
        duration_ms=config["duration_ms"],
        visual_duration_ms=source["auto_edit_media"]["visual_duration_ms"],
        audio_duration_ms=source["auto_edit_media"]["audio_duration_ms"],
        frame_rate=60,
        media_mode=source["media_mode"],
        visual_path=source["visual_path"],
        audio_path=source["audio_path"],
        visual_width=source["width"],
        visual_height=source["height"],
        audio_width=source["audio_width"],
        audio_height=source["audio_height"],
        wide_layout=config["wide_layout"],
    )
    source["stages"]["source_probe"]["status"] = "complete"
    write_json_artifact(root / "source.json", source)
    return config, state


def _atomic_copy(source: Path, destination: Path) -> None:
    if source.resolve() == destination.resolve():
        return
    destination.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=destination.parent, delete=False) as handle:
        pending = Path(handle.name)
    try:
        shutil.copyfile(source, pending)
        pending.replace(destination)
    finally:
        pending.unlink(missing_ok=True)


def _publish(root: Path, export: dict[str, Any], output: Path, *, paired: bool) -> dict[str, Any]:
    whole = export["whole"]
    if not whole.get("artifact"):
        raise SubtitlerError("Auto-edit retained no video. No EXO was generated.")
    artifacts: list[tuple[Path, Path, dict[str, Any]]] = []
    for entry in [whole, *export["focused"]]:
        source = Path(entry["artifact"]).resolve()
        if not source.is_relative_to((root / "reviews").resolve()):
            raise SubtitlerError("Export receipt points outside its workspace.")
        integrity = verify(source, paired=paired)
        if entry["integrity"]["sha256"] != integrity["sha256"]:
            raise SubtitlerError(f"Export has changed since verification: {source.name}")
        if entry is whole:
            artifacts.append((source, output, integrity))
        elif "narration" in source.stem:
            suffix = source.stem.removeprefix("canonical-")
            artifacts.append((source, output.with_name(f"{output.stem}-{suffix}.exo"), integrity))
    source_exo = artifacts[0][0]
    kup_path = convert_exo_file_to_kup(source_exo, output.with_suffix(".kup"))
    ktm_path = convert_exo_file_to_ktm(source_exo, output.with_suffix(".ktm"))
    # Publish the main EXO after its native exports and the narration handoffs.
    for source, destination, _ in reversed(artifacts):
        _atomic_copy(source, destination)
    return dict(
        exo_path=str(output),
        ktm_path=str(ktm_path),
        kup_path=str(kup_path),
        narration_exo_paths=[str(row[1]) for row in artifacts[1:]],
    )


def _run_pipeline(root: Path, project: dict[str, Any], output: Path) -> dict[str, Any]:
    from subtitler.editorial_workspace import capture, validate
    from . import canonical_stages, iterate, run_full, semantic_handoffs, shared_context_recovery

    source = project["sources"][0]
    versions = _stage_versions(source)
    config, run_state = _prepare(root, source, project["title_or_game"])
    run_full.bind(root, config, run_state)
    canonical_stages.bind(run_full, iterate)
    previous = _canonical_state(project)
    state_path = root / "canonical-state.json"
    if previous:
        if previous["versions"] != versions:
            raise SubtitlerError("Stored auto-edit stage versions changed. Start with a fresh workspace.")
        if (root / "shared-context-recovery/pending.json").exists():
            shared_context_recovery.finish_publication(root)
        validate(root, previous, source["source_id"])
    completed = completed_prefix(previous.get("stages", {}))
    if "semantic_handoffs" in completed and "global_integrity" not in completed:
        if semantic_handoffs.reconcile_fixed_entries(run_full, iterate, completed["semantic_handoffs"]["result"]):
            completed = {name: completed[name] for name in STAGES[: STAGES.index("semantic_handoffs")]}
    has_overlay = source["media_mode"] == "paired" or bool(source.get("wide_layout"))
    if "export" in completed:
        receipt = completed["export"]["result"]
        try:
            for item in [receipt["whole"], *receipt["focused"]]:
                if item.get("artifact"):
                    record = verify(Path(item["artifact"]), paired=has_overlay)
                    if record["sha256"] != item["integrity"]["sha256"]:
                        raise ValueError("Export checksum changed")
        except (OSError, ValueError):
            completed.pop("export")
    state = dict(
        status="running",
        source_id=source["source_id"],
        versions=versions,
        stages=completed.copy(),
        artifact_bindings=previous.get("artifact_bindings", {}),
    )
    starts: dict[str, float] = {}

    def observe(name: str, status: str, result: Any) -> None:
        if status != "reused":
            if status == "running":
                starts[name] = time.monotonic()
            record = dict(status=status, result=result)
            if status == "complete":
                bindings = capture(root, dict(state["stages"], **{name: record}), source["source_id"])
                state["artifact_bindings"] = bindings
            if name in starts and status != "running":
                record["invocation_elapsed_sec"] = time.monotonic() - starts[name]
            state["stages"][name] = record
            write_json_artifact(state_path, state)
        print(json.dumps(dict(stage=name, status=status)), flush=True)

    write_json_artifact(state_path, state)
    try:
        results = execute_stages(
            {name: getattr(canonical_stages, name) for name in STAGES},
            observe,
            {name: record["result"] for name, record in completed.items()},
        )
        outputs = _publish(root, results["export"], output, paired=has_overlay)
    except KeyboardInterrupt:
        state["status"] = "interrupted"
        write_json_artifact(state_path, state)
        raise
    except Exception as error:
        cause: BaseException | None = error
        status = "blocked"
        while cause is not None:
            if str(cause).startswith("PAUSE:") or getattr(cause, "category", None) in {
                "authentication",
                "quota",
                "capacity",
                "transient",
                "timeout",
            }:
                status = "paused_provider"
                break
            cause = cause.__cause__
        state.update(status=status, reason=str(error))
        write_json_artifact(state_path, state)
        raise
    state.update(status="complete", outputs=outputs, budget=run_full.BUDGET.snapshot())
    write_json_artifact(state_path, state)
    return outputs


def _worker(options: dict[str, Any]) -> None:
    # The CLI parent strips billing credentials before launch, including those in the env file.
    for name in set(os.environ) - set(clean_environment(dict(os.environ))):
        os.environ.pop(name)
    checkpoint, root, output = (Path(options[key]) for key in ("checkpoint", "workspace", "output"))
    if checkpoint.is_relative_to(root) and (
        checkpoint.parent != root
        or checkpoint.name.casefold()
        in {
            "auto-edit-binding.json",
            "canonical-state.json",
            "configuration.json",
            "run-state.json",
            "source.json",
            "summary.json",
            "global-integrity.json",
        }
    ):
        raise SubtitlerError("Choose a checkpoint path separate from the workspace's internal artifacts.")
    if output.is_relative_to(root / "reviews"):
        raise SubtitlerError("Choose an output path outside the workspace's internal review directory.")
    selection = options["source"]
    if selection and checkpoint in {Path(selection[key]).resolve() for key in ("visualPath", "audioPath")}:
        raise SubtitlerError("The checkpoint path must differ from the source recordings.")
    with _lock(checkpoint.with_name(checkpoint.name + ".lock")), _lock(root / ".auto-edit.lock"):
        if checkpoint.exists():
            project = load_editorial_checkpoint(checkpoint)
            meta = _metadata(project)
            if Path(meta["workspace"]) != root:
                raise SubtitlerError(f"This checkpoint is bound to workspace {meta['workspace']}.")
            if options["title"] and project["title_or_game"] != options["title"].strip():
                raise SubtitlerError("The game title differs from the managed checkpoint.")
            if selection and not inspect_checkpoint(project, [selection])["matches_sources"]:
                raise SubtitlerError("The selected recording does not match the managed checkpoint.")
        else:
            if not selection or not options["title"]:
                raise SubtitlerError("A new auto-edit checkpoint requires a source and title.")
            project = _new_project(selection, options["title"], layout=options.get("layout", "auto"))
            _check_empty_workspace(root, checkpoint)
        source = project["sources"][0]
        if output in {checkpoint, Path(source["visual_path"]), Path(source["audio_path"])}:
            raise SubtitlerError("The output path must differ from the checkpoint and source recordings.")
        project["auto_edit"] = dict(
            version=FORMAT_VERSION,
            workspace=str(root),
            output=str(output),
            env_file=options["env_file"],
            codex_home=os.environ["CODEX_SUBUTL_HOME"],
            ffmpeg=os.environ["FFMPEG_PATH"],
        )
        write_editorial_checkpoint(checkpoint, project)
        _check_workspace(root, project, checkpoint=checkpoint)
        print(json.dumps(dict(status="running", checkpoint=str(checkpoint), workspace=str(root))), flush=True)
        outputs = _run_pipeline(root, project, output)
        print(json.dumps(dict(status="complete", **outputs), ensure_ascii=True), flush=True)


if __name__ == "__main__":
    try:
        _worker(json.loads(sys.argv[1]))
    except KeyboardInterrupt:
        print("Auto-edit interrupted. Resume with run and the same checkpoint.", file=sys.stderr)
        raise SystemExit(2) from None
    except Exception as error:
        print(f"Auto-edit failed: {error}", file=sys.stderr)
        raise SystemExit(1) from None
