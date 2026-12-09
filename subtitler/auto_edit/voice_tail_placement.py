"""Offer a speech-safe departure before an independently classified incidental tail."""

from copy import deepcopy
import math

import numpy as np

from subtitler.settled_voice_tail import STRETCHED_TOKEN_MS, separated_final_syllable


def separated_activity(samples, rate, start_ms):
    """Find a quiet landing followed by a distinct post-word rise."""
    step = round(rate * 0.02)
    count = len(samples) // step
    if count < 8:
        return None
    levels = np.sqrt(np.mean(samples[: count * step].reshape(count, step) ** 2, axis=1))
    threshold = max(0.006, float(np.percentile(levels, 30)) * 1.8)
    active = levels >= threshold
    for i in range(5, count - 1):
        if active[i] and active[i + 1] and not any(active[i - 5 : i]):
            return start_ms + (i - 4) * 20, start_ms + i * 20
    return None


def apply(run, packet, plan, folder, validate):
    """Classify only proposed departures on guarded voice tails and recertify their joins."""
    guards = packet.get("voice_cut_envelopes", [])
    by_end = {v["end_ms"]: v for v in guards}
    edges = [
        (i, by_end[left["end_ms"]])
        for i, (left, right) in enumerate(zip(plan["sections"], plan["sections"][1:]))
        if left["treatment"] == "keep"
        and left["end_ms"] in by_end
        and right["treatment"] == "remove"
        and left.get("end_placement", "exact") == "exact"
    ]
    if not edges:
        return packet, plan, []
    audio = run.ROOT / "audio/result.json"
    if not audio.is_file():
        return packet, plan, []

    from .inspect_requested_audio import inspect, native_samples

    aligned = run.load(audio)
    tokens = [
        t
        for section in aligned["segments"]
        for t in section["tokens"]
        if t.get("source") == "ctc" and t["end"] > t["start"] and any(c.isalnum() for c in t["text"])
    ]
    native = {v["id"]: v for v in packet["protected_audio"]}
    rate = packet.get("export_rate", 60)
    changes = []
    report = []
    for i, guard in edges:
        voice = native.get(guard["id"])
        if voice is None:
            continue
        start, end = voice["start_ms"], voice["end_ms"]
        final = max((t for t in tokens if start <= t["start"] * 1000 < end), key=lambda t: t["end"], default=None)
        if final is None:
            continue
        token_start, last = final["start"] * 1000, final["end"] * 1000
        # Association with the complete final passage is required. A missing alignment
        # must not make an entire utterance look like an optional sound.
        if not any(
            voice["id"] in p.get("voice_ids", []) and abs(p["end_ms"] - last) <= 35
            for p in packet.get("semantic_speech", [])
        ):
            continue
        estimated = last > end or last - token_start >= STRETCHED_TOKEN_MS
        if estimated:
            check_start = math.floor(max(start, token_start - 100))
            samples, sample_rate = native_samples(run, check_start, math.ceil(end), "microphone")
            split = separated_final_syllable(
                samples, sample_rate, context_start_ms=check_start, token_start_ms=token_start,
            )
            if split is None:
                continue
            last, onset = split
            quiet_ms = max(last + 110, onset - 80)
        elif 240 <= end - last <= 1500:
            check_start = math.ceil(last + 80)
            samples, sample_rate = native_samples(run, check_start, math.ceil(end), "microphone")
            activity = separated_activity(samples, sample_rate, check_start)
            if activity is None:
                continue
            quiet_ms, onset = activity
        else:
            continue
        if not 240 <= end - last <= 1500:
            continue
        # Round up onto the export grid. Leave room on each side for frame rounding.
        cut = math.ceil(math.ceil(quiet_ms * rate / 1000) * 1000 / rate)
        left, right = plan["sections"][i : i + 2]
        if not max(last + 100, left["start_ms"]) < cut < onset - 17:
            continue
        lo, hi = math.floor(max(start, last - 550)), math.ceil(guard["end_ms"])
        request = dict(kind="speech_meaning", start_id=left["start_id"], end_id=left["end_id"])
        (evidence,) = inspect(
            run,
            packet,
            [request],
            run.ROOT / "features/voice-tail-audio",
            bounded_scope=(lo, hi),
            classify_tail=True,
            question=(
                f"The final syllable {'appears to end' if estimated else 'is aligned to end'} "
                f"around {round(last - lo)} ms into the clip. "
                f"Check for a quiet separation and distinct activity near {round(onset - lo)} ms. "
                "Determine whether that activity is incidental, part of speech, or expressive."
            ),
        )
        category = evidence.get("observations", {}).get("tail_class", "uncertain")
        proof = dict(
            source_id=packet["source_id"],
            voice_id=voice["id"],
            voice_span_ms=[start, end],
            last_word_end_ms=last,
            activity_onset_ms=onset,
            cut_ms=cut,
            previous_cut_ms=guard["end_ms"],
            classification=category,
            audio_binding=evidence["binding"],
        )
        report.append(proof)
        if category != "incidental_breath_or_sniff":
            continue
        material, candidate = deepcopy(packet), deepcopy(plan)
        material.setdefault("voice_tail_trims", []).append(proof)
        boundary = next((b for b in material["boundaries"] if b["source_ms"] == cut), None)
        if boundary is None:
            boundary = dict(id=f"voice-tail-departure-{voice['id']}-{cut}", source_ms=cut)
            material["boundaries"].append(boundary)
            material["boundaries"].sort(key=lambda b: b["source_ms"])
        candidate["sections"][i].update(end_id=boundary["id"], end_ms=cut)
        candidate["sections"][i + 1].update(start_id=boundary["id"], start_ms=cut)
        try:
            checked = validate(candidate, material)
        except ValueError as error:
            report[-1] = dict(proof, rejected_by=str(error))
            continue
        packet, plan = material, checked
        changes.append(proof)
    if report:
        run.save(folder / "voice-tail-audit.json", dict(probes=report, applied=changes))
    return packet, plan, changes
