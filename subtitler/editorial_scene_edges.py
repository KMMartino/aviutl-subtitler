"""Confirm candidate cutscenes on localized source screenshots."""
from concurrent.futures import ThreadPoolExecutor
from itertools import groupby
import json
import re
import subprocess
from pathlib import Path
from typing import Any

import numpy as np

from .artifact_io import write_json_artifact
from .editorial_context_recovery import request_identity
from .editorial_encounter_ownership import enum, is_cinematic_confirmation, obj
from .exo import time_to_frame
from .frame_cache import FrameCacheLocks

CUE_ALGORITHM_VERSION = 2
_CUE_CACHE_LOCKS = FrameCacheLocks()
SCENE_CATEGORIES = ("cinematic", "combat_flourish", "modal_ui_pickup", "transport", "npc_dialogue", "gameplay")
EDGE_LOOKBACK_MS = 4500
EDGE_LOOKAHEAD_MS = 5000
_MODAL_OR_LOADING = re.compile(
    r"\b(?:modal|(?:equipment|item pickup) tutorial|loading screen)\b"
    r"|モーダル|ロード画面|ローディング画面|装備(?:品)?(?:の)?チュートリアル",
    re.IGNORECASE,
)

EDGE_POLICY = """Classify the proposed passage by its primary activity.
The first group of ordered images shows the proposed entrance, the second the proposed exit.
Use cinematic for a distinct authored sequence that suspends normal control and takes over
the presentation. Require affirmative evidence such as a separately directed shot, staged
interaction with changed framing, or an unmistakable camera handoff. Incidental HUD can
remain visible. Use combat_flourish for a brief attack, spawn, or boss-phase flash or camera
effect within combat; modal_ui_pickup for a pickup, equipment tutorial, or menu interruption;
transport for routine elevator rides, movement transitions, or loading; npc_dialogue for
routine NPC exchanges in gameplay framing; and gameplay for ordinary play or unclear evidence.
Suspended control, briefly hidden HUD, or a changed camera alone can occur in these other
categories. A short scene can qualify if the ordered evidence establishes a distinct cinematic.

Find the earliest frame of the continuous directed passage, even if its first shot resembles
the preceding gameplay. Inspect measured cues as well as half-second samples. Select an
entrance black-interval ID when ordered images show the directed scene emerging from that
hold. A measured first_lit_ms marks where the visible scene can begin; a hold with no such
witness gives approximate timing only. Prefer a supported sample when the hold's end is unclear.
Use a sharp-change cue when the ordered evidence identifies it as the entrance.
Internal cuts, normal pans and brief attack motion are insufficient boundary evidence.
For the exit, locate the return to gameplay or handoff to loading using the visible evidence.
A gradual exit can use a sampled edge when the camera settles back into playable framing.
Dialogue choices within the directed presentation do not establish a return to gameplay.
If the entrance is visible and the final evidence still shows the cinematic, classify
it as cinematic, keep the verified entrance ID and use unverified for the exit.
If the window begins inside the cinematic, use unverified for the entrance as well.
Set is_cutscene true only for a cinematic with both edges verified. Use unverified for any
edge without support. Explain the category and edge evidence briefly in Japanese. Cite only
the supplied sample or measured cue IDs in edges."""

SCAN_POLICY = """Classify distinct game-directed cutscenes in this ordered gameplay evidence.
A cutscene suspends ordinary control. Separate cinematics from dialogue during movement,
routine boss animation, loading, menus and camera flourishes. The activity label is a noisy
clue. Include short directed scenes and keep credible ambiguous cases for image confirmation.
Use the first and last sample IDs showing the scene. Some adjacent samples are read-only
context; clip a continuing scene to the owned IDs. Do not include two scenes separated by loading
or gameplay in one interval. A game may use subtle, continuous camera handoffs."""


def _scripted_fallback_sample(row: dict[str, Any]) -> bool:
    if row.get("activity") != "scripted_sequence" or row.get("transition_state") == "loading":
        return False
    # The UI label also covers incidental HUD. Split only on explicit modal or loading evidence.
    return not any(_MODAL_OR_LOADING.search(row.get(key) or "")
                   for key in ("ongoing_state_ja", "instant_event_ja", "screen_text_ja"))


def scene_candidates(run: Any, packet: dict[str, Any], folder: Path) -> list[dict[str, Any]]:
    from .editorial_split_structure import checked

    observations = {r["frame_id"]: r for r in packet["connected_episode_observations"]
                    if r["frame_id"].startswith("game-")}
    rows = [dict(observations[f["id"]], source_ms=f["source_ms"])
            for f in sorted(packet["frames"], key=lambda row: row["source_ms"]) if f["id"] in observations]
    positions = {r["frame_id"]: i for i, r in enumerate(rows)}
    window_ms = 360000
    starts = list(range(0, run.DURATION, window_ms))

    def scan(index: int, start: int) -> list[dict[str, Any]]:
        end = start + window_ms
        options = [r["frame_id"] for r in rows if start <= r["source_ms"] < end]
        if not options:
            return []
        choices = enum(options)
        available = set(options)
        schema = obj(scenes=dict(type="array", items=obj(first_id=choices, last_id=choices,
            confidence=enum(("likely", "uncertain")), summary_ja=dict(type="string", minLength=1))))
        nearby = [r for r in rows if start-20000 <= r["source_ms"] < end+20000]
        payload = dict(scope_ms=[start, end], observations=nearby)
        job = dict(operation=f"scene-scan-{index:02}", model="gpt-6-luna", reasoning_effort="low",
                   images=[], schema=schema, prompt=SCAN_POLICY+"\n"
                   +json.dumps(run.planner_payload(payload), ensure_ascii=False, separators=(",", ":")))
        def validate(value: dict[str, Any]) -> dict[str, Any]:
            raw_scenes = value["scenes"]
            for scene in raw_scenes:
                a, b = scene["first_id"], scene["last_id"]
                if not {a, b} <= available or positions[a] > positions[b]:
                    raise ValueError("Cutscene candidates must use ordered, non-overlapping owned samples")
            ordered = sorted(raw_scenes, key=lambda r: (positions[r["first_id"]], -positions[r["last_id"]]))
            merged_window: list[dict[str, Any]] = []
            for scene in ordered:
                if merged_window and positions[scene["first_id"]] <= positions[merged_window[-1]["last_id"]]:
                    prev = dict(merged_window[-1])
                    if positions[scene["last_id"]] > positions[prev["last_id"]]:
                        prev["last_id"] = scene["last_id"]
                    if scene.get("confidence") == "likely":
                        prev["confidence"] = "likely"
                    merged_window[-1] = prev
                else:
                    merged_window.append(scene)
            return dict(scenes=merged_window)
        return [dict(s, window=index) for s in checked(run, job, folder/f"{index:02}", validate)["scenes"]]

    with ThreadPoolExecutor(max_workers=8) as pool:
        jobs = [pool.submit(scan, i, start) for i, start in enumerate(starts)]
        merged: list[dict[str, Any]] = []
        for scene in (row for job in jobs for row in job.result()):
            previous = merged[-1] if merged else None
            if previous and scene["window"] == previous["window"]+1:
                prev_pos, next_pos = positions[previous["last_id"]], positions[scene["first_id"]]
                gap_rows = rows[prev_pos + 1:next_pos]
                continuous_scripted = (
                    prev_pos + 1 == next_pos
                    or (
                        bool(gap_rows)
                        and rows[next_pos]["source_ms"] - rows[prev_pos]["source_ms"] <= 10000
                        and all(
                            r.get("activity") == "scripted_sequence"
                            and r.get("transition_state") != "loading"
                            for r in gap_rows
                        )
                    )
                )
            else:
                continuous_scripted = False
            if continuous_scripted and previous is not None:
                previous["last_id"] = scene["last_id"]
                previous["window"] = scene["window"]
                previous["summary_ja"] += " / " + scene["summary_ja"]
            else:
                merged.append(scene)
    # Short blackouts can fall between saved frames. Keep sustained scripted runs
    # as candidates if the broad scan skipped them, then require the same visual check.
    for scripted, group in groupby(rows, key=_scripted_fallback_sample):
        if not scripted:
            continue
        run_rows = list(group)
        first, last = run_rows[0], run_rows[-1]
        if last["source_ms"] - first["source_ms"] < 7000:
            continue
        a, b = positions[first["frame_id"]], positions[last["frame_id"]]
        if not any(positions[r["first_id"]] <= b and positions[r["last_id"]] >= a for r in merged):
            merged.append(dict(first_id=first["frame_id"], last_id=last["frame_id"],
                               summary_ja=first["ongoing_state_ja"], confidence="uncertain"))
    merged.sort(key=lambda row: positions[row["first_id"]])
    candidates = []
    for index, row in enumerate(merged, 1):
        a, b = positions[row["first_id"]], positions[row["last_id"]]+1
        candidates.append(dict(row, id=f"scene-{index:02}", kind="cutscene", start_ms=rows[a]["source_ms"],
                               end_ms=rows[b]["source_ms"] if b < len(rows) else run.DURATION,
                               purpose_ja=row["summary_ja"]))
    run.save(folder/"combined.json", dict(source_id=run.SID, spans=candidates))
    return candidates


def measured_cues(game: Path, lo: int, hi: int, rate: int, prefix: str) -> list[dict[str, Any]]:
    """Inspect the frame sequence between thumbnails without counting persistent HUD."""
    first = lo // 1000 * rate
    count = (hi*rate+999)//1000 - first
    output = subprocess.run(
        ["ffmpeg", "-v", "error", "-nostdin", "-ss", str(first//rate), "-i", str(game),
         "-map", "0:v:0", "-an", "-vf", "scale=256:144:flags=area,format=gray",
         "-frames:v", str(count), "-threads:v", "1", "-f", "rawvideo", "pipe:1"],
        check=True, capture_output=True,
    ).stdout
    frames = np.frombuffer(output, np.uint8).reshape(-1, 144, 256)[:, 22:122, 38:218]
    darkness = np.quantile(frames, .99, axis=(1, 2)) <= 5
    cues: list[dict[str, Any]] = []
    for black, group in groupby(enumerate(darkness, first), key=lambda item: item[1]):
        indices = [i for i, _ in group]
        if black and len(indices) >= 3:
            a, b = indices[0], indices[-1]
            cue = dict(kind="black_interval", start_ms=round(a*1000/rate),
                       end_ms=round(b*1000/rate), ms=round((a+b)*500/rate))
            lit_frame = b + 1
            if lit_frame < first + len(frames):
                # Serialize on the lit side of the frame boundary, including float roundoff in EXO.
                lit_ms = (lit_frame*1000 + rate-1)//rate
                while time_to_frame(lit_ms / 1000, rate) - 1 < lit_frame:
                    lit_ms += 1
                cue.update(first_lit_frame=lit_frame, first_lit_ms=lit_ms)
            cues.append(cue)
    if len(frames) > 1:
        changes = np.abs(frames[1:].astype(np.int16) - frames[:-1]).mean(axis=(1, 2))
        strongest: list[int] = []
        for index in np.argsort(-changes):
            frame = int(index)+first+1
            if changes[index] < 25 or len(strongest) == 4:
                break
            if all(abs(frame-prior)*1000/rate >= 200 for prior in strongest):
                strongest.append(frame)
                cues.append(dict(kind="sharp_image_change", ms=round(frame*1000/rate)))
    return [dict(cue, id=f"{prefix}-cue-{i:02}") for i, cue in enumerate(cues) if lo <= cue["ms"] < hi]


def _valid_cached_black_interval(cue: dict[str, Any], hi: int, rate: int) -> bool:
    if type(cue.get("start_ms")) is not int or type(cue.get("end_ms")) is not int:
        return False
    if "first_lit_frame" not in cue and "first_lit_ms" not in cue:
        return True
    frame, ms = cue.get("first_lit_frame"), cue.get("first_lit_ms")
    return (type(frame) is int and type(ms) is int
            and 0 < frame*1000 < hi*rate and cue["end_ms"] < ms
            and round((frame-1)*1000/rate) == cue["end_ms"]
            and time_to_frame(ms / 1000, rate) - 1 == frame)


def cached_measured_cues(run: Any, lo: int, hi: int, rate: int, prefix: str) -> list[dict[str, Any]]:
    binding = dict(digest=run.STATE["game_fingerprint"]["digest"], lo=lo, hi=hi,
                   rate=rate, prefix=prefix, version=CUE_ALGORITHM_VERSION)
    path = run.ROOT/"native-scene-cue-cache"/f"{request_identity(binding)}.json"
    with _CUE_CACHE_LOCKS.writing(path):
        try:
            saved = json.loads(path.read_text(encoding="utf-8"))
        except (FileNotFoundError, UnicodeDecodeError, json.JSONDecodeError):
            saved = None
        if isinstance(saved, dict) and saved.get("binding") == binding:
            cues = saved.get("cues")
            if isinstance(cues, list) and all(
                isinstance(c, dict) and isinstance(c.get("id"), str)
                and c["id"].startswith(f"{prefix}-cue-")
                and type(c.get("ms")) is int and lo <= c["ms"] < hi
                and (c.get("kind") == "sharp_image_change" or (
                    c.get("kind") == "black_interval" and _valid_cached_black_interval(c, hi, rate)
                )) for c in cues
            ):
                return cues
        with run.IO:
            measured = measured_cues(run.GAME, lo, hi, rate, prefix)
        write_json_artifact(path, dict(binding=binding, cues=measured))
        return measured


def confirm_cutscenes(run: Any, packet: dict[str, Any], proposals: list[dict[str, Any]],
                      folder: Path) -> list[dict[str, Any]]:
    proposed = sorted((r for r in proposals if r["kind"] == "cutscene"),
                      key=lambda r: (r["start_ms"], r["end_ms"]))
    times = {f["id"]: f["source_ms"] for f in packet.get("frames", []) if f["id"].startswith("game-")}
    observations = [r for r in packet.get("connected_episode_observations", []) if r["frame_id"] in times]
    loading = sorted(times[r["frame_id"]] for r in observations
                     if r.get("loading_state") == "loading" or r.get("transition_state") == "loading")
    interruptions = sorted([*loading, *(times[r["frame_id"]] for r in observations
                                       if r.get("activity") in ("gameplay", "combat", "traversal"))])

    def inspect(row: dict[str, Any]) -> dict[str, Any]:
        groups = {}
        cues = {}
        for name, ms in (("entrance", row["start_ms"]), ("exit", row["end_ms"])):
            lo = max(0, int(ms)//500*500 - EDGE_LOOKBACK_MS)
            hi = min(run.DURATION, int(ms)//500*500 + EDGE_LOOKAHEAD_MS + 1)
            groups[name] = [run.frame(t, prefix="scene-owner-edges") for t in range(lo, hi, 500)]
            cues[name] = cached_measured_cues(run, lo, hi, packet.get("export_rate", 60), name)
        frames = [f for group in groups.values() for f in group]
        candidates = {key: {**{f["id"]: f["source_ms"] for f in group},
                             **{c["id"]: c.get("first_lit_ms", c["ms"])
                                if key == "entrance" and c["kind"] == "black_interval" else c["ms"]
                                for c in cues[key]}}
                      for key, group in groups.items()}
        schema = obj(category=enum(SCENE_CATEGORIES), is_cutscene=dict(type="boolean"),
                     edges=obj(entrance_id=enum([*candidates["entrance"], "unverified"]),
                               exit_id=enum([*candidates["exit"], "unverified"])),
                     reason_ja=dict(type="string", minLength=1))
        evidence = dict(proposal=row, cues=cues,
                        frames={key: [dict(id=f["id"], ms=f["source_ms"]) for f in group]
                                for key, group in groups.items()})
        policy = EDGE_POLICY
        if "fragment_ids" in row:
            policy += ("\nThe proposal joins consecutive cinematic fragments. Judge the outer entrance and "
                       "return to gameplay or loading. The interior shot changes are not outer boundaries.")
        job = dict(operation="confirm-scene-"+row["id"], model="gpt-6-luna",
                   reasoning_effort="high", schema=schema, images=[f["path"] for f in frames],
                   prompt=policy+"\n"+json.dumps(evidence, ensure_ascii=False))
        value = run.inspect(job, folder/row["id"])
        selected = {name: candidates[name].get(value["edges"][f"{name}_id"]) for name in groups}
        # Cue IDs are local to a window. Compare source timestamps, including the
        # measured center of a black interval even when its entrance uses first-lit timing.
        cue_times = {name: next((cue["ms"] for cue in cues[name]
                                if cue["id"] == value["edges"][f"{name}_id"]), selected[name])
                     for name in groups}
        return dict(proposal=row, visual_confirmation=value, selected=selected, cue_times=cue_times,
                    inspected_through_ms=groups["exit"][-1]["source_ms"])

    def cinematic(decision: dict[str, Any]) -> bool:
        return decision["visual_confirmation"]["category"] == "cinematic"

    def continuous(left: dict[str, Any], right: dict[str, Any]) -> bool:
        if not (cinematic(left) and cinematic(right)):
            return False
        end, start = left["proposal"]["end_ms"], right["proposal"]["start_ms"]
        if any(end <= ms < start for ms in loading):
            return False
        exit_cue, entrance_cue = left["cue_times"]["exit"], right["cue_times"]["entrance"]
        if exit_cue is not None and exit_cue == entrance_cue:
            return exit_cue not in loading
        return (left["visual_confirmation"]["edges"]["exit_id"] == "unverified"
                and start <= left["inspected_through_ms"]
                and not any(end <= ms < start for ms in interruptions))

    def protected_span(decision: dict[str, Any]) -> dict[str, Any] | None:
        value = decision["visual_confirmation"]
        a, b = (decision["selected"][name] for name in ("entrance", "exit"))
        if not cinematic(decision) or a is None:
            return None
        provisional = value["edges"]["exit_id"] == "unverified"
        if provisional:
            b = decision["inspected_through_ms"]
            b = next((ms for ms in interruptions if decision["proposal"]["end_ms"] <= ms < b), b)
        elif not is_cinematic_confirmation(value):
            return None
        if b is None or not 0 <= a < b <= run.DURATION:
            return None
        # Fixed ownership uses this boolean as a protection gate. Keep the model's
        # both-edges classification in diagnostics and leave the exit ID unverified.
        return dict(decision["proposal"], start_ms=a, end_ms=b,
                    visual_confirmation=dict(value, is_cutscene=True,
                                             exit_status="provisional" if provisional else "verified"))

    with ThreadPoolExecutor(max_workers=min(4, max(1, len(proposed)))) as pool:
        decisions = list(pool.map(inspect, proposed))
        groups: list[list[dict[str, Any]]] = []
        for decision in decisions:
            if groups and continuous(groups[-1][-1], decision):
                groups[-1].append(decision)
            else:
                groups.append([decision])

        def inspect_outer(group: list[dict[str, Any]]) -> dict[str, Any]:
            fragments = [decision["proposal"] for decision in group]
            first, last = fragments[0], fragments[-1]
            ids = [r["id"] for r in fragments]
            return inspect(dict(first, id=f"{ids[0]}-through-{ids[-1]}", last_id=last.get("last_id"),
                                end_ms=last["end_ms"], fragment_ids=ids,
                                purpose_ja=" / ".join(r["purpose_ja"] for r in fragments)))

        chains = [group for group in groups if len(group) > 1]
        outer = list(pool.map(inspect_outer, chains))

    selected = []
    reviews = iter(outer)
    for group in groups:
        merged = protected_span(next(reviews)) if len(group) > 1 else None
        if merged is not None:
            selected.append(merged)
        else:
            selected.extend(span for decision in group if (span := protected_span(decision)) is not None)
    # A pair of candidates with overlapping confirmed endpoints is still ambiguous.
    verified = [s for s in selected if s["visual_confirmation"]["exit_status"] == "verified"]
    ambiguous = {a["id"] for a in verified if any(
        a is not b and a["start_ms"] < b["end_ms"] and b["start_ms"] < a["end_ms"] for b in verified)}
    # Overlapping provisional protection remains locked and is co-owned by
    # prepare_fixed_spans, just like cutscenes sharing a protected voice envelope.
    result = sorted([*(r for r in selected if r["id"] not in ambiguous),
                     *(r for r in proposals if r["kind"] != "cutscene")],
                    key=lambda r: (r["start_ms"], r["end_ms"]))
    run.save(folder/"validated.json", dict(source_id=run.SID, spans=result,
                                          classifications=[*decisions, *outer]))
    return result



