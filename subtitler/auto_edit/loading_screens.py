"""Source-bound loading observations. No evidence here authorizes a cut."""

import re
from concurrent.futures import ThreadPoolExecutor

import numpy as np
from PIL import Image, ImageFilter

from subtitler.analysis_decisions import classify
from subtitler.editorial_concurrency import DECIDER_WORKERS

MODEL = "pplx-decider-v1.3"
NEARBY_MS = 4000
CUE = re.compile(
    r"(?<!リ)(?<!ダウン)ロード(?:画面|用の説明|中)|読み込み(?:中|表示|画面)|ローディング|ヒント画面|\bloading\b", re.I
)


def candidate(row):
    text = " ".join(row.get(k, "") for k in ("ongoing_state_ja", "instant_event_ja", "screen_text_ja"))
    return bool(CUE.search(text)) or (
        row.get("transition_state") == "in_progress"
        and row.get("dialogue_role") == "ui"
        and row.get("activity") in ("scripted_sequence", "uncertain")
    )


def packets(combined):
    obs = {x["frame_id"]: x for x in combined["observations"]}
    frames = sorted(
        [f for f in combined["frames"] if f["id"].startswith("game-frame-") and f["id"] in obs],
        key=lambda f: f["source_ms"],
    )
    seeds = [i for i, f in enumerate(frames) if candidate(obs[f["id"]])]
    targets = set(seeds)
    for i in seeds:
        for k in (i - 1, i + 1):
            if 0 <= k < len(frames) and abs(frames[k]["source_ms"] - frames[i]["source_ms"]) <= NEARBY_MS:
                targets.add(k)
    while targets:
        start = min(targets)
        end = start
        while (
            end + 1 in targets
            and end - start < 5
            and frames[end + 1]["source_ms"] - frames[end]["source_ms"] <= NEARBY_MS
        ):
            end += 1
        targets.difference_update(range(start, end + 1))
        yield frames[max(0, start - 1) : end + 2], {f["id"] for f in frames[start : end + 1]}


def check(run, folder, frames, targets):
    qs = [
        dict(
            type="choice",
            name=f["id"],
            instructions=f"Which screen is visible in image {i + 1}? Judge this exact frame. Use other if no evidence of loading.",
            choices=[
                dict(
                    value="loading",
                    description="A dedicated loading interstitial between scenes, typically static art with a tip, or a loading indicator on an otherwise blank screen.",
                ),
                dict(value="transition", description="Visible blend of loading and gameplay."),
                dict(
                    value="other",
                    description="Everything else including ordinary black fades, death/results, title screens, menus, tutorials, cutscenes, and icons over gameplay.",
                ),
            ],
        )
        for i, f in enumerate(frames)
        if f["id"] in targets
    ]
    return classify(
        folder,
        frames,
        qs,
        "Chronological screenshots. Look for full-screen waiting between scenes. A spinner alone over a playable scene or inside a menu is not a loading screen. Do not infer loading from darkness alone.",
        model=MODEL,
        repo=None,
        budget=run.BUDGET,
    )["answers"]


def possible_anchor(row):
    """The visual evidence required before a decision can confirm a loading screen."""
    return (
        row["dialogue_role"] != "character_subtitle"
        and row["activity"] not in ("menu", "combat", "traversal")
        and CUE.search(" ".join(row.get(k, "") for k in ("ongoing_state_ja", "instant_event_ja"))) is not None
    )


def requested_packets(combined, windows):
    """Select stable source packets near a consumer's half-open time ranges.

    Keep context images and original packet indices intact for other consumers.
    A loading decision cannot be used without a nearby corroborating anchor.
    """
    if not windows:
        return
    obs = {row["frame_id"]: row for row in combined["observations"]}
    anchors = [
        f["source_ms"]
        for f in combined["frames"]
        if f["id"].startswith("game-frame-")
        and f["id"] in obs
        and possible_anchor(obs[f["id"]])
        and any(lo - NEARBY_MS <= f["source_ms"] < hi + NEARBY_MS for lo, hi in windows)
    ]
    if not anchors:
        return
    for index, (frames, targets) in enumerate(packets(combined)):
        if any(f["id"] in targets and any(abs(f["source_ms"] - t) <= NEARBY_MS for t in anchors) for f in frames):
            yield index, (frames, targets)


def inspect(run, combined, windows):
    batches = list(requested_packets(combined, windows))
    if not batches:
        return []

    def verify(item):
        index, (frames, targets) = item
        return check(run, run.ROOT / "loading" / f"{index:04}", frames, targets)

    with ThreadPoolExecutor(max_workers=DECIDER_WORKERS) as pool:
        return [r for batch in pool.map(verify, batches) for r in batch]


def thumbnail(frame):
    with Image.open(frame["path"]) as img:
        return np.asarray(img.convert("L").resize((128, 72)), dtype=np.float32)


def same_scene(left, right):
    # Coarse narration can lead the image by one sample. Require the same
    # textured still, allowing small changes such as an animated progress icon.
    a, b = thumbnail(left), thumbnail(right)
    return min(a.std(), b.std()) > 4 and np.abs(a - b).mean() < 2


def collect(run, combined, *, windows):
    """Annotate only requested neighborhoods. Missing annotations imply no judgment."""
    answers = inspect(run, combined, windows)
    frames = {f["id"]: f for f in combined["frames"]}
    obs = {o["frame_id"]: o for o in combined["observations"]}

    def time(key):
        return frames[key]["source_ms"]

    picks = {a["name"]: a.get("choice") for a in answers}
    # A decision on its own is insufficient. An interactive menu, plain
    # darkness, or a spinner over play must not suppress existing dialogue.
    anchors = {k for k, v in picks.items() if v == "loading" and possible_anchor(obs[k])}

    def near(key):
        return sorted(
            (k for k in anchors if abs(time(key) - time(k)) <= NEARBY_MS), key=lambda k: (abs(time(key) - time(k)), k)
        )

    linked = {}
    for k, v in picks.items():
        if v == "loading" and k not in anchors:
            match = next((ref for ref in near(k) if same_scene(frames[ref], frames[k])), None)
            if match:
                linked[k] = match
    confirmed = anchors.union(linked)
    transitions = {k for k, v in picks.items() if v == "transition" and near(k)}
    revised = []
    for k, o in obs.items():
        if k in confirmed:
            if k in linked and o["dialogue_role"] == "character_subtitle":
                # Drop the displaced gameplay caption. The adjacent still is
                # evidence for the screen type, not for verbatim OCR at this time.
                o = dict(
                    o,
                    ongoing_state_ja="ロード画面が続いている。",
                    instant_event_ja="",
                    screen_text_ja="",
                    activity="uncertain",
                )
            o = dict(
                o,
                loading_state="loading",
                dialogue_role="ui" if o["dialogue_role"] == "character_subtitle" else o["dialogue_role"],
            )
        elif k in transitions:
            o = dict(o, loading_state="transition")
        revised.append(o)
    detection = dict(
        model=MODEL,
        source_id=run.SID,
        source_digest=run.STATE["game_fingerprint"]["digest"],
        loading_ids=sorted(confirmed, key=time),
        transition_ids=sorted(transitions, key=time),
        authority="Sampled screen states only. No cut authority or implication of continuous coverage.",
    )
    run.save(
        run.ROOT / "loading/observations.json",
        dict(
            detection,
            windows=windows,
            answers=answers,
            corroborating_frames=linked,
            displaced=[obs[k] for k in sorted(linked)],
        ),
    )
    return dict(combined, observations=revised, loading_detection=detection)


def strokes(path):
    with Image.open(path) as im:
        gray = im.convert("L")
        return np.asarray(gray, dtype=np.float32) - np.asarray(
            gray.filter(ImageFilter.GaussianBlur(2)), dtype=np.float32
        )


def same_tip(reference, observed):
    """Check aligned text strokes even during a fade. New lettering breaks the match."""
    if reference.shape != observed.shape:
        return False
    mask = np.abs(reference) > 18
    if np.count_nonzero(mask) < 100:
        return False
    a, b = reference[mask], observed[mask]
    scale = float((a * b).sum() / (a * a).sum())
    if not 0.3 <= scale <= 1.5:
        return False
    # Compression noise persists even when the original letters have faded.
    if np.mean(np.abs(b - scale * a)) > max(5, scale * 6):
        return False
    return np.count_nonzero(np.abs(observed - scale * reference) > 20) < max(12, mask.sum() * 0.05)


def repeated_tips(inspected, templates):
    if not templates:
        return set()
    result = set()
    for f in inspected:
        nearby = [pixels for stamp, pixels in templates if abs(f["source_ms"] - stamp) <= NEARBY_MS]
        if nearby:
            observed = strokes(f["path"])
            if any(same_tip(ref, observed) for ref in nearby):
                result.add(f["id"])
    return result
