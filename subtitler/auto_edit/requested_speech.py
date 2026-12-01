"""Fulfill bounded planner speech requests using the production hosted recognizer."""

from concurrent.futures import Future
from dataclasses import asdict, replace
import hashlib
import threading

import soundfile as sf


GPU_LOCK = threading.Lock()
_FLIGHTS_LOCK = threading.Lock()
_FLIGHTS = {}


def _recognize_once(run, cached, identity, target, recognize):
    from subtitler.artifact_io import write_json_artifact

    with _FLIGHTS_LOCK:
        flight = _FLIGHTS.get(cached)
        leader = flight is None
        if leader:
            flight = _FLIGHTS[cached] = Future()
    if not leader:
        result, origin, _ = flight.result()
        return result, origin, 0.0

    try:
        if (cached / "result.json").exists() and (cached / "identity.json").exists():
            if run.load(cached / "identity.json") != identity:
                raise ValueError("Requested speech cache identity differs")
            value = run.load(cached / "result.json"), cached, 0.0
            flight.set_result(value)
            return value

        result, cost = recognize()
        reusable = result.get("status") != "failed"
        if reusable:
            write_json_artifact(cached / "identity.json", identity)
            write_json_artifact(cached / "provenance.json", dict(origin=str(target)))
            # Result is the commit marker and is published last by atomic replace.
            write_json_artifact(cached / "result.json", result)
        flight.set_result((result, cached if reusable else target, cost))
        return result, None, cost
    except BaseException as error:
        flight.set_exception(error)
        raise
    finally:
        with _FLIGHTS_LOCK:
            del _FLIGHTS[cached]


def collect(run, packet, requests, folder, *, padding_ms=1500):
    if type(padding_ms) is not int or not 0 <= padding_ms <= 1500:
        raise ValueError("Invalid speech context padding")
    boundaries = {r["id"]: r["source_ms"] for r in packet["boundaries"]}
    scopes = []
    for request in requests:
        if request["kind"] not in {"speech_meaning", "following_context", "preceding_context", "visual_detail"}:
            continue
        lo = max(0, boundaries[request["start_id"]] - padding_ms)
        hi = min(run.DURATION, boundaries[request["end_id"]] + padding_ms)
        if request["kind"] == "following_context":
            hi = min(run.DURATION, hi + 30000)
        if request["kind"] == "preceding_context":
            lo = max(0, lo - 30000)
        for start in range(lo, hi, 57000):
            scopes.append((start, min(hi, start + 60000)))
    merged = []
    for lo, hi in sorted(set(scopes)):
        if merged and lo <= merged[-1][1] and hi - merged[-1][0] <= 60000:
            merged[-1] = (merged[-1][0], max(hi, merged[-1][1]))
        else:
            merged.append((lo, hi))
    if not merged:
        return []
    from subtitler.scoped_hosted_request import with_scoped_machine_terms
    from subtitler.editorial_supplementary_speech import recognition_evidence

    entries = run.load(run.ROOT / "features/prepass.json")["components"]["terminology"]["entries"]
    evidence = []
    native = run.ROOT / "audio/native.wav"
    for lo, hi in merged:
        target = folder / f"{lo:09}-{hi:09}"
        target.mkdir(parents=True, exist_ok=True)
        with sf.SoundFile(native) as wav:
            sr = wav.samplerate
            wav.seek(round(lo * sr / 1000))
            pcm = wav.read(round((hi - lo) * sr / 1000), dtype="float32")
        binding = dict(
            source_id=run.SID, scope_ms=[lo, hi], sample_rate=sr, audio_sha256=hashlib.sha256(pcm.tobytes()).hexdigest()
        )
        cfg = run.speech_config(1)
        request = run.TranscriptionRequest(
            input_path=run.MIC,
            wav_path=target / "native.wav",
            duration_sec=(hi - lo) / 1000,
            sample_rate=sr,
            language="ja",
            temp_dir=target,
            sidecar_base=None,
            glossary=[],
            metadata=dict(samples=pcm),
        )
        request = with_scoped_machine_terms(request, entries, source_id=run.SID, scope_ms=(lo, hi))
        from subtitler.editorial_speech_cache import speech_cache_key

        identity = dict(
            binding,
            config=cfg,
            language=request.language,
            glossary=[asdict(term) for term in request.glossary],
            metadata={k: v for k, v in request.metadata.items() if k != "samples"},
        )
        key = speech_cache_key(identity)
        cached = (run.ROOT / "requested-speech-cache" / key).resolve()
        # Preserve old evidence in caller folders; each recipe has its own child.
        target = target / key
        target.mkdir(parents=True, exist_ok=True)
        run.save(target / "binding.json", binding)
        run.save(target / "identity.json", identity)

        def recognize():
            path = target / "native.wav"
            sf.write(path, pcm, sr, subtype="FLOAT")
            clip_request = replace(request, wav_path=path, temp_dir=target)
            run.save(target / "config.json", cfg)
            usage = run.ApiUsageLedger()
            backend = run.ExistingPipelineBackend(
                run.load_workflow_config("hosted", target / "config.json"), usage, run.PipelineProfiler(False, None)
            )
            with run.BUDGET.slot("requested_hosted_speech"):
                result = asdict(backend.transcribe(clip_request, alignment_lock=GPU_LOCK))
            run.save(target / "usage.json", [asdict(r) for r in usage.rows])
            return result, usage.total_cost_usd

        result, reused_from, cost = _recognize_once(run, cached, identity, target, recognize)
        run.save(target / "result.json", result)
        summary = dict(binding, cost_usd=cost, cache_hit=reused_from == cached)
        if reused_from is not None:
            run.save(target / "usage.json", [])
            summary["reused_from"] = str(reused_from)
        run.save(target / "summary.json", summary)
        evidence.append(recognition_evidence(result, binding, packet["protected_audio"]))
    return evidence
