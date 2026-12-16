"""Collect bounded feature evidence; never copy reviewer words or event timestamps."""

import base64
from dataclasses import asdict
from concurrent.futures import ThreadPoolExecutor
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
from .preflight import ffmpeg_binary, native_audio_endpoint
import time
import threading
from urllib.request import Request, build_opener, HTTPRedirectHandler
from urllib.error import HTTPError

import numpy as np
import soundfile as sf

from . import run_full as run
from subtitler.source_term_collection import confirmed_source_terms
from subtitler.editorial_feature_handoff import prepass_record
from subtitler.vocal_observation import VocalAudio, project_vocal_observations
from subtitler.transition_evidence import transition_guards
from subtitler.black_transition import black_handoffs, protect_fade_sides
from subtitler.dialogue_observation_refinement import refine_dialogue_observations
from subtitler.dialogue_scan_windows import dialogue_scan_windows
from subtitler.dialogue_relevance_batches import combine_relevance
from subtitler.game_dialogue_evidence import sampled_dialogue_guards, editorial_dialogue_guards
from subtitler.vocal_classification_response import classification, validated_response, response_cost
from subtitler.editorial_concurrency import QWEN_WORKERS
from subtitler.ordered_collection import ordered_collection
from subtitler.analysis_decisions import (
    accepted_answers,
    subtitle_questions,
    relevance_questions,
    relevance_rows,
    subtitle_edge_checks,
    subtitle_review_inputs,
    classify as classify_decider,
)
from subtitler.perplexity_decisions import MAX_IMAGES as SUBTITLE_GROUP_SIZE
from .run_full import DECISION_MODEL, classify
from .black_boundary_refinement import measure_retry
from . import loading_screens
from subtitler.editorial_canonical_profile import DECISION_WORKERS, DIALOGUE_SCAN_VERSION, DIALOGUE_RELEVANCE_VERSION

PRESENCE_MODEL = "pplx-decider-v1.3"


def obj(properties):
    return dict(type="object", properties=properties, required=list(properties), additionalProperties=False)


def _is_gameplay_frame(frame):
    return frame.get("track", "game") != "facecam" and not str(frame.get("id", "")).startswith("facecam")


def query(name, schema, prompt, frames):
    folder = run.ROOT / "features" / name
    return run.inspect(
        dict(
            operation="integration-" + name,
            model="gpt-6-luna",
            reasoning_effort="high",
            schema=schema,
            images=[f["path"] for f in frames],
            prompt=prompt + "\n" + json.dumps([dict(id=f["id"], source_ms=f["source_ms"]) for f in frames]),
        ),
        folder,
    )


def terms(combined, region=None):
    # Representative UI pre-pass at a time rate. This is not a replacement for dense visual evidence.
    fm = {f["id"]: f for f in combined["frames"]}
    frames = []
    previous = -30000
    for o in combined["observations"]:
        f = fm[o["frame_id"]]
        if o["dialogue_role"] == "ui" and f["source_ms"] >= previous + 30000:
            frames.append(f)
            previous = f["source_ms"]

    def inspect_batch(i):
        batch = frames[i : i + 40]
        ids = [f["id"] for f in batch]
        schema = obj(
            dict(
                candidates=dict(
                    type="array",
                    items=obj(
                        dict(
                            surface=dict(type="string"),
                            clarity=dict(type="string", enum=["clear", "uncertain"]),
                            evidence_frame_ids=dict(type="array", minItems=1, items=dict(type="string", enum=ids)),
                        )
                    ),
                )
            )
        )
        prefix = "" if region is None else f"term-regions/{region:03}/"

        def candidates():
            return query(
                f"{prefix}prepass-terms-{i}",
                schema,
                "Collect clearly visible game-specific names, abilities, equipment and unique terminology. "
                "Copy literal Japanese spelling, exclude common menu commands. Do not infer readings or unseen terms.",
                batch,
            )

        def literal():
            return query(
                f"{prefix}prepass-literal-{i}",
                obj(
                    dict(
                        frames=dict(
                            type="array",
                            minItems=len(batch),
                            maxItems=len(batch),
                            items=obj(dict(frame_id=dict(type="string", enum=ids), legible_text=dict(type="string"))),
                        )
                    )
                ),
                "Independently transcribe all clearly legible screen text in each attached image in order. "
                "Do not guess illegible text or infer from game knowledge.",
                batch,
            )

        with ThreadPoolExecutor(max_workers=2) as pool:
            candidate_job = pool.submit(candidates)
            literal_job = pool.submit(literal)
            return confirmed_source_terms(
                candidate_job.result()["candidates"], literal_job.result()["frames"], batch, source_id=run.SID
            )

    with ThreadPoolExecutor(max_workers=run.BUDGET.luna_limit) as pool:
        entries = [entry for batch in pool.map(inspect_batch, range(0, len(frames), 40)) for entry in batch]
    out = prepass_record(run.SID, run.STATE["game_fingerprint"]["digest"], entries)
    out["components"]["terminology"]["sample_interval_ms"] = 30000
    run.save(
        run.ROOT / ("features/prepass.json" if region is None else f"features/term-regions/{region:03}/prepass.json"),
        out,
    )
    return out


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        raise RuntimeError("Credential redirect rejected")


def vocal_budget_cap(duration_ms: int) -> float:
    return max(2.0, duration_ms / 1_800_000 * 2.0)


def vocals(speech, probe_scope=None, *, legacy_probe_alias=True):
    key = os.environ["DASHSCOPE_API_KEY"]
    base = native_audio_endpoint()
    sr = sf.info((run.ROOT / "audio/native.wav")).samplerate
    clips = []
    for v in speech["protected_audio"]:
        texts = [
            s["text"] for s in speech["semantic_speech"] if s["start_ms"] < v["end_ms"] and s["end_ms"] > v["start_ms"]
        ]
        if len("".join(texts)) <= 12:
            clips.append((max(0, int(v["start_ms"]) - 500), min(run.DURATION, int(v["end_ms"]) + 500)))
    # Textless AND short transcribed expressions are eligible; ASR text does not rule out screaming.
    old_clips = sorted(set(clips))
    # Selected-boundary neighborhoods also catch reactions missed by speech VAD.
    for plan_path in (run.ROOT / "baseline/local").glob("*/validated.json"):
        plan = run.load(plan_path)
        retained = [row for row in plan["sections"] if row["treatment"] != "remove"]
        for left, right in zip(retained, retained[1:]):
            if left["end_ms"] != right["start_ms"]:
                for t in [left["end_ms"], right["start_ms"]]:
                    clips.append((max(0, int(t) - 5000), min(run.DURATION, int(t) + 5000)))
        for row in plan["sections"]:
            if row["treatment"] == "narrate":
                for t in [row["start_ms"], row["end_ms"]]:
                    clips.append((max(0, int(t) - 5000), min(run.DURATION, int(t) + 5000)))
    clips = sorted(set(clips))
    if probe_scope is not None:
        clips = [probe_scope]
    schema = obj(
        dict(
            nonword_events=dict(
                type="array",
                uniqueItems=True,
                items=dict(
                    type="string", enum=["scream", "laugh", "throat_clear", "cough", "sniff", "breath", "other"]
                ),
            ),
            delivery=dict(type="string", enum=["ordinary", "screamed", "uncertain"]),
            salience=dict(type="string", enum=["obvious", "subtle", "none"]),
        )
    )
    rows = []
    unknown = []
    prior_costs = {
        scope: response_cost(run.ROOT / "features/vocal-audio" / f"{scope[0]:09}-{scope[1]:09}") for scope in clips
    }
    total = sum(prior_costs.values())
    reserved = 0.0
    cost_lock = threading.Lock()

    def inspect_clip(scope):
        nonlocal total, reserved
        a, b = scope
        folder = run.ROOT / "features/vocal-audio" / f"{a:09}-{b:09}"
        folder.mkdir(parents=True, exist_ok=True)
        path = folder / "mic.wav"
        if not path.exists():
            with sf.SoundFile((run.ROOT / "audio/native.wav")) as native:
                first, last = round(a * sr / 1000), round(b * sr / 1000)
                native.seek(first)
                clip = native.read(last - first, dtype="float32")
            sf.write(path, clip, sr, subtype="PCM_16")
        digest = hashlib.sha256(path.read_bytes()).hexdigest()
        binding = dict(
            source_id=run.SID,
            source_digest=run.STATE["mic_fingerprint"]["digest"],
            scope_ms=[a, b],
            audio_sha256=digest,
        )
        if (folder / "binding.json").exists() and run.load(folder / "binding.json") != binding:
            raise ValueError("Vocal cache source binding changed")
        run.save(folder / "binding.json", binding)
        if (a, b) in old_clips and not (folder / "classification.json").exists():
            legacy = run.ROOT / "features/vocals" / f"{old_clips.index((a, b)):03}"
            if (legacy / "classification.json").exists() and hashlib.sha256(
                (legacy / "mic.wav").read_bytes()
            ).hexdigest() == digest:
                run.save(folder / "classification.json", run.load(legacy / "classification.json"))
                run.save(folder / "response.json", run.load(legacy / "response.json"))
        if not (folder / "classification.json").exists():
            payload = dict(
                model="qwen3.8-omni-flash",
                modalities=["text"],
                enable_thinking=True,
                reasoning_effort="medium",
                max_tokens=2048,
                messages=[
                    dict(
                        role="user",
                        content=[
                            dict(
                                type="text",
                                text="Classify only audible microphone vocal sounds, including delivery of "
                                "transcribed words. Do not infer comedy or game events. Distinguish silence, ordinary speech, "
                                "screamed speech, throat clearing, coughing, laughter, sniffs and breaths. Report obvious versus subtle presence.",
                            ),
                            dict(
                                type="input_audio",
                                input_audio=dict(
                                    format="wav",
                                    data="data:audio/wav;base64," + base64.b64encode(path.read_bytes()).decode(),
                                ),
                            ),
                        ],
                    )
                ],
                tools=[
                    dict(
                        type="function",
                        function=dict(
                            name="classify_vocals",
                            description="Audio class presence only",
                            parameters=schema,
                            strict=True,
                        ),
                    )
                ],
                tool_choice=dict(type="function", function=dict(name="classify_vocals")),
            )
            from subtitler.perplexity_decisions import retry_provider

            def submit():
                with run.BUDGET.slot("native_vocal_classification"):
                    req = Request(
                        base.rstrip("/") + "/chat/completions",
                        data=json.dumps(payload).encode(),
                        headers={"Authorization": "Bearer " + key, "Content-Type": "application/json"},
                    )
                    try:
                        with build_opener(NoRedirect()).open(req, timeout=120) as response:
                            return json.loads(response.read())
                    except HTTPError as error:
                        detail = error.read(8000).decode("utf-8", errors="replace").replace(key, "[redacted]")
                        run.save(
                            folder / "transport-error.json",
                            dict(http_status=error.code, detail=detail, binding=binding),
                        )
                        raise

            with cost_lock:
                if total + reserved + 0.06 > vocal_budget_cap(run.DURATION):
                    raise RuntimeError("PAUSE: native audio experimental budget reached")
                reserved += 0.06
            try:
                body = validated_response(folder, schema, lambda: retry_provider(submit, "Native vocal classification"))
                run.save(folder / "classification.json", classification(body, schema))
            finally:
                with cost_lock:
                    reserved -= 0.06
                    total += response_cost(folder) - prior_costs[scope]
        else:
            # Legacy source-bound responses may have been copied above after
            # the initial cost scan. Count that reuse without another request.
            with cost_lock:
                total += response_cost(folder) - prior_costs[scope]
        audio = VocalAudio(run.SID, run.STATE["mic_fingerprint"]["digest"], digest, a, b)
        record = dict(
            source_id=run.SID,
            source_digest=run.STATE["mic_fingerprint"]["digest"],
            audio_sha256=digest,
            audio_role="mic",
            source_interval_ms=[a, b],
            classification=run.load(folder / "classification.json"),
        )
        return project_vocal_observations(audio, path, record)

    with ThreadPoolExecutor(max_workers=QWEN_WORKERS) as pool:
        for i, observations in enumerate(pool.map(inspect_clip, clips)):
            rows.extend(observations)
            if i % 10 == 0:
                print(
                    json.dumps(dict(stage="vocals", done=i + 1, total=len(clips), observations=len(rows))), flush=True
                )
    run.save(
        run.ROOT
        / (
            f"features/vocal-probes/{probe_scope[0]:09}-{probe_scope[1]:09}.json"
            if probe_scope is not None
            else "features/vocal-observations.json"
        ),
        dict(
            observations=rows,
            unknown=unknown,
            inspected_clips=len(clips),
            conservative_rate_estimate_usd=total,
            billing_verified=False,
            limitation="Bounded short/textless and selected-boundary neighborhoods, not exhaustive delivery classification",
        ),
    )
    if probe_scope is not None and legacy_probe_alias:
        run.save(
            run.ROOT / "features/failure-probe.json",
            run.load(run.ROOT / f"features/vocal-probes/{probe_scope[0]:09}-{probe_scope[1]:09}.json"),
        )
    return rows


_RETRY_DISPLAY = re.compile(
    r"\byou (?:are dead|died)\b|\bgame over\b|\b(?:death|retry) (?:screen|menu)\b"
    r"|死亡(?:画面|表示|メニュー)|リトライ(?:画面|メニュー)|前回の続きからゲームを再開",
    re.IGNORECASE,
)
_RETRY_RESET = re.compile(r"\bretry reset\b|\brestart(?:ed|ing)? from (?:the )?(?:last )?checkpoint\b|チェックポイントから(?:再開|やり直)", re.IGNORECASE)
_RETRY_LOADING = re.compile(r"\bload(?:ing)?\b|\bblack\b|ロード|読み込み|暗転", re.IGNORECASE)


def _retry_windows(observations, frames):
    samples = sorted(
        (frames[o["frame_id"]]["source_ms"], o["frame_id"], o)
        for o in observations if o["frame_id"] in frames
    )
    previous = None
    saw_loading = False
    for stamp, frame_id, observation in samples:
        text = " ".join(observation.get(key, "") for key in ("screen_text_ja", "ongoing_state_ja", "instant_event_ja"))
        if _RETRY_DISPLAY.search(text):
            previous = stamp, frame_id
            saw_loading = False
        elif previous is not None and stamp > previous[0]:
            span = stamp - previous[0]
            if span > 12000:
                previous = None
                saw_loading = False
            elif _RETRY_LOADING.search(text) or observation.get("transition_state") != "stable":
                saw_loading = True
            else:
                if span <= 5000 or saw_loading:
                    yield previous, stamp
                previous = None
                saw_loading = False
        elif previous is None and _RETRY_RESET.search(text):
            previous = stamp, frame_id
            saw_loading = False


def _retry_loading(window, frames):
    (start, death_id), stop = window
    owner = dict(source_id=run.SID, source_digest=run.STATE["game_fingerprint"]["digest"])
    for onset, black_end in measure_retry(run, start, stop, run.RAW_FRAME_RATE):
        stamps = sorted({min(stop, round(black_end)), stop, *range(round(black_end) + 125, stop, 125)})
        samples = [frames[death_id], *(run.frame(t, prefix="integration-transition-frames") for t in stamps)]
        by_id = {f["id"]: f["source_ms"] for f in samples[1:]}
        choice = dict(type="string", enum=["", *by_id])
        result = query(
            f"retry-loading-{start}-{stop}-{round(onset)}",
            obj(dict(loading_frame_id=choice, resumed_frame_id=choice)),
            "The first image is the coarse retry/death observation before a measured native black plateau. "
            "From the subsequent images, identify the first explicit retry/loading screen immediately after black "
            "and the first frame of resumed gameplay. Certify only a contiguous, removable loading passage "
            "with no meaningful action before resumed play. Use empty IDs if either state or the retry link is uncertain.",
            samples,
        )
        loading = by_id.get(result["loading_frame_id"])
        resumed = by_id.get(result["resumed_frame_id"])
        if loading is None or resumed is None or not round(black_end) <= loading <= black_end + 125 or resumed <= loading:
            continue
        guard = dict(
            owner, start_ms=start, end_ms=onset, open_start=False, open_end=False,
            evidence_frame_ids=[death_id, result["loading_frame_id"], result["resumed_frame_id"]],
            timing_basis="retry_departure_to_native_black", exact_event_timing_verified=False,
            loading_start_ms=black_end, resumed_ms=resumed,
        )
        departure = dict(
            owner, start_ms=onset, end_ms=black_end, candidate_ms=onset, normal_ms=resumed,
            native_frames=round((black_end - onset) * run.RAW_FRAME_RATE / 1000),
            timing_basis="native_black_plateau_in_confirmed_fade",
            removable_loading_ms=[black_end, resumed],
        )
        return guard, departure
    return None


def transitions(combined):
    fm = {f["id"]: f for f in combined["frames"] if _is_gameplay_frame(f)}
    windows = []
    for o in combined["observations"]:
        if o["transition_state"] == "stable" or o["frame_id"] not in fm:
            continue
        t = fm[o["frame_id"]]["source_ms"]
        a, b = max(0, t - 5000), min(run.DURATION, t + 5000)
        if windows and a <= windows[-1][1]:
            windows[-1] = (windows[-1][0], max(b, windows[-1][1]))
        else:
            windows.append((a, b))

    def inspect_window(item):
        i, (a, b) = item
        black_choices = []
        stamps = list(range(a, b, 250))
        with ThreadPoolExecutor(max_workers=2) as pool:
            frames = list(pool.map(lambda t: run.frame(t, prefix="integration-transition-frames"), stamps))
        ids = [f["id"] for f in frames]
        schema = obj(
            dict(
                event_kind=dict(
                    type="string", enum=["interaction", "scripted_transition", "player_action", "uncertain"]
                ),
                confirmed_fade=dict(type="boolean"),
                normal_frame_id=dict(type="string", enum=["", *ids]),
                observations=dict(
                    type="array",
                    minItems=len(ids),
                    maxItems=len(ids),
                    items=obj(
                        dict(
                            frame_id=dict(type="string", enum=ids),
                            phase=dict(type="string", enum=["active", "settled", "uncertain"]),
                        )
                    ),
                ),
            )
        )
        result = query(
            f"transitions-{i}",
            schema,
            "Inspect this candidate transition. A scripted interaction/fade is different from normal movement or "
            "a static menu. For each image identify active transition versus settled scene versus uncertain. "
            "Confirm fade only when image darkens to black then returns; normal_frame_id is a settled visible "
            "frame after fade-back, or empty. Do not call every scene change a fade.",
            frames,
        )
        if [r["frame_id"] for r in result["observations"]] != ids:
            raise ValueError("Transition observation order mismatch")
        obs = [dict(r, source_ms=f["source_ms"]) for r, f in zip(result["observations"], frames)]
        owned = transition_guards(
            obs,
            source_id=run.SID,
            source_digest=run.STATE["game_fingerprint"]["digest"],
            event_kind=result["event_kind"],
            max_sample_gap_ms=250,
        )
        if result["confirmed_fade"] and result["normal_frame_id"] and owned:
            # Native frames, not sparse thumbnails, establish the black plateau.
            with run.IO:
                raw = subprocess.run(
                    [
                        ffmpeg_binary(),
                        "-v",
                        "error",
                        "-nostdin",
                        "-ss",
                        str(a / 1000),
                        "-i",
                        str(run.GAME),
                        "-t",
                        str((b - a) / 1000),
                        "-vf",
                        ",".join(filter(None, (run.game_crop_filter(), "scale=160:90,format=gray"))),
                        "-f",
                        "rawvideo",
                        "-",
                    ],
                    capture_output=True,
                    check=True,
                ).stdout
            images = np.frombuffer(raw, dtype=np.uint8).reshape(-1, 90, 160)
            metrics = [
                dict(source_ms=a + j * 1000 / 60, mean=float(im.mean()), p99=float(np.percentile(im, 99)))
                for j, im in enumerate(images)
            ]
            normal = next(f["source_ms"] for f in frames if f["id"] == result["normal_frame_id"])
            handoffs = black_handoffs(
                metrics,
                confirmed_fade=True,
                source_id=run.SID,
                source_digest=run.STATE["game_fingerprint"]["digest"],
                fps=60,
                normal_ms=normal,
            )
            handoffs = [h for h in handoffs if sum(g["start_ms"] < h["start_ms"] < g["end_ms"] for g in owned) == 1]
            owned = protect_fade_sides(owned, handoffs)
            black_choices.extend(handoffs)
            run.save(run.ROOT / f"features/transitions-{i}/black-handoffs.json", handoffs)
        return owned, black_choices

    with ThreadPoolExecutor(max_workers=run.BUDGET.luna_limit) as pool:
        results = list(pool.map(inspect_window, enumerate(windows)))
        retries = list(pool.map(lambda window: _retry_loading(window, fm), _retry_windows(combined["observations"], fm)))
    guards = [guard for owned, _ in results for guard in owned]
    black_choices = [choice for _, choices in results for choice in choices]
    for guard, departure in filter(None, retries):
        onset, resumed = guard["end_ms"], guard["resumed_ms"]
        # Keep independently observed transitions that continue beyond the confirmed reset.
        if any(g["start_ms"] < resumed < g["end_ms"] or
               (g["open_end"] and g["start_ms"] < resumed <= g["end_ms"]) for g in guards):
            continue
        guards = [
            g if g["end_ms"] <= onset or g["start_ms"] >= resumed
            else dict(g, end_ms=onset, open_end=False)
            for g in guards if g["start_ms"] < onset or g["start_ms"] >= resumed
        ]
        guards.append(guard)
        black_choices = [c for c in black_choices if not onset <= c["candidate_ms"] < resumed]
        black_choices.append(departure)
    guards.sort(key=lambda g: g["start_ms"])
    black_choices.sort(key=lambda c: c["candidate_ms"])
    run.save(run.ROOT / "features/transition-guards.json", guards)
    return dict(guards=guards, black_choices=black_choices)


def dialogue(combined):
    guards, frames = dialogue_evidence(combined)
    return relevance(guards, frames, combined)


def dialogue_windows(combined, duration):
    """Plan from the supplied observations, before or after loading corrections."""
    candidates = {
        o["frame_id"] for o in combined["observations"] if o["dialogue_role"] == "character_subtitle"
    }
    return dialogue_scan_windows(
        (f["source_ms"] for f in combined["frames"] if f["id"] in candidates and _is_gameplay_frame(f)),
        duration,
    )


def dialogue_evidence(combined):
    cache = run.ROOT / "features/dialogue-evidence.json"
    if cache.exists():
        value = run.load(cache)
        if value["source_id"] != run.SID or value["source_digest"] != run.STATE["game_fingerprint"]["digest"]:
            raise ValueError("Dialogue acquisition source mismatch")
        if value.get("scan_version") == DIALOGUE_SCAN_VERSION and value.get("decision_model") == PRESENCE_MODEL:
            return value["guards"], {f["id"]: f for f in value["frames"]}
    fm = {f["id"]: f for f in combined["frames"] if _is_gameplay_frame(f)}
    roles = {"character_subtitle": "character_dialogue", "ui": "other_ui", "none": "none", "uncertain": "uncertain"}
    coarse = [
        dict(frame_id=o["frame_id"], source_ms=fm[o["frame_id"]]["source_ms"], text_role=roles[o["dialogue_role"]])
        for o in combined["observations"]
        if o["frame_id"] in fm
    ]
    positive = [r for r in coarse if r["text_role"] == "character_dialogue"]
    windows = dialogue_windows(combined, run.DURATION)
    run.save(
        run.ROOT / "features/dialogue-scan-schedule.json",
        dict(
            source_id=run.SID,
            source_digest=run.STATE["game_fingerprint"]["digest"],
            candidate_count=len(positive),
            sample_interval_ms=500,
            max_frames=28,
            windows_ms=windows,
            model=PRESENCE_MODEL,
            review_model=DECISION_MODEL,
            batch_size=SUBTITLE_GROUP_SIZE,
            scan_version=DIALOGUE_SCAN_VERSION,
            workers=DECISION_WORKERS,
            decision_concurrency=DECISION_WORKERS,
        ),
    )
    all_frames = dict(fm)
    text = {row["frame_id"]: row.get("screen_text_ja") or "" for row in combined["observations"]}
    crop_region = subtitle_region([fm[row["frame_id"]] for row in positive], text)
    templates = []
    if crop_region and windows:
        margin = loading_screens.NEARBY_MS
        anchors = [
            fm[o["frame_id"]]
            for o in combined["observations"]
            if o.get("loading_state") == "loading"
            and o.get("dialogue_role") == "ui"
            and o["frame_id"] in fm
            and any(a - margin <= fm[o["frame_id"]]["source_ms"] < b + margin for a, b in windows)
        ]
        templates = [
            (f["source_ms"], loading_screens.strokes(f["path"])) for f in subtitle_frames(anchors, crop_region)
        ]

    def inspect_window(item):
        i, (a, b) = item
        decision_root = run.ROOT / f"features/dialogue-presence-v{DIALOGUE_SCAN_VERSION}-{PRESENCE_MODEL}" / str(i)
        with ThreadPoolExecutor(max_workers=2) as pool:
            frames = list(pool.map(lambda t: run.frame(t, prefix="integration-dialogue-frames"), range(a, b, 500)))
        dense_rows = []
        tips = set()
        for offset in range(0, len(frames), SUBTITLE_GROUP_SIZE):
            group = frames[offset : offset + SUBTITLE_GROUP_SIZE]
            inspected = subtitle_frames(group, crop_region)
            tips.update(loading_screens.repeated_tips(inspected, templates))
            inspected = [f for f in inspected if f["id"] not in tips]
            if not inspected:
                dense_rows.extend(dict(frame_id=f["id"], text_role="other_ui", source_ms=f["source_ms"]) for f in group)
                continue
            decision = classify_decider(
                decision_root / f"{offset:03}",
                inspected,
                subtitle_questions(inspected),
                "Images are independently owned subtitle samples. Judge the actual supplied image, not adjacent dialogue.",
                budget=run.BUDGET,
                model=PRESENCE_MODEL,
                repo=None,
            )
            accepted = accepted_answers(decision["answers"])
            pending = [f for f in group if f["id"] not in accepted and f["id"] not in tips]
            if pending and crop_region is not None:
                full = classify(
                    decision_root / f"{offset:03}/paired-review",
                    *subtitle_review_inputs(pending, inspected),
                    budget=run.BUDGET,
                    model=DECISION_MODEL,
                )
                accepted.update(accepted_answers(full["answers"]))
                pending = [f for f in pending if f["id"] not in accepted]
            fallback = dict.fromkeys(tips, "other_ui")
            if pending:
                fallback_ids = [f["id"] for f in pending]
                fallback_schema = obj(
                    dict(
                        observations=dict(
                            type="array",
                            minItems=len(pending),
                            maxItems=len(pending),
                            items=obj(
                                dict(
                                    frame_id=dict(type="string", enum=fallback_ids),
                                    text_role=dict(type="string", enum=list(roles.values())),
                                )
                            ),
                        )
                    )
                )
                value = query(
                    f"dialogue-decisions-fallback-v{DIALOGUE_SCAN_VERSION}-{DECISION_MODEL}-{i}-{offset}",
                    fallback_schema,
                    "Classify visible text per image: actual character dialogue, other interface text, no text or uncertain. "
                    "Judge each actual image independently; do not carry subtitle presence across a camera cut or a neighboring image. "
                    "Visible dialogue subtitles normally contain a spoken sentence, sometimes with a speaker name. "
                    "A cutscene or speaking character without visible subtitle text is not character_dialogue. "
                    "Menus/items/notifications are other_ui. Ignore FPS counters and recording overlays. "
                    "Preserve chronological image order and exact frame ownership.",
                    pending,
                )
                if [r["frame_id"] for r in value["observations"]] != fallback_ids:
                    raise ValueError("Dialogue fallback ownership mismatch")
                fallback.update({r["frame_id"]: r["text_role"] for r in value["observations"]})
            dense_rows.extend(
                dict(
                    frame_id=f["id"],
                    text_role=("character_dialogue" if accepted[f["id"]] else "none")
                    if f["id"] in accepted
                    else fallback[f["id"]],
                    source_ms=f["source_ms"],
                )
                for f in group
            )
        dense = dense_rows
        if crop_region is not None:
            edge_ids = [key for key in subtitle_edge_checks(dense) if key not in tips]
            lookup = {f["id"]: f for f in frames}
            corrected = {}
            for offset in range(0, len(edge_ids), SUBTITLE_GROUP_SIZE):
                group = [lookup[key] for key in edge_ids[offset : offset + SUBTITLE_GROUP_SIZE]]
                result = classify_decider(
                    decision_root / f"edge-check-{offset:03}",
                    group,
                    subtitle_questions(group),
                    "Verify subtitle presence in full-frame samples at a crop-derived dialogue edge. Judge each actual image independently.",
                    budget=run.BUDGET,
                    model=PRESENCE_MODEL,
                    repo=None,
                )
                accepted = accepted_answers(result["answers"])
                corrected.update(
                    {key: "character_dialogue" if present else "none" for key, present in accepted.items()}
                )
                pending = [f for f in group if f["id"] not in accepted]
                if pending:
                    pending_ids = [f["id"] for f in pending]
                    contract = obj(
                        dict(
                            observations=dict(
                                type="array",
                                minItems=len(pending),
                                maxItems=len(pending),
                                items=obj(
                                    dict(
                                        frame_id=dict(type="string", enum=pending_ids),
                                        text_role=dict(type="string", enum=list(roles.values())),
                                    )
                                ),
                            )
                        )
                    )
                    fallback = query(
                        f"dialogue-edge-fallback-v{DIALOGUE_SCAN_VERSION}-{DECISION_MODEL}-{i}-{offset}",
                        contract,
                        "Classify literal visible text in each image independently: character dialogue subtitles, other UI, none or uncertain. "
                        "Ignore HUD/FPS; do not infer from neighboring images. Preserve exact frame order.",
                        pending,
                    )
                    if [r["frame_id"] for r in fallback["observations"]] != pending_ids:
                        raise ValueError("Dialogue edge ownership mismatch")
                    corrected.update({r["frame_id"]: r["text_role"] for r in fallback["observations"]})
            dense = [dict(row, text_role=corrected.get(row["frame_id"], row["text_role"])) for row in dense]
        run.save(decision_root / "observations.json", dict(observations=dense, loading_tip_ids=sorted(tips)))
        return a, b, dense, frames

    # Do not mutate shared evidence in workers; overlapping scopes reduce in source order.
    for a, b, dense, frames in ordered_collection(inspect_window, enumerate(windows), workers=DECISION_WORKERS):
        coarse = refine_dialogue_observations(
            coarse,
            dense,
            source_id=run.SID,
            dense_source_id=run.SID,
            source_digest=run.STATE["game_fingerprint"]["digest"],
            dense_source_digest=run.STATE["game_fingerprint"]["digest"],
            scope_ms=(a, b),
            sample_interval_ms=500,
        )
        all_frames.update({f["id"]: f for f in frames})
    guards = sampled_dialogue_guards(
        coarse, source_id=run.SID, source_digest=run.STATE["game_fingerprint"]["digest"], max_sample_gap_ms=3500
    )
    run.save(
        cache,
        dict(
            source_id=run.SID,
            source_digest=run.STATE["game_fingerprint"]["digest"],
            scan_version=DIALOGUE_SCAN_VERSION,
            decision_model=PRESENCE_MODEL,
            review_model=DECISION_MODEL,
            guards=guards,
            frames=list(all_frames.values()),
        ),
    )
    return guards, all_frames


def subtitle_region(positive, text=None):
    if not positive:
        return None
    from .subtitle_crop import combined_region, consensus_layout, content_region

    ordered = sorted({f["id"]: f for f in positive}.values(), key=lambda f: f["source_ms"])
    examples = ordered if len(ordered) <= 5 else [ordered[round(i * (len(ordered) - 1) / 4)] for i in range(5)]
    ids = [f["id"] for f in examples]
    schema = obj(
        dict(
            frames=dict(
                type="array",
                minItems=len(ids),
                maxItems=len(ids),
                items=obj(
                    dict(
                        frame_id=dict(type="string", enum=ids),
                        has_subtitle=dict(type="boolean"),
                        left=dict(type="number"),
                        top=dict(type="number"),
                        right=dict(type="number"),
                        bottom=dict(type="number"),
                    )
                ),
            )
        )
    )
    layout = query(
        "subtitle-layout-decisions-v2",
        schema,
        "Locate visible dialogue subtitles and speaker-name labels. Return tight boxes as fractions of frame width/height. "
        "Bound the actual visible lettering in each image independently, including every line. "
        "Exclude menus, timestamps, title cards, HUD, FPS, items and notifications. "
        "If absent use has_subtitle false and zero coordinates. Preserve image order.",
        examples,
    )
    try:
        selected = consensus_layout(layout, examples)
        region = combined_region(selected)
        used = [row["frame_id"] for row in selected["frames"] if row["has_subtitle"]]
        run.save(run.ROOT / "features/subtitle-crop-region.json", dict(
            region=region, content_region=content_region(region, ordered, text or {}),
            no_resize=True, status="located", sample_ids=ids, layout_ids=used
        ))
        return region
    except ValueError as error:
        run.save(run.ROOT / "features/subtitle-crop-region.json", dict(status="full_frame_fallback", reason=str(error)))
        return None


def subtitle_frames(frames, region, *, directory="integration-subtitle-crops"):
    if region is None:
        return frames
    from .subtitle_crop import crop_frame

    result = []
    for frame in frames:
        path = run.ROOT / directory / f"{frame['source_ms']:09}.jpg"
        crop_frame(frame["path"], path, region)
        result.append(dict(frame, path=str(path)))
    return result


def subtitle_groups(guards, all_frames):
    from subtitler import subtitle_consolidation

    region_path = run.ROOT / "features/subtitle-crop-region.json"
    layout = run.load(region_path) if region_path.exists() else {}
    region = layout.get("content_region", layout.get("region"))
    ids = list(dict.fromkeys(key for guard in guards for key in guard["evidence_frame_ids"]))
    # Terminology and relevance consume the same grouping. Bind the cache to
    # original pixels before producing any crops, including singleton groups.
    sources = [(key, all_frames[key]["source_ms"], hashlib.sha256(Path(all_frames[key]["path"]).read_bytes()).hexdigest())
               for key in ids]
    identity = [(guard["id"], guard["evidence_frame_ids"]) for guard in guards]
    digest = hashlib.sha256(json.dumps([region, identity, sources], separators=(",", ":")).encode()).hexdigest()
    folder = (run.ROOT / "features/subtitle-consolidation" / f"v{subtitle_consolidation.VERSION}"
              / subtitle_consolidation.MODEL / digest[:24])
    if (folder / "groups.json").exists():
        saved = run.load(folder / "groups.json")
        if saved.get("input_digest") == digest:
            return saved["groups"]
    directory = "integration-content-crops" if region != layout.get("region") else "integration-subtitle-crops"
    crops = {f["id"]: f for f in subtitle_frames([all_frames[key] for key in ids], region, directory=directory)}
    return subtitle_consolidation.consolidate(
        guards,
        all_frames,
        crops,
        folder,
        input_digest=digest,
        budget=run.BUDGET,
        cropped=region is not None,
    )


def relevance(guards, all_frames, combined):
    from subtitler.subtitle_consolidation import batches as group_batches, expand, project

    groups = subtitle_groups(guards, all_frames)
    model = DECISION_MODEL
    batches = group_batches(groups)
    run.save(
        run.ROOT / "features/dialogue-relevance-schedule.json",
        dict(
            source_id=run.SID,
            source_digest=run.STATE["game_fingerprint"]["digest"],
            batches=batches,
            max_images=8,
            max_ranges=8,
            max_span_ms=60000,
            model=model,
            workers=run.BUDGET.luna_limit,
            decision_concurrency=DECISION_WORKERS,
            consolidated_subtitles=True,
        ),
    )

    def inspect_batch(item):
        i, batch = item
        ids = [row["decision_id"] for row in batch]
        image_ids = list(dict.fromkeys(key for row in batch for key in row["evidence_frame_ids"]))
        frames = [all_frames[key] for key in image_ids]
        lo, hi = min(row["start_ms"] for row in batch), max(row["end_ms"] for row in batch)
        fm = {f["id"]: f for f in combined["frames"]}
        context = [o for o in combined["observations"] if lo - 3500 <= fm[o["frame_id"]]["source_ms"] <= hi + 3500]
        decision = classify(
            run.ROOT / f"features/relevance-decisions-v{DIALOGUE_RELEVANCE_VERSION}-{model}-{i}",
            frames,
            relevance_questions(batch),
            json.dumps(dict(ranges=batch, gameplay_context=context), ensure_ascii=False, separators=(",", ":")),
            budget=run.BUDGET,
            model=model,
        )
        accepted = accepted_answers(decision["answers"])
        if len(accepted) == len(batch):
            return relevance_rows(batch, accepted)
        pending_batch = [row for row in batch if row["decision_id"] not in accepted]
        pending_ids = [row["decision_id"] for row in pending_batch]
        pending_image_ids = list(dict.fromkeys(key for row in pending_batch for key in row["evidence_frame_ids"]))
        pending_frames = [all_frames[key] for key in pending_image_ids]
        schema = obj(
            dict(
                decisions=dict(
                    type="array",
                    minItems=len(pending_batch),
                    maxItems=len(pending_batch),
                    items=obj(
                        dict(
                            decision_id=dict(type="string", enum=pending_ids),
                            relevance=dict(type="string", enum=["story_dialogue", "generic_combat_bark", "uncertain"]),
                            reason_ja=dict(type="string"),
                        )
                    ),
                )
            )
        )
        value = query(
            f"dialogue-relevance-decisions-fallback-v{DIALOGUE_RELEVANCE_VERSION}-{model}-{i}",
            schema,
            "Classify each supplied dialogue range independently using only its assigned images, with surrounding gameplay observations as context. "
            "story_dialogue means scene-specific story, instructions, discoveries, objectives, or consequential interaction. "
            "generic_combat_bark means incidental attack cries, taunts, impact reactions, or short reusable combat exclamations without scene-specific information. "
            "Generic describes reusable content; it does not require the same line to appear twice in the supplied evidence. "
            "A generic combat bark requires evidence of active combat or an immediate combat action. "
            "Dialogue during traversal, introductions, or scripted interactions is not a combat bark merely because it sounds like a taunt. "
            "Intelligible words or a character name alone do not make a combat bark story dialogue. "
            "Use uncertain when the evidence genuinely cannot distinguish these; story dialogue and uncertainty are protected. "
            "Do not invent subtitle text or infer absent story content. "
            "Return one decision per decision_id in supplied order, with a brief Japanese factual reason. Large ranges may be split into evidence fragments; judge the assigned fragment.\n"
            + json.dumps(
                dict(ranges=pending_batch, gameplay_context=context), ensure_ascii=False, separators=(",", ":")
            ),
            pending_frames,
        )
        if [r["decision_id"] for r in value["decisions"]] != pending_ids:
            raise ValueError("Dialogue relevance batch ownership/order mismatch")
        resolved = {
            row["decision_id"]: row
            for row in relevance_rows([row for row in batch if row["decision_id"] in accepted], accepted)
        }
        resolved.update({row["decision_id"]: row for row in value["decisions"]})
        return [resolved[key] for key in ids]

    with ThreadPoolExecutor(max_workers=run.BUDGET.luna_limit) as pool:
        rows = [row for result in pool.map(inspect_batch, enumerate(batches)) for row in result]
    run.save(run.ROOT / "features/subtitle-frame-relevance.json", dict(frames=project(batches, rows)))
    decisions = combine_relevance(guards, expand(batches), rows)
    protected, optional = editorial_dialogue_guards(guards, decisions)
    run.save(run.ROOT / "features/dialogue.json", dict(protected=protected, optional=optional))
    return protected, optional


def relevance_from_cached(features, combined):
    guards = sorted(
        features["protected_game_dialogue"] + features["optional_game_dialogue"], key=lambda g: g["start_ms"]
    )
    ids = list(dict.fromkeys(key for guard in guards for key in guard["evidence_frame_ids"]))
    frames = {f["id"]: f for f in combined["frames"]}
    missing = [key for key in ids if key not in frames]
    with ThreadPoolExecutor(max_workers=2) as pool:
        frames.update(
            (f["id"], f)
            for f in pool.map(
                lambda key: run.frame(int(key.rsplit("-", 1)[1]), prefix="integration-dialogue-frames"), missing
            )
        )
    return relevance(guards, frames, combined)


def main():
    started = time.monotonic()
    for name, path in [("game_fingerprint", run.GAME), ("mic_fingerprint", run.MIC)]:
        if asdict(run.fingerprint_source(path)) != run.STATE[name]:
            raise ValueError("Preserved feature collection source fingerprint changed")
    combined = run.load(run.ROOT / "visual/combined.json")
    speech = run.load(run.ROOT / "audio/planner-evidence.json")
    result = dict(
        source_id=run.SID,
        game_digest=run.STATE["game_fingerprint"]["digest"],
        mic_digest=run.STATE["mic_fingerprint"]["digest"],
        status={},
    )
    run.save(run.ROOT / "features/state.json", dict(status="running"))
    try:
        # Four feature branches share the canonical budget; native clips use four workers.
        with ThreadPoolExecutor(max_workers=4) as pool:
            futures = {
                name: pool.submit(fn, arg)
                for name, fn, arg in [
                    (
                        "terminology",
                        lambda _: run.load(run.ROOT / "features/prepass.json")
                        if (run.ROOT / "features/prepass.json").exists()
                        else terms(combined),
                        combined,
                    ),
                    ("vocalizations", vocals, speech),
                    ("visual_transitions", transitions, combined),
                    ("game_dialogue", dialogue, combined),
                ]
            }
            for name, f in futures.items():
                value = f.result()
                result["status"][name] = "complete"
                if name == "terminology":
                    result["prepass"] = value
                elif name == "vocalizations":
                    result["vocal_observations"] = value
                    result["vocal_inspection_unknowns"] = run.load(run.ROOT / "features/vocal-observations.json")[
                        "unknown"
                    ]
                    if result["vocal_inspection_unknowns"]:
                        result["status"][name] = "complete_with_unknowns"
                elif name == "visual_transitions":
                    result["protected_visual_transitions"] = value["guards"]
                    result["visual_cut_choices"] = value["black_choices"]
                else:
                    result["protected_game_dialogue"], result["optional_game_dialogue"] = value
                    result["dialogue_scan_version"] = DIALOGUE_SCAN_VERSION
                    result["dialogue_relevance_version"] = DIALOGUE_RELEVANCE_VERSION
                    result["dialogue_relevance_model"] = DECISION_MODEL
                run.save(run.ROOT / "features/partial.json", result)
        run.save(run.ROOT / "features/combined.json", result)
        run.save(
            run.ROOT / "features/state.json",
            dict(status="complete", elapsed_sec=time.monotonic() - started, budget=run.BUDGET.snapshot()),
        )
    except Exception as e:
        run.save(
            run.ROOT / "features/state.json",
            dict(status="blocked", reason=str(e), elapsed_sec=time.monotonic() - started),
        )
        raise


if __name__ == "__main__":
    main()
