"""Frame-safe cut envelopes remain separate from inferred speech boundaries."""
import math
from typing import Any


def voice_cut_envelopes(voices: list[dict[str, Any]], *, rate: int, duration_ms: float,
                        tail_frames: int = 2) -> list[dict[str, Any]]:
    if rate <= 0 or duration_ms <= 0 or tail_frames < 0:
        raise ValueError("Cut envelopes need valid source timing and margin")
    result = []
    for voice in voices:
        end_frame = math.ceil(voice["end_ms"] * rate / 1000) + tail_frames
        result.append(dict(voice, end_ms=min(duration_ms, math.ceil(end_frame * 1000 / rate)),
                           native_end_ms=voice["end_ms"], timing_basis="frame_grid_tail_safety_envelope"))
    return result



def permits_incidental_tail_cut(voice: dict[str, Any], point: float, packet: dict[str, Any]) -> bool:
    native_end = voice.get("native_end_ms", voice["end_ms"])
    return any(
        proof["source_id"] == packet["source_id"] and proof["voice_id"] == voice["id"]
        and proof["voice_span_ms"] == [voice["start_ms"], native_end]
        and voice["start_ms"] < proof["last_word_end_ms"] < point < proof["activity_onset_ms"] < native_end
        and point == proof["cut_ms"]
        and proof["classification"] == "incidental_breath_or_sniff"
        for proof in packet.get("voice_tail_trims", [])
    )


def assert_voice_cut_margin(plan: dict[str, Any], packet: dict[str, Any]) -> None:
    envelopes = packet.get("voice_cut_envelopes", [])
    for left, right in zip(plan["sections"], plan["sections"][1:]):
        if left["treatment"] == right["treatment"]:
            continue
        if "keep" not in {left["treatment"], right["treatment"]}:
            continue
        point = left["end_ms"]
        departure = left["treatment"] == "keep" and right["treatment"] == "remove"
        bad = [v["id"] for v in envelopes if v["start_ms"] < point < v["end_ms"]
               and not (departure and permits_incidental_tail_cut(v, point, packet))]
        if bad:
            raise ValueError(f"Treatment boundary falls inside voice tail safety envelope: {point}: {bad}")
