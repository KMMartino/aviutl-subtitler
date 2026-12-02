"""Verify encounter endpoints and retry stages on bounded source screenshots."""
from collections import deque
from concurrent.futures import FIRST_COMPLETED, Future, ThreadPoolExecutor, wait
from functools import partial
import hashlib
import json
from pathlib import Path
import re
import subprocess
import sys
from tempfile import NamedTemporaryFile
from typing import Any

import numpy as np
from PIL import Image, ImageDraw

from .artifact_io import write_json_artifact
from .editorial_context_recovery import request_identity
from .editorial_encounter_ownership import RETRY_KINDS, enum, obj

RESET = re.compile(r"死んだ|やられた|再挑戦|やり直|restart|retry|respawn|死亡|敗北|リトライ|ゲームオーバー|you are dead|game over|died|defeat", re.I)
SPOKEN_RESET = re.compile(r"死んだ|やられた|もう一回|lost again|try again", re.I)
DARK = re.compile(r"暗転|黒[いく]|ほぼ黒|black", re.I)
POLICY = """Verify one previously detected encounter from timestamped source screenshots.
First locate the beginning of the same encounter and the first frame beyond its payoff.
Include its purposeful introduction, immediate result and resolving dialogue. Separate
routine movement after the result. A cutscene can be part of this factual arc. If the
entry or payoff is outside the supplied window, return outside and use the outermost
sample in that window. Do not assume first combat motion is the start of the arc.

Each other sheet is a separate possible death/reset, in source order. For each sheet,
use only its IDs. Confirm player death from a visible defeat display or unambiguous
player death sequence. A dark screen, an NPC falling, or a camera change alone is
insufficient. Leave unrelated sheets unconfirmed. Distinguish death presentation,
loading, and the first gameplay of the same encounter. A menu that follows defeat
may be preparation; only select a loading interval if visibly supported. If actual
restart is outside the sheet, leave it unknown. Give one record per sheet and no
invented items, dialogue or UI inputs. The factual timeline is for editorial context.
IDs are absolute source milliseconds printed above the images."""


SCAN_VERSION = 1
STEP_MS = 250
CHUNK_MS = 60_000


def scan_features(game: Path, start: int, end: int) -> tuple[list[int], np.ndarray]:
    """Decode a bounded arc. Carry fade and cut-pair state across decoder chunks."""
    leads: list[int] = []
    crops = []
    previous = None
    dark_since = None
    last_cut = None
    quiet = 0
    brightness: deque[float] = deque(maxlen=5)
    fade_start = None
    fade_level = 0.
    hardware_surface = sys.platform == "win32"
    for lo in range(start, end, CHUNK_MS):
        duration = min(CHUNK_MS, end-lo)
        # Drop frames on the video device before downloading a full-resolution surface.
        # Fall back to FFmpeg's automatic device/software path for other pixel formats.
        while True:
            device = (["-hwaccel", "d3d11va", "-hwaccel_output_format", "d3d11"]
                      if hardware_surface else ["-hwaccel", "auto"])
            download = "hwdownload,format=nv12," if hardware_surface else ""
            command = [
                "ffmpeg", "-v", "error", "-nostdin", *device, "-ss", str(lo/1000),
                "-t", str(duration/1000), "-i", str(game), "-map", "0:v:0", "-an",
                "-vf", f"fps=4:round=up,{download}scale=256:144:flags=area,format=gray",
                "-threads:v", "1", "-f", "rawvideo", "pipe:1",
            ]
            try:
                raw = subprocess.run(command, capture_output=True, check=True).stdout
                break
            except subprocess.CalledProcessError:
                if not hardware_surface:
                    raise
                hardware_surface = False
        frames = np.frombuffer(raw, np.uint8).reshape(-1, 144, 256)
        expected_lo = max(1, duration // STEP_MS - 1)
        expected_hi = (duration + STEP_MS - 1) // STEP_MS
        if not expected_lo <= len(frames) <= expected_hi + 1:
            raise ValueError(f"Incomplete retry scan at {lo} ms")
        frames = frames[:expected_hi]
        for index, frame in enumerate(frames):
            ms = lo + index*STEP_MS
            center = frame[36:108, 64:192]
            crop = np.asarray(Image.fromarray(center).resize((64, 36), Image.Resampling.BOX))
            crops.append(crop)
            view = frame[18:126:3, 32:224:3].astype(np.int16)
            dark = (view <= 12).mean() >= .93
            if dark and dark_since is None:
                dark_since = ms
            elif not dark and dark_since is not None:
                if ms-dark_since >= 500:
                    leads.append(dark_since)
                dark_since = None
            level = float(view.mean())
            if fade_start is None and len(brightness) == 5:
                baseline = brightness[0]
                if baseline > 25 and level < .4*baseline and brightness[-1] < .65*baseline:
                    fade_start, fade_level = ms-STEP_MS, baseline
            if fade_start is not None:
                if level > .75*fade_level:
                    leads.append(fade_start)
                    fade_start = None
                elif ms-fade_start > 6500:
                    fade_start = None
            brightness.append(level)
            if previous is not None:
                diff = np.abs(view-previous).mean()
                if diff >= 27:
                    if last_cut is not None and 750 <= ms-last_cut <= 6500 and quiet >= 2:
                        leads.append(last_cut)
                    last_cut = ms
                    quiet = 0
                elif diff < 5:
                    quiet += 1
            previous = view
    if dark_since is not None and end-dark_since >= 500:
        leads.append(dark_since)
    return sorted(set(leads)), np.asarray(crops, dtype=np.uint8)


def template_times(crops: np.ndarray, template: np.ndarray, start: int) -> list[int]:
    """Correlate central contrast patterns. Uniform black is never a template."""
    target: np.ndarray = template.astype(np.float32)
    target -= target.mean()
    norm = np.linalg.norm(target)
    if norm < 5 * np.sqrt(target.size):
        return []
    matched = 0
    leads = []
    for offset in range(0, len(crops), 128):
        block: np.ndarray = crops[offset:offset+128].astype(np.float32)
        block -= block.mean(axis=(1, 2), keepdims=True)
        scores = (block*target).sum(axis=(1, 2)) / np.maximum(
            1, norm*np.sqrt((block*block).sum(axis=(1, 2))))
        for index, score in enumerate(scores):
            matched = matched+1 if score >= .80 else 0
            if matched == 3:
                leads.append(start+(offset+index-2)*STEP_MS)
    return leads


def defeat_template(crops: np.ndarray, start: int, records: list[dict[str, Any]],
                    seeds: list[int]) -> np.ndarray | None:
    """Prefer a confirmed banner sample. Avoid learning the first frame of its fade-in."""
    for retry in sorted(records, key=lambda r: r["death_ms"]):
        death = retry["death_ms"]
        stop = retry["death_exit_ms"] or retry["same_encounter_resume_ms"] or death+STEP_MS
        seed = next((ms for ms in sorted(seeds) if death <= ms < stop), death)
        lo = max(0, (max(death, seed-1000)-start+STEP_MS-1)//STEP_MS)
        hi = min(len(crops), (min(stop, seed+1500)-start+STEP_MS-1)//STEP_MS)
        for index in sorted(range(lo, hi), key=lambda i: abs(start+i*STEP_MS-seed)):
            neighbors = crops[max(lo, index-2):min(hi, index+3)]
            if template_times(neighbors, crops[index], 0):
                return crops[index]
    return None


def cluster_times(times: list[int]) -> list[int]:
    """Keep bounded windows even if a chain of signals spans several resets."""
    result: list[int] = []
    for ms in sorted(set(times)):
        if not result or ms-result[-1] > 5000:
            result.append(ms)
    return result


def scan_arc(run: Any, row: dict[str, Any], folder: Path) -> tuple[list[int], np.ndarray, Path]:
    if row["kind"] not in RETRY_KINDS:
        raise ValueError("Dense scanning requires a retry parent")
    a, b = row["start_ms"], row["end_ms"]
    bound = folder/f"scan-v{SCAN_VERSION}-{run.STATE['game_fingerprint']['digest']}-{a}-{b}"
    bound.mkdir(parents=True, exist_ok=True)
    path = bound/"features.npz"
    if path.exists():
        with np.load(path, allow_pickle=False) as data:
            return data["leads"].tolist(), data["crops"], bound
    with run.IO:
        leads, crops = scan_features(run.GAME, a, b)
    with NamedTemporaryFile(dir=bound, suffix=".npz", delete=False) as stream:
        temporary = Path(stream.name)
    try:
        np.savez_compressed(temporary, leads=np.array(leads, dtype=int), crops=crops)
        temporary.replace(path)
    finally:
        temporary.unlink(missing_ok=True)
    return leads, crops, bound


def lead_times(encounter: dict[str, Any], events: list[dict[str, Any]],
               packet: dict[str, Any]) -> list[int]:
    a, b = encounter["start_ms"], encounter["end_ms"]
    cards = [r for r in events if a <= r["start_ms"] < b]
    times = {f["id"]: f["source_ms"] for f in packet["frames"] if f["id"].startswith("game-")}
    leads = []
    for row in cards:
        start = row["start_ms"]
        summary = row["summary_ja"]
        if RESET.search(summary) or DARK.search(summary):
            leads.append(int(start))
    for row in packet["connected_episode_observations"]:
        start = times.get(row["frame_id"])
        if start is None or not a <= start < b:
            continue
        text = " ".join(str(row.get(key) or "") for key in
                        ("ongoing_state_ja", "instant_event_ja", "screen_text_ja"))
        if RESET.search(text):
            leads.append(int(start))
    if encounter.get("kind") == "boss_battle":
        return cluster_times(leads)
    for guard in packet.get("protected_visual_transitions", []):
        if guard["start_ms"] < b and a < guard["end_ms"]:
            leads.append(max(a, int(guard["start_ms"])))
    for speech in packet.get("semantic_speech", []):
        text = str(speech.get("text", ""))
        if a <= speech["start_ms"] < b and (RESET.search(text) or SPOKEN_RESET.search(text)):
            leads.append(int(speech["start_ms"]))
    return cluster_times(leads)


def sheet(run: Any, path: Path, lo: int, hi: int, step: int) -> list[str]:
    # Keep timestamps anchored to the actual seek, including fractional arc edges.
    width, height = 240, 136
    stamps = list(range(lo, hi, step))
    if not stamps:
        raise ValueError("Encounter evidence window is empty")
    if not path.exists():
        path.parent.mkdir(parents=True, exist_ok=True)
        with run.IO:
            raw = subprocess.run(
                ["ffmpeg", "-v", "error", "-nostdin", "-ss", str(lo/1000), "-i", str(run.GAME),
                 "-an", "-vf", f"fps=1000/{step}:round=up,scale={width}:{height}:flags=area,format=rgb24",
                 "-frames:v", str(len(stamps)), "-threads:v", "1", "-f", "rawvideo", "pipe:1"],
                check=True, capture_output=True,
            ).stdout
            if len(raw) != len(stamps)*width*height*3:
                raise ValueError(f"Incomplete encounter image sheet: {lo}..{hi}")
            stride = width*height*3
            image = Image.new("RGB", (width*4, (height+18)*((len(stamps)+3)//4)), "#151515")
            draw = ImageDraw.Draw(image)
            for i, t in enumerate(stamps):
                x, y = (i%4)*width, (i//4)*(height+18)
                draw.text((x+2, y+2), str(t), fill="white")
                image.paste(Image.frombytes("RGB", (width,height), raw[i*stride:(i+1)*stride]), (x,y+18))
            with NamedTemporaryFile(dir=path.parent, suffix=".jpg", delete=False) as stream:
                temporary = Path(stream.name)
            try:
                image.save(temporary, quality=91)
                temporary.replace(path)
            finally:
                temporary.unlink(missing_ok=True)
    return list(map(str, stamps))


def resolve_reset(row: dict[str, Any], options: list[str] | tuple[str, ...], start: int, end: int) -> dict[str, Any] | None:
    if not row["confirmed"]:
        return None
    supplied = set(options) | {"unknown"}
    fields = [row[k] for k in ("death", "death_exit", "loading", "resume")]
    if not set(fields) <= supplied or fields[0]=="unknown":
        raise ValueError("Confirmed death needs a source screenshot")
    times = [int(x) for x in fields if x != "unknown"]
    if times != sorted(times):
        raise ValueError("Retry stages must be chronological")
    death, death_exit, loading, resume = [int(x) if x != "unknown" else None for x in fields]
    if death is None or not start <= death < end:
        raise ValueError("Retry outside the encounter")
    return dict(death_ms=death, death_exit_ms=death_exit,
                loading_start_ms=loading, same_encounter_resume_ms=resume)


def resolve_timeline(value: dict[str, Any], encounter: dict[str, Any],
                     samples: dict[str, list[str]]) -> dict[str, Any]:
    start, end = [int(value[k]["id"]) for k in ("start", "end")]
    if (value["start"]["id"] not in samples["start"] or value["end"]["id"] not in samples["end"] or start >= end):
        raise ValueError("Encounter timing needs local evidence")
    retries: list[dict[str, Any]] = []
    for name, options in samples.items():
        if not name.startswith("reset_"):
            continue
        retry = resolve_reset(value[name], options, start, end)
        if retry is not None:
            retries.append(retry)
    retries.sort(key=lambda row: row["death_ms"])
    unique: list[dict[str, Any]] = []
    for row in retries:
        if not unique or row["death_ms"]-unique[-1]["death_ms"] > 9000:
            unique.append(row)
    # The local scan can omit detections outside its screenshot window. Keep the
    # factual encounter class and expose which boundaries need broader evidence.
    extras = {}
    opening = value.get("gameplay_start", "unknown")
    if opening != "unknown" and opening in samples["start"] and start <= int(opening) < end:
        extras["gameplay_start_ms"] = int(opening)
    return dict(encounter, **extras, start_ms=start, end_ms=end, retry_timeline=unique,
                boundary_status={k: value[k]["status"] for k in ("start", "end")})


PAYOFF_POLICY = """Find the first visible sample after the immediate payoff of this encounter.
Keep the last combat action, death animation, reward reception, or reaction that actually
resolves the encounter. A new interaction, investigation, moving away, additional game
explanation, absorbing a separate object or opening a new route can be the next activity.
If a new objective appears after the fight, do not extend to its completion merely because
it is in the same room. A later fade, loading screen, or fully resumed walking is too late
when the shot already shows that the next activity has started. Use the ordered screenshots
and factual activity summaries. They can disagree. Do not infer drops or menu selections
from an effect alone. When the sample showing the end is outside the images, say outside.
Choose one timestamp printed on the sheet, in absolute source milliseconds."""


def refine_payoff(run: Any, target: Path, row: dict[str, Any], encounter: dict[str, Any],
                  events: list[dict[str, Any]], options: list[str], end_image: Path) -> dict[str, Any]:
    a, b = int(options[0]), int(options[-1])
    context = [dict(start_ms=e["start_ms"], end_ms=e["end_ms"], summary_ja=e["summary_ja"])
               for e in events if e["start_ms"] <= b and e["end_ms"] > a]
    job = dict(operation="encounter-payoff-"+row["id"], model="gpt-6-luna", reasoning_effort="high",
               images=[str(end_image)], schema=obj(id=enum(options), status=enum(("observed", "outside")), victory=enum([*options, "unknown"])),
               prompt=PAYOFF_POLICY+" For victory, select the first sample visibly establishing the player has won, or unknown.\n"+json.dumps(dict(kind=row["kind"], cards=context),
                                                        ensure_ascii=False))
    result = run.inspect(job, target/request_identity(job))
    end = int(result["id"])
    if result["victory"] != "unknown" and row["start_ms"] < int(result["victory"]) <= end:
        row["victory_ms"] = int(result["victory"])
    latest_death = max((r["death_ms"] for r in row["retry_timeline"]), default=row["start_ms"])
    if result["status"] == "observed" and end > latest_death:
        return dict(row, end_ms=end, boundary_status=dict(row["boundary_status"], end="observed"))
    return dict(row, end_ms=encounter["end_ms"], boundary_status=dict(row["boundary_status"], end="uncertain"))


PREPARATION = re.compile(r"強化|装備|準備|メニュー|upgrade|level up|equipment|loadout|preparation|menu", re.I)


def follow_preparation(run: Any, target: Path, row: dict[str, Any],
                       events: list[dict[str, Any]]) -> None:
    """Look past an evidenced post-death upgrade when the local retry window ends."""
    for retry in row["retry_timeline"]:
        if retry["same_encounter_resume_ms"] is not None:
            continue
        death = retry["death_ms"]
        leads = [e for e in events if death < e["end_ms"] and e["start_ms"] <= death+15000
                 and PREPARATION.search(e["summary_ja"])]
        if not leads:
            continue
        lead = leads[0]
        a = max(death, int(lead["start_ms"]))
        b = int(min(lead["end_ms"], row["end_ms"], death+180000))
        if b-a < 10000 or b+1000 >= row["end_ms"]:
            continue
        options, images = {}, []
        for key, ms in (("preparation", a), ("resume", b)):
            path = target/f"{death}-{key}-{ms}.jpg"
            options[key] = sheet(run, path, max(death, ms-3000), min(row["end_ms"],ms+13000), 1000)
            images.append(str(path))
        job = dict(operation=f"encounter-preparation-{row['id']}-{death}", model="gpt-6-luna",
                   reasoning_effort="high", images=images,
                   schema=obj(preparation=enum([*options["preparation"], "unknown"]),
                              resume=enum([*options["resume"], "unknown"])),
                   prompt=("The two sheets show a post-death recovery around an upgrade menu. "
                           "On the first, identify when the player begins looking at upgrade options. "
                           "On the second, identify the earliest frame of visibly resumed gameplay of the same encounter. "
                           "Confirm using the subsequent frames. Exclude loading, menus and cinematics. Use printed source milliseconds or unknown. "
                           "Do not infer any purchase or selected upgrade."))
        result = run.inspect(job, target/request_identity(job))
        if result["preparation"] != "unknown" and int(result["preparation"]) >= death:
            retry["preparation_start_ms"] = int(result["preparation"])
        if result["resume"] != "unknown":
            resume = int(result["resume"])
            if resume >= retry.get("preparation_start_ms", death) and resume < row["end_ms"]:
                retry["same_encounter_resume_ms"] = resume
                if int(options["resume"][0]) > int(options["preparation"][-1]):
                    retry["resume_basis"] = "already_playing_by_this_sample"


def refine_loading(run: Any, row: dict[str, Any], rate: int) -> None:
    from .editorial_scene_edges import measured_cues

    for retry in row["retry_timeline"]:
        load = retry["loading_start_ms"]
        resume = retry["same_encounter_resume_ms"]
        if load is not None:
            first = max(retry["death_ms"], load-3000, (retry["death_exit_ms"] or load)-1500)
            last = min(run.DURATION, load+1500)
            if last > first:
                with run.IO:
                    cues = measured_cues(run.GAME, first, last, rate, "load")
                possible = [c["start_ms"] for c in cues if c["kind"] == "black_interval"
                            and first <= c["start_ms"] <= load <= c["end_ms"]+500]
                if len(possible) == 1:
                    retry["loading_start_ms"] = possible[0]
                    retry["death_exit_ms"] = min(retry["death_exit_ms"] or possible[0], possible[0])
        if resume is not None:
            end = min(run.DURATION, row["end_ms"], resume+4500)
            retry["same_encounter_resume_ms"] = visible_resume(run, resume, end, rate)


def visible_resume(run: Any, resume: int, end: int, rate: int) -> int | None:
    """Refine a visually identified restart, ignoring transient loading glyphs."""
    if resume >= end:
        return None
    with run.IO:
        raw = subprocess.run([
            "ffmpeg", "-v", "error", "-nostdin", "-ss", str(resume/1000), "-i", str(run.GAME),
            "-an", "-vf", "scale=256:144:flags=area,format=gray", "-frames:v",
            str(max(1, (end-resume)*rate//1000)), "-threads:v", "1", "-f", "rawvideo", "pipe:1",
        ], capture_output=True, check=True).stdout
    frames = np.frombuffer(raw, np.uint8).reshape(-1, 144, 256)
    center = frames[:, 22:122:2, 38:218:2]
    if len(center) and (center[0] > 12).mean() >= .05:
        return resume
    # Require a sustained return of scene content across the central image.
    streak = 0
    hold = max(1, round(rate*.25))
    for i, fraction in enumerate((center > 16).mean(axis=(1, 2))):
        streak = streak+1 if fraction >= .50 else 0
        if streak == hold:
            return resume + round((i-hold+1)*1000/rate)
    return None


def distinct_retries(retries: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """A repeated defeat presentation cannot close another attempt until gameplay resumes."""
    result: list[dict[str, Any]] = []
    for row in sorted(retries, key=lambda r: r["death_ms"]):
        if result:
            prior = result[-1]
            resume = prior["same_encounter_resume_ms"]
            before = row.get("active_before_ms")
            if resume is None and before is not None and before > max(
                    prior["death_ms"], prior.get("death_exit_ms") or 0,
                    prior.get("preparation_start_ms") or 0, prior.get("loading_start_ms") or 0):
                prior["same_encounter_resume_ms"] = before
                prior["resume_basis"] = "already_playing_by_this_sample"
                resume = before
            if resume is None or row["death_ms"] <= resume or (before is not None and before < resume):
                # Another view of the same reset may finally show the arena return.
                if resume is None and row["same_encounter_resume_ms"] is not None and row["death_ms"]-prior["death_ms"] <= 8000:
                    prior["same_encounter_resume_ms"] = row["same_encounter_resume_ms"]
                continue
        result.append(row.copy())
    return result


def constituent_runs(row: dict[str, Any]) -> None:
    a, b = row["start_ms"], row["end_ms"]
    intervals: list[dict[str, Any]] = []
    attempts: list[dict[str, Any]] = []
    cursor = a

    def emit(kind: str, end: int, **fields: Any) -> None:
        nonlocal cursor
        end = min(b, end)
        if end > cursor:
            intervals.append(dict(kind=kind, start_ms=cursor, end_ms=end, **fields))
            cursor = end

    def attempt(end: int, won: bool = False) -> None:
        if end <= cursor:
            return
        label = "winning_attempt" if won else f"attempt_{len(attempts)+1}"
        identity = row["id"]+":"+label
        attempts.append(dict(id=identity, label=label, start_ms=cursor, end_ms=end))
        emit("attempt", end, attempt_id=identity)

    opening = next((s["end_ms"] for s in row["confirmed_cutscenes"] if s["start_ms"] == a), a)
    opening = max(opening, row.get("gameplay_start_ms", a))
    retries = row["retry_timeline"]
    if not retries or opening <= retries[0]["death_ms"]:
        emit("intro", opening)
    for retry in retries:
        death = retry["death_ms"]
        attempt(death)
        resume = retry["same_encounter_resume_ms"]
        exit_ms = retry.get("death_exit_ms") or retry.get("loading_start_ms") or death
        prep = retry.get("preparation_start_ms")
        emit("recovery", min(prep, exit_ms) if prep is not None else exit_ms, phase="defeat")
        if retry.get("resume_basis") == "already_playing_by_this_sample" and resume is not None:
            emit("unresolved", resume)
            continue
        if prep is not None:
            emit("recovery", prep, phase="reset")
        if resume is None:
            emit("unresolved", b)
            break
        emit("recovery", resume, phase="preparation" if prep is not None else "reset")
    payoff = row.get("victory_ms")
    if not retries:
        emit("unresolved", payoff if payoff is not None and cursor < payoff < b else b)
        emit("payoff", b)
    elif payoff is not None and cursor < payoff <= b:
        attempt(payoff, won=True)
        emit("payoff", b)
    else:
        attempt(b)
    row.update(attempts=attempts, intervals=intervals)


def attach_scenes(rows: list[dict[str, Any]], scenes: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Keep the same encounter identity across protected cinematics."""
    result = []
    for row in rows:
        a, b = row["start_ms"], row["end_ms"]
        coarse_start = row.get("initial_span_ms", [a, b])[0]
        openings = [s for s in scenes if s["start_ms"] <= coarse_start < s["end_ms"]
                    and s["end_ms"] < b and coarse_start - s["start_ms"] <= 90000]
        if openings:
            opening = max(openings, key=lambda s: s["start_ms"])
            a = opening["start_ms"]
        coarse_end = row.get("initial_span_ms", [a, b])[1]
        closing = next((s for s in scenes if s["start_ms"] <= coarse_end < s["end_ms"] <= b
                        and b-s["end_ms"] <= 6000), None)
        if closing:
            b = closing["end_ms"]
        inner = [dict(id=s["id"], start_ms=s["start_ms"], end_ms=s["end_ms"])
                 for s in scenes if a <= s["start_ms"] and s["end_ms"] <= b]
        inner.sort(key=lambda s: s["start_ms"])
        result.append(dict(row, start_ms=a, end_ms=b, confirmed_cutscenes=inner))
    return result


RESET_POLICY = """Each attachment is a before/during/after window around one possible reset.
Report the defeat nearest the printed lead only if a player defeat or unambiguous gameplay
reset is visible. Reject combat flashes, enemy deaths, scene changes, menus without defeat,
and isolated black frames. death is the earliest sampled defeat; template is a clear stable
defeat display (unknown if none). death_exit is the first frame after defeat presentation,
loading the first visible load, preparation the first post-defeat loadout/upgrade/setup menu,
resume the first frame of actual same-encounter gameplay. active_before is a visibly playable
sample of this same attempt strictly before defeat; leave it unknown for menu/banner reappearances.
Verify resumed gameplay from the subsequent frames. A retry menu, repeated defeat overlay,
black screen, preparation or upgrade screen is never a resume. Give unknown for unseen edges.
All timestamps must come from that attachment. A text or transition lead is not confirmation."""


def validate_retry_batch(value: dict[str, Any], samples: tuple[tuple[str, tuple[str, ...]], ...],
                         a: int, b: int) -> dict[str, Any]:
    records = []
    seeds = []
    for name, options in samples:
        claim = value[name]
        retry = resolve_reset(claim, options, a, b)
        if retry is None:
            continue
        if retry["same_encounter_resume_ms"] == retry["death_ms"]:
            raise ValueError("Resume requires subsequent gameplay")
        before = claim["active_before"]
        if before != "unknown":
            if int(before) >= retry["death_ms"]:
                raise ValueError("Active gameplay must precede defeat")
            retry["active_before_ms"] = int(before)
        preparation = claim["preparation"]
        if preparation != "unknown":
            stop = retry["same_encounter_resume_ms"] or b
            if not retry["death_ms"] <= int(preparation) < stop:
                raise ValueError("Preparation must be between defeat and gameplay return")
            retry["preparation_start_ms"] = int(preparation)
        records.append(retry)
        if claim["template"] != "unknown":
            stamp = int(claim["template"])
            stop = retry["death_exit_ms"] or retry["same_encounter_resume_ms"] or b
            if not retry["death_ms"] <= stamp <= stop:
                raise ValueError("Template must show the confirmed defeat")
            seeds.append(stamp)
    return dict(records=records, seeds=seeds)


def verify_candidates(run: Any, row: dict[str, Any], target: Path, leads: list[int]
                      ) -> tuple[list[dict[str, Any]], list[int]]:
    from .editorial_split_structure import checked

    if not leads:
        return [], []
    batch_size = 4
    workers = max(1, min(run.BUDGET.luna_limit, (len(leads)+batch_size-1)//batch_size))
    a, b = row["start_ms"], row["end_ms"]
    pending: dict[Future[dict[str, Any]], int] = {}
    completed: dict[int, dict[str, Any]] = {}

    def collect(*, block: bool = False) -> None:
        done = (wait(pending, return_when=FIRST_COMPLETED).done if block else
                {future for future in pending if future.done()})
        for future in done:
            completed[pending.pop(future)] = future.result()

    pool = ThreadPoolExecutor(max_workers=workers)
    try:
        for index, offset in enumerate(range(0, len(leads), batch_size)):
            samples = []
            fields = {}
            images = []
            for t in leads[offset:offset+batch_size]:
                collect()
                name = f"reset_{t}"
                path = target/f"{name}.jpg"
                options = tuple(sheet(run, path, max(a, t-6500), min(b, t+12000), 500))
                images.append(str(path))
                samples.append((name, options))
                ref = enum([*options, "unknown"])
                fields[name] = obj(confirmed=dict(type="boolean"), death=ref, death_exit=ref,
                                   loading=ref, resume=ref, template=ref, preparation=ref, active_before=ref)
            # This job owns its schema, ordered paths and validator inputs. The producer
            # can prepare one more batch while all request slots are occupied.
            frozen_samples = tuple(samples)
            job = dict(operation="verify-retry-"+row["id"], model="gpt-6-luna", reasoning_effort="high",
                       images=images, schema=obj(**fields),
                       prompt=RESET_POLICY+"\n"+json.dumps([name for name, _ in frozen_samples]))
            folder = target/request_identity(job)
            collect(block=len(pending) >= workers)
            future = pool.submit(checked, run, job, folder,
                                 partial(validate_retry_batch, samples=frozen_samples, a=a, b=b))
            pending[future] = index
        while pending:
            collect(block=True)
    finally:
        pool.shutdown(wait=True, cancel_futures=True)

    found: list[dict[str, Any]] = []
    templates: list[int] = []
    for index in range(len(completed)):
        found.extend(completed[index]["records"])
        templates.extend(completed[index]["seeds"])
    return found, templates


def dense_retries(run: Any, row: dict[str, Any], events: list[dict[str, Any]],
                 packet: dict[str, Any], folder: Path) -> None:
    leads, crops, target = scan_arc(run, row, folder)
    a, b = row["start_ms"], row["end_ms"]
    candidates = cluster_times(leads + lead_times(row, events, packet))
    records, seeds = verify_candidates(run, row, target, candidates)
    template = defeat_template(crops, a, records, seeds)
    if template is not None:
        digest = hashlib.sha256(template.tobytes()).hexdigest()
        path = target/f"template-{digest}.json"
        if path.exists():
            matches = json.loads(path.read_text(encoding="utf-8"))["matches"]
        else:
            matches = template_times(crops, template, a)
            write_json_artifact(path, dict(matches=matches))
        # Search again even inside a previously rejected candidate's sheet. A closer
        # anchor can reveal a short defeat behind a different transition.
        extra = [t for t in cluster_times(matches) if all(abs(t-s) > 500 for s in candidates)]
        more, _ = verify_candidates(run, row, target, extra)
        records.extend(more)
        candidates.extend(extra)
    cursor = a
    gaps = []
    for t in sorted(candidates):
        left, right = max(a, t-6500), min(b, t+12000)
        if left-cursor >= 30000:
            gaps.append(dict(start_ms=cursor, end_ms=left, reason="no_candidate_sheet"))
        cursor = max(cursor, right)
    if b-cursor >= 30000:
        gaps.append(dict(start_ms=cursor, end_ms=b, reason="no_candidate_sheet"))
    row["unresolved_coverage"] = gaps
    row["retry_timeline"] = records
    follow_preparation(run, target/"recovery", row, events)
    old_resumes = [r["same_encounter_resume_ms"] for r in records]
    refine_loading(run, row, packet.get("export_rate", 60))
    for retry, old in zip(records, old_resumes):
        resume = retry["same_encounter_resume_ms"]
        if resume is None or resume == old:
            continue
        # The original vision choice landed on black. Check what emerged before
        # granting attempt identity; the next visible screen could still be a menu.
        path = target/f"resume-{resume}.jpg"
        if len(sheet(run, path, resume, min(b, resume+3000), 500)) < 2:
            retry["same_encounter_resume_ms"] = None
            continue
        job = dict(operation="verify-gameplay-return", model="gpt-6-luna", reasoning_effort="high",
                   images=[str(path)], schema=obj(gameplay=dict(type="boolean")),
                   prompt="Does this sequence start with a sustained return to playable gameplay of the "
                          "same encounter? Reject loading graphics, menus, defeat overlays and cinematics.")
        if not run.inspect(job, target/f"resume-{resume}")["gameplay"]:
            retry["same_encounter_resume_ms"] = None
    row["retry_timeline"] = distinct_retries(records)
    constituent_runs(row)


def refine_encounters(run: Any, encounters: list[dict[str, Any]], events: list[dict[str, Any]],
                      packet: dict[str, Any], folder: Path, *, scenes: list[dict[str, Any]] | None = None) -> list[dict[str, Any]]:
    from .editorial_split_structure import checked

    def refine(row: dict[str, Any]) -> dict[str, Any]:
        target = folder/row["id"]/f"edges-v{SCAN_VERSION}-{run.STATE['game_fingerprint']['digest']}-{row['start_ms']}-{row['end_ms']}"
        a, b = row["start_ms"], row["end_ms"]
        windows = {"start": (a-32000, a+8000, 2000), "end": (b-18000, b+6000, 1500)}
        for i, t in enumerate([] if row["kind"] in RETRY_KINDS else lead_times(row, events, packet)):
            windows[f"reset_{i:02}"] = (t-5000, t+10500, 1000)
        fields = {}
        images = []
        samples = {}
        for name, (lo, hi, step) in windows.items():
            path = target/f"{name}.jpg"
            options = sheet(run, path, max(0, int(lo)), min(run.DURATION-1, int(hi)), step)
            images.append(str(path))
            samples[name] = options
            if name in ("start", "end"):
                fields[name] = obj(id=enum(options),status=enum(("observed", "outside")))
            else:
                ref = enum([*options, "unknown"])
                fields[name] = obj(confirmed=dict(type="boolean"), death=ref,
                                   death_exit=ref, loading=ref, resume=ref)
        if row["kind"] in RETRY_KINDS:
            fields["gameplay_start"] = enum([*samples["start"], "unknown"])
        job = dict(operation="encounter-timeline-"+row["id"], model="gpt-6-luna", reasoning_effort="high",
                   images=images, schema=obj(**fields), prompt=POLICY+
                   " If requested, gameplay_start marks a visible transition from introduction to playable "
                   "encounter on the start sheet. Use unknown if the transition is not shown.\n"+json.dumps(
                       dict(kind=row["kind"], approximate_span_ms=[a,b],
                            attachment_order=list(windows)), ensure_ascii=False))
        refined = checked(run, job, target/"verification", lambda v: resolve_timeline(v, row, samples))
        refined["initial_span_ms"] = [a, b]
        refined = refine_payoff(run, target/"payoff", refined, row, events, samples["end"], target/"end.jpg")
        if row["kind"] in RETRY_KINDS:
            return refined
        follow_preparation(run, target/"recovery", refined, events)
        refine_loading(run, refined, packet.get("export_rate", 60))
        return refined

    with ThreadPoolExecutor(max_workers=4) as pool:
        result = list(pool.map(refine, encounters))
    result = attach_scenes(result, scenes or [])
    for a, b in zip(result, result[1:]):
        if a["end_ms"] > b["start_ms"] and b["end_ms"] > a["end_ms"]:
            b["start_ms"] = a["end_ms"]
            if isinstance(b.get("gameplay_start_ms"), (int, float)) and b["gameplay_start_ms"] < b["start_ms"]:
                b["gameplay_start_ms"] = b["start_ms"]
    if any(a["end_ms"] > b["start_ms"] for a, b in zip(result, result[1:])):
        raise ValueError("Refined encounters overlap")
    for row in result:
        if row["kind"] in RETRY_KINDS:
            dense_retries(run, row, events, packet, folder/row["id"])
    run.save(folder/"validated.json", dict(source_id=run.SID, interval_version=2, spans=result))
    return result
