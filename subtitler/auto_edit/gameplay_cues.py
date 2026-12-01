"""Extract energy candidates from the bound gameplay file, independently of voice."""

import hashlib
import json
import subprocess
from .preflight import ffmpeg_binary

import numpy as np

from subtitler.editorial_gameplay_cues import energy_cues, safe_cues


def collect(run, packet):
    if packet["source_id"] != run.SID:
        raise ValueError("Gameplay cue source does not match packet")
    a, b = packet["scope_ms"]
    binding = dict(
        source_id=run.SID,
        game_fingerprint=run.STATE["game_fingerprint"],
        scope_ms=[a, b],
        audio_role="gameplay",
        audio_track=0,
        rate=4000,
        version=1,
    )
    key = hashlib.sha256(json.dumps(binding, sort_keys=True).encode()).hexdigest()[:20]
    path = run.ROOT / "gameplay-cues" / f"{key}.json"
    if path.exists():
        stored = run.load(path)
        if stored["binding"] != binding:
            raise ValueError("Gameplay cue cache binding changed")
        cues = stored["cues"]
    else:
        with run.IO:
            result = subprocess.run(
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
                    "-map",
                    "0:a:0",
                    "-vn",
                    "-ac",
                    "1",
                    "-ar",
                    "4000",
                    "-f",
                    "f32le",
                    "pipe:1",
                ],
                check=True,
                capture_output=True,
            )
        cues = energy_cues(np.frombuffer(result.stdout, dtype="<f4"), round(a))
        run.save(path, dict(binding=binding, cues=cues))
    return dict(
        audio_role="gameplay",
        audio_track=0,
        candidates=safe_cues(cues, packet),
        limitation="Energy rises/peaks only, not identified sounds or proven action conclusions. Music can produce peaks. "
        "Compare surrounding visuals and speech; never snap automatically or clip an impact tail.",
    )
