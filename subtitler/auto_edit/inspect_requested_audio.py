"""Native bounded vocal evidence for explicit unresolved planner audio requests."""

import base64
import hashlib
import io
import json
import os
import subprocess
from .preflight import ffmpeg_binary, native_audio_endpoint
from subtitler.perplexity_decisions import retry_provider
from urllib.request import Request, HTTPRedirectHandler, build_opener

import soundfile as sf
import numpy as np


def native_samples(run, lo, hi, audio_role):
    if audio_role == "microphone":
        with sf.SoundFile(run.ROOT / "audio/native.wav") as wav:
            sr = wav.samplerate
            wav.seek(round(lo * sr / 1000))
            return wav.read(round((hi - lo) * sr / 1000), dtype="float32"), sr
    if audio_role != "gameplay":
        raise ValueError("Unknown native audio role")
    with run.IO:
        result = subprocess.run(
            [
                ffmpeg_binary(),
                "-v",
                "error",
                "-nostdin",
                "-ss",
                str(lo / 1000),
                "-i",
                str(run.GAME),
                "-t",
                str((hi - lo) / 1000),
                "-map",
                f"0:a:{getattr(run, 'GAME_AUDIO_TRACK', 0)}",
                "-vn",
                "-ac",
                "1",
                "-ar",
                "16000",
                "-f",
                "f32le",
                "pipe:1",
            ],
            check=True,
            capture_output=True,
        )
    return np.frombuffer(result.stdout, dtype="<f4"), 16000


def encode_excerpt(pcm, sr, requested_ms):
    actual_duration_ms = min(requested_ms, len(pcm) * 1000 // sr)
    minimum_frames = int(0.5 * sr)
    if len(pcm) < minimum_frames:
        shape = (minimum_frames - len(pcm), *pcm.shape[1:])
        pcm = np.concatenate((pcm, np.zeros(shape, dtype=pcm.dtype)))
    buf = io.BytesIO()
    sf.write(buf, pcm, sr, format="WAV", subtype="PCM_16")
    return buf.getvalue(), actual_duration_ms


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        raise RuntimeError("Credential redirect rejected")


def response_value(body, schema, duration_ms):
    from subtitler.hosted_inspection import _validate

    try:
        calls = body["choices"][0]["message"].get("tool_calls", [])
        if len(calls) != 1 or calls[0]["function"]["name"] != "describe_audio":
            return None
        value = json.loads(calls[0]["function"]["arguments"])
        if not _validate(value, schema):
            return None
        if not all(
            0 <= e["approximate_start_ms"] < e["approximate_end_ms"] <= duration_ms for e in value["expressions"]
        ):
            return None
        return value
    except (KeyError, IndexError, ValueError, TypeError):
        return None


def recover_response(run, target, schema, duration_ms, submit):
    """Keep rejected responses; one fresh listening retry, never synthetic repair."""
    bodies = []
    for attempt in range(2):
        file = target / ("response.json" if attempt == 0 else "retry-1/response.json")
        if file.exists():
            body = run.load(file)
        else:
            body = submit(attempt)
            run.save(file, body)
        bodies.append(body)
        value = response_value(body, schema, duration_ms)
        if value is not None:
            return value, bodies
    return None, bodies


def inspect(
    run,
    packet,
    requests,
    folder,
    *,
    delivery_detail=False,
    audio_role="microphone",
    bounded_scope=None,
    question="",
    classify_tail=False,
):
    if audio_role not in {"microphone", "gameplay"}:
        raise ValueError("Unknown native audio role")
    if packet.get("source_id") != run.SID:
        raise ValueError("Native audio request belongs to another source")
    if bounded_scope is not None:
        lo, hi = bounded_scope
        if not 0 <= lo < hi <= run.DURATION or hi - lo > 30000:
            raise ValueError("Invalid bounded source audio request")
    if not any(
        r["kind"] in {"speech_meaning", "following_context", "preceding_context", "visual_detail"} for r in requests
    ):
        return []
    key = os.environ["DASHSCOPE_API_KEY"]
    base = native_audio_endpoint()

    def obj(fields):
        return dict(type="object", properties=fields, required=list(fields), additionalProperties=False)

    fields = dict(
        expressions=dict(
            type="array",
            items=obj(
                dict(
                    description_ja=dict(type="string"),
                    delivery=dict(
                        type="string", enum=["ordinary_speech", "expressive_words", "nonword_expression", "uncertain"]
                    ),
                    approximate_start_ms=dict(type="integer", minimum=0),
                    approximate_end_ms=dict(type="integer", minimum=0),
                    timing_uncertainty_ms=dict(type="integer", minimum=0),
                )
            ),
        ),
        audible_summary_ja=dict(type="string"),
        timing_reliability=dict(type="string", enum=["approximate", "unresolved"]),
    )
    if classify_tail:
        fields["tail_class"] = dict(
            type="string", enum=["incidental_breath_or_sniff", "speech_or_expressive_sound", "uncertain"]
        )
    schema = obj(fields)
    if delivery_detail:
        props = fields["expressions"]["items"]["properties"]
        props.update(
            intensity=dict(type="string", enum=["quiet", "ordinary", "forceful", "uncertain"]),
            pattern=dict(type="string", enum=["single", "repeated", "sustained", "uncertain"]),
            observable_delivery_ja=dict(type="string"),
        )
        fields["expressions"]["items"]["required"] = list(props)
    from .requested_refinement import scopes as context_scopes

    scopes = sorted(
        {
            (lo, hi)
            for lo, hi, kind in context_scopes(packet, requests, run.DURATION)
            if kind in {"speech_meaning", "following_context", "preceding_context", "visual_detail"}
        }
    )
    if bounded_scope is not None:
        scopes = [tuple(bounded_scope)]
    output = []
    for lo, hi in scopes:
        pcm, sr = native_samples(run, lo, hi, audio_role)
        wav_bytes, actual_duration_ms = encode_excerpt(pcm, sr, hi - lo)
        target = folder / f"{lo:09}-{hi:09}"
        if len(pcm) < int(0.5 * sr):
            # Preserve the original short-WAV request and its binding on resume.
            target = target / "padded-500ms"
        target.mkdir(parents=True, exist_ok=True)
        path = target / "native.wav"
        binding = dict(
            source_id=run.SID,
            scope_ms=[lo, hi],
            actual_duration_ms=actual_duration_ms,
            audio_sha256=hashlib.sha256(wav_bytes).hexdigest(),
            delivery_detail=bool(delivery_detail),
            model="qwen3.8-omni-flash",
        )
        if bounded_scope is not None or audio_role != "microphone" or question:
            binding.update(
                audio_role=audio_role,
                audio_track=0,
                question=question,
                source_fingerprint=run.STATE["game_fingerprint" if audio_role == "gameplay" else "mic_fingerprint"],
            )
        if classify_tail:
            binding["classify_tail"] = True
        if (target / "binding.json").exists() and run.load(target / "binding.json") != binding:
            raise ValueError("Native audio evidence cache belongs to different audio or request contract")
        path.write_bytes(wav_bytes)
        run.save(target / "binding.json", binding)

        def submit(attempt):
            prompt = (
                f"Listen only to this {audio_role} excerpt. Describe directly audible speech and vocal expressions, "
                "distinguishing ordinary words from expressive delivery, exclamation, laughter, throat clearing or breathing. "
                "Do not decide edits, infer comedy, correct game terminology, or infer visible events. "
                "A past classifier label is not supplied. Describe what the sound is like, not just a class label. "
                "Times are approximate milliseconds relative to this excerpt; report uncertainty honestly. "
                f"Its source duration is {actual_duration_ms} milliseconds. Ignore any trailing transport padding. Return the function output."
            )
            if question:
                prompt += (
                    " The following is a factual question to investigate, not an established fact. "
                    "Report audible words, whether the utterance completes, and timing uncertainty; "
                    "do not infer speech from subtitles or decide the edit. " + question
                )
            if classify_tail:
                prompt += (
                    " Classify the post-word tail named in the question. Use incidental_breath_or_sniff "
                    "only if the final word audibly finishes, a quiet gap follows it, and the later "
                    "activity is an ordinary separated breath or sniff without words or expressive "
                    "delivery. Return uncertain when the separation or sound type is unclear."
                )
            if delivery_detail:
                prompt += (
                    " Describe the physical delivery of each expression: quiet versus forceful, single versus "
                    "repeated versus sustained, abrupt onset, drawn-out sound and changes in force or pitch. "
                    "Describe audible cues for an ordinary physiological sound versus a conspicuously performed "
                    "sound without asserting an intention. Do not infer humor or a desired editorial answer. "
                    "Class names alone are insufficient; report what is audible, including uncertainty."
                )
            if attempt:
                prompt += (
                    " A previous response failed format validation. Listen to the supplied audio again; "
                    "do not infer what the previous answer said. Return one describe_audio call with syntactically "
                    "valid JSON arguments: escape quotation marks inside strings, use the supplied field names "
                    "and enums exactly, and keep times within this excerpt. Do not return markdown or prose outside the call."
                )
            payload = dict(
                model="qwen3.8-omni-flash",
                modalities=["text"],
                enable_thinking=True,
                reasoning_effort="medium",
                max_tokens=4096 if attempt else 2048,
                messages=[
                    dict(
                        role="user",
                        content=[
                            dict(type="text", text=prompt),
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
                tools=[dict(type="function", function=dict(name="describe_audio", parameters=schema, strict=True))],
                tool_choice=dict(type="function", function=dict(name="describe_audio")),
            )
            request = Request(
                base.rstrip("/") + "/chat/completions",
                data=json.dumps(payload).encode(),
                headers={"Authorization": "Bearer " + key, "Content-Type": "application/json"},
            )

            def send():
                with (
                    run.BUDGET.slot("requested_native_audio"),
                    build_opener(NoRedirect()).open(request, timeout=120) as response,
                ):
                    return json.loads(response.read())

            return retry_provider(send, "Requested native audio")

        value, bodies = recover_response(run, target, schema, min(hi - lo, actual_duration_ms), submit)
        cost = sum(
            sum(body.get("usage", {}).get(k, 0) for k in ["prompt_tokens", "completion_tokens"]) * 4 / 1000000
            for body in bodies
        )
        if value is None:
            record = dict(
                binding=binding,
                status="unresolved",
                reason="Native audio output failed validation after one fresh bounded retry; unknown is not evidence against retention",
                exact_cut_authority=False,
                lexical_replacement_allowed=False,
                attempts=len(bodies),
                conservative_rate_estimate_usd=cost,
            )
            run.save(target / "evidence.json", record)
            output.append(record)
            continue
        record = dict(
            binding=binding,
            observations=value,
            exact_cut_authority=False,
            lexical_replacement_allowed=False,
            attempts=len(bodies),
            conservative_rate_estimate_usd=cost,
        )
        run.save(target / "evidence.json", record)
        output.append(record)
    return output
