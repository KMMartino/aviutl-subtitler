"""Read distinct source UI states and consolidated dialogue at native resolution."""

from concurrent.futures import ThreadPoolExecutor
import hashlib
import os
import json
import subprocess
from .preflight import ffmpeg_binary

from PIL import Image

from subtitler.terminology_products import (
    enrich_recognition_terms,
    public_term_candidates,
    recognition_candidates,
    vet_recognition_terms,
    vocabulary_products,
)
from subtitler.editorial_feature_handoff import prepass_record

NATIVE_CROP_VERSION = 2
TEXT_SELECTION_VERSION = 10
VOCABULARY_FOLDER = "vocabulary-v3-mixed-text"
DICTIONARY_SELECTION_VERSION = 4

VETTING_POLICY = """Build a Japanese speech recognition glossary from the complete list of
independently verified visual spellings. Judge whether including each term will materially help
recognition choose the right written form for words the player might actually say.
Keep distinctive proper names, unusual kanji readings, coined names and genuinely specialized
game mechanics likely to be transcribed incorrectly. A UI label, an item name or an ability
category alone is insufficient. Discard transparent ordinary Japanese and predictable labels,
even when they name a specific game action or inventory object (such as ordinary keys, amulets,
healing items, descriptive combat actions, generic materials, commands, and ordinary speaker roles).
Use merge for competing OCR spellings, redundant name forms, kana versions of the same name,
and formatting variants. Choose an attested canonical ID using the visible spellings, distinct source
contexts and supporting quotes, and treat a printed kana gloss such as 漢字【かな】 as the base term
with its printed reading. Do not merge distinct named effects just because they share a base term
or have similar sounds.
Prefer the form the player would actually say. An inventory heading, title, speaker suffix or
form qualifier often wraps the useful name (e.g., Category【Name】 or Name状態). If the attested
short term is the useful spoken form, keep it and merge or discard the longer UI label.
Do not make a qualified form the canonical spelling of a general person name. Preserve useful
base names independently of compounds; keep both when distinct spoken forms need support.
Choose file scope only if the term is plausibly spoken away from its observed source neighborhood,
such as a recurring named character or core game mechanic. Prefer local for one-off encounters,
rare upgrade variants and terms useful mainly around their appearance.
An identified character name observed in widely separated parts of the recording is a strong
file-wide candidate even when rare. Scene locality tells us where the word was seen, not where
the creator may talk about a recurring character.
Return one decision for each candidate ID. For file/local, canonical_id is its own ID. For merge,
canonical_id must point directly to a file/local decision. For discard, canonical_id is empty.
Do not invent spellings or readings."""


def _is_gameplay_frame(frame):
    return frame.get("track", "game") != "facecam" and not str(frame.get("id", "")).startswith("facecam")


def supplemental_text_frames(collector, combined, groups, all_frames):
    """Find useful text outside dialogue independently of the dominant screen role."""
    gameplay_frames = {fid: f for fid, f in all_frames.items() if _is_gameplay_frame(f)}
    rows = [
        dict(frame_id=r["frame_id"], screen_text_ja=r["screen_text_ja"], instant_event_ja=r.get("instant_event_ja", ""))
        for r in combined["observations"]
        if r["dialogue_role"] == "character_subtitle" and r["frame_id"] in gameplay_frames
    ]

    def select(offset):
        batch = rows[offset : offset + 100]
        ids = [r["frame_id"] for r in batch]
        result = collector.query(
            f"{VOCABULARY_FOLDER}/mixed-text-{offset:04}",
            collector.obj(dict(frame_ids=dict(type="array", items=dict(type="string", enum=ids)))),
            "Select observations indicating useful visible terminology outside the character-dialogue area, "
            "including acquisition notices, menus or labels coexisting with dialogue. The dominant dialogue "
            "classification does not imply the rest of the screen contains no text. Select incomplete or "
            "abbreviated names too: native images will establish their spelling. Do not select ordinary "
            "dialogue or its speaker label alone. Return source frame IDs, never inferred terms.\n"
            + json.dumps(batch, ensure_ascii=False),
            [],
        )
        keys = result["frame_ids"]
        if any(key not in ids for key in keys):
            raise ValueError("Supplemental terminology frame is outside its source batch")
        return keys

    with ThreadPoolExecutor(max_workers=collector.run.BUDGET.luna_limit) as pool:
        selections = list(pool.map(select, range(0, len(rows), 100)))
    selected = {}
    for key in (key for keys in selections for key in keys):
        selected[key] = gameplay_frames[key]
        # A dialogue's representative supplies a later/clearer sample when the
        # coarse observation catches only the beginning of a simultaneous popup.
        for group in groups:
            if key in group["evidence_frame_ids"]:
                representative = group["representative_frame_id"]
                if representative in gameplay_frames:
                    selected[representative] = gameplay_frames[representative]
        t = gameplay_frames[key]["source_ms"]
        following = [f for f in gameplay_frames.values() if t + 500 <= f["source_ms"] <= t + 3500]
        if following:
            clearer = min(following, key=lambda f: abs(f["source_ms"] - (t + 1500)))
            selected[clearer["id"]] = clearer
    return sorted(selected.values(), key=lambda frame: frame["source_ms"])


def collect(collector, combined):
    run = collector.run
    output = run.ROOT / "features/prepass.json"
    digest = getattr(run, "CONFIG", {}).get("web_terminology_sha256")
    if output.exists():
        cached = run.load(output)
        if (
            cached.get("vocabulary_version") == 2
            and cached.get("dictionary_selection_version") == DICTIONARY_SELECTION_VERSION
            and cached.get("web_terminology_sha256") == digest
            and cached.get("native_crop_version") == NATIVE_CROP_VERSION
            and cached.get("text_selection_version") == TEXT_SELECTION_VERSION
        ):
            return cached
    guards, all_frames = collector.dialogue_evidence(combined)
    groups = collector.subtitle_groups(guards, all_frames)
    region_path = run.ROOT / "features/subtitle-crop-region.json"
    layout = run.load(region_path) if region_path.exists() else {}
    region = layout.get("content_region", layout.get("region"))
    if region:
        # Layout estimates are measured on thumbnails. Preserve one extra native
        # text-line of headroom for speaker labels above the dialogue body.
        region = (region[0], max(0, region[1] - 0.02), region[2], region[3])
    selected = [(all_frames[g["representative_frame_id"]], "dialogue") for g in groups]
    selected += [(frame, "ui") for frame in supplemental_text_frames(collector, combined, groups, all_frames)]
    lookup = {f["id"]: f for f in combined["frames"] if _is_gameplay_frame(f)}
    # Every observed text change is eligible, rather than one frame per thirty seconds.
    previous = None
    for row in combined["observations"]:
        if row["dialogue_role"] != "ui" or row["frame_id"] not in lookup:
            previous = None
            continue
        state = " ".join(row["screen_text_ja"].split())
        if not state or state != previous:
            selected.append((lookup[row["frame_id"]], "ui"))
        previous = state
    selected = list({(frame["id"], kind): (frame, kind) for frame, kind in selected}.values())
    selected.sort(key=lambda item: (item[0]["source_ms"], item[1]))

    def native(item):
        frame, kind = item
        plan_path = run.ROOT / "recording-overlays/plan.json"
        binding = dict(
            overlay_sha256=hashlib.sha256(plan_path.read_bytes()).hexdigest() if plan_path.exists() else None,
            crop_region=region,
            native_crop_version=NATIVE_CROP_VERSION,
        )
        crop = run.game_crop_filter()
        if crop:
            binding["gameplay_crop"] = crop
        version = hashlib.sha256(json.dumps(binding, sort_keys=True).encode()).hexdigest()[:16]
        target = run.ROOT / "terminology-native" / version / kind / f"{frame['source_ms']:09}.jpg"
        if not target.exists():
            target.parent.mkdir(parents=True, exist_ok=True)
            full = target.with_name(target.stem + "-full.jpg") if kind == "dialogue" and region else target
            with run.IO:
                subprocess.run(
                    [
                        ffmpeg_binary(),
                        "-v",
                        "error",
                        "-nostdin",
                        "-ss",
                        str(frame["source_ms"] / 1000),
                        "-i",
                        str(run.GAME),
                        "-frames:v",
                        "1",
                        *(["-vf", crop] if crop else []),
                        "-q:v",
                        "2",
                        "-y",
                        str(full),
                    ],
                    check=True,
                )
            filtered = run.analysis_image(full, frame["source_ms"])
            if full != target:
                from .subtitle_crop import crop_frame

                crop_frame(filtered, target, region)
            elif filtered != target:
                # Keep a native-size filtered derivative, never rewrite the original video.
                with Image.open(filtered) as image:
                    image.save(target, quality=95)
        with Image.open(target) as image:
            size = list(image.size)
        file_digest = hashlib.sha256(target.read_bytes()).hexdigest()
        return dict(
            frame,
            path=str(target),
            term_origin=kind,
            native_size=size,
            thumbnail_sha256=frame.get("sha256"),
            sha256=file_digest,
            image_sha256=file_digest,
        )

    with ThreadPoolExecutor(max_workers=2) as pool:
        frames = list(pool.map(native, selected))
    # The same timestamp may be selected by both branches; keep image ownership distinct.
    frames = [dict(f, id=f["id"] + "-terms-" + f["term_origin"]) for f in frames]
    run.save(
        run.ROOT / "features/terminology-schedule.json",
        dict(
            source_id=run.SID,
            source_digest=run.STATE["game_fingerprint"]["digest"],
            frames=frames,
            dialogue_groups=len(groups),
            selection="distinct_ui_text_and_consolidated_dialogue_with_mixed_text",
            native_resolution=True,
            text_selection_version=TEXT_SELECTION_VERSION,
        ),
    )

    def inspect(offset):
        batch = frames[offset : offset + 12]
        ids = [f["id"] for f in batch]
        obj = collector.obj
        candidate = obj(
            dict(
                surface=dict(type="string"),
                clarity=dict(type="string", enum=["clear", "uncertain"]),
                category=dict(type="string", enum=["person", "place", "ability", "item", "game_concept", "ordinary"]),
                persistence=dict(type="string", enum=["file", "local"]),
                definition_ja=dict(type="string"),
                definition_quote=dict(type="string"),
                evidence_frame_ids=dict(type="array", minItems=1, items=dict(type="string", enum=ids)),
            )
        )

        def terms():
            return collector.query(
                f"{VOCABULARY_FOLDER}/broad-candidates-v1-{offset:04}",
                obj(dict(candidates=dict(type="array", items=candidate))),
                "Collect a broad candidate inventory from these native text images. Include speaker labels, "
                "proper names inside dialogue, ability/item/place names, mechanics, short UI labels, and "
                "potential variants. Keep borderline short terms for the whole-file vetting pass. Skip prose sentences. "
                "Copy exact visible spelling only; do not infer readings or use outside game knowledge. "
                "Use file persistence for recurring names/abilities/concepts; local for truly situational terms. "
                "A menu term is not inherently local. Add a short Japanese definition ONLY when this image explicitly "
                "explains the term or clearly labels a speaker; provide its exact supporting text in definition_quote. "
                "Otherwise leave both definition fields empty. A speaker label supports identity as a named speaker, "
                "not arbitrary appearance or game lore. Keep evidence specific to the image supporting the spelling.",
                batch,
            )

        def literal():
            return collector.query(
                f"{VOCABULARY_FOLDER}/literal-{offset:04}",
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
                "Independently copy all clearly legible Japanese text, including speaker labels, exactly as printed. "
                "Do not guess characters, paraphrase, correct names from game knowledge or import adjacent images. "
                "Keep frame ownership and order.",
                batch,
            )

        with ThreadPoolExecutor(max_workers=2) as pool:
            a, b = pool.submit(terms), pool.submit(literal)
            return vocabulary_products(
                a.result()["candidates"], b.result()["frames"], batch, source_id=run.SID, broad_collection=True
            )

    with ThreadPoolExecutor(max_workers=run.BUDGET.luna_limit) as pool:
        entries = [e for batch in pool.map(inspect, range(0, len(frames), 12)) for e in batch]
    visual = vet_dictionary(collector, entries)
    if digest:
        path = run.ROOT / "features/web-terminology-input.json"
        if hashlib.sha256(path.read_bytes()).hexdigest() != digest:
            raise ValueError("Pinned public terminology snapshot changed")
        public = public_term_candidates(run.load(path), source_id=run.SID)
        visual = enrich_recognition_terms(visual, public, visual_candidates=entries)
    result = prepass_record(
        run.SID, run.STATE["game_fingerprint"]["digest"], [e for e in visual if e["provenance"] == "machine_collected"]
    )
    result["components"]["terminology"]["public_recognition_terms"] = [
        e for e in visual if e["provenance"] == "public_reference"
    ]
    result.update(
        vocabulary_version=2,
        dictionary_selection_version=DICTIONARY_SELECTION_VERSION,
        web_terminology_sha256=digest,
        text_selection_version=TEXT_SELECTION_VERSION,
        native_crop_version=NATIVE_CROP_VERSION,
        collection_order="whole_file_verified_dictionary_before_transcription",
    )
    run.save(output, result)
    return result


def _text_vocabulary_decisions(run, target, prompt, groups):
    """Select recognition hints through Perplexity with text-only evidence."""
    from subtitler.decisions_inspection import validate_answers
    from subtitler.perplexity_decisions import inspect

    actions = [
        dict(value="discard", description="Exclude this spelling from speech recognition hints."),
        dict(value="file", description="Use this exact spelling throughout the file."),
        dict(value="local", description="Use this exact spelling near its evidence only."),
    ]
    questions = [
        dict(
            type="choice",
            name=key,
            instructions=f"Choose the ASR vocabulary treatment for candidate {key}.",
            choices=actions
            + [
                dict(value=f"merge:{other}", description=f"Merge into the attested headword {rows[0]['term']}.")
                for other, rows in groups.items()
                if other != key
            ],
        )
        for key in groups
    ]
    request = dict(
        model="pplx-decider-v1.2",
        questions=questions,
        input=[
            dict(role="user", content=[dict(type="input_text", text=prompt)]),
        ],
    )
    request_path, response_path = target / "request.json", target / "result.json"
    if response_path.is_file():
        if run.load(request_path) != request:
            raise ValueError("ASR vocabulary decisions belong to a different request")
        response = run.load(response_path)
    else:
        run.save(request_path, request)
        with run.BUDGET.slot("analysis_decisions:pplx-decider-v1.2"):
            response = inspect(request, os.environ["PERPLEXITY_API_KEY"])
        run.save(response_path, response)
    validate_answers(response, questions)
    decisions = {}
    for answer in response["answers"]:
        name = answer["name"]
        action, _, target_id = answer["choice"].partition(":")
        if action in ("local", "file"):
            target_id = name
        decisions[name] = dict(action=action, canonical_id=target_id)
    return dict(decisions=decisions)


def vet_dictionary(collector, entries):
    run = collector.run
    groups = recognition_candidates(entries)
    if groups:
        payload = [
            dict(
                id=key,
                term=rows[0]["term"],
                occurrences=len({r["evidence_scope_ms"][0] for r in rows if "evidence_scope_ms" in r}),
                categories=sorted({r["category"] for r in rows}),
                observed_minutes=sorted({r["evidence_scope_ms"][0] // 60000 for r in rows if "evidence_scope_ms" in r}),
                surfaces=sorted({r.get("observed_surface", r["term"]) for r in rows}),
                example_quotes=sorted(
                    {r["definition_quote"] for r in rows if r.get("definition_quote")},
                    key=lambda quote: (-len(quote), quote),
                )[:2],
            )
            for key, rows in groups.items()
        ]
        prompt = VETTING_POLICY + "\n" + json.dumps(payload, ensure_ascii=False, separators=(",", ":"))
        all_keys = list(groups)
        compact_index = [dict(id=r["id"], term=r["term"]) for r in payload]
        payload_by_id = {r["id"]: r for r in payload}
        for attempt in range(2):
            # Preserve the initial review and key its repair by the actual feedback.
            suffix = str(attempt) if not attempt else hashlib.sha256(prompt.encode()).hexdigest()[:16]
            name = f"{VOCABULARY_FOLDER}/dictionary-vetting-v{DICTIONARY_SELECTION_VERSION}-{suffix}"
            if len(groups) <= 128:
                selection = _text_vocabulary_decisions(run, run.ROOT / "features" / name, prompt, groups)
            else:
                # Chunk large long-stream inventories so each vetting call stays
                # well within schema size and Codex timeout bounds.
                batch_size = 100
                chunks = [all_keys[i : i + batch_size] for i in range(0, len(all_keys), batch_size)]

                def vet_chunk(chunk_pair):
                    chunk_index, chunk_keys = chunk_pair
                    chunk_groups = {k: groups[k] for k in chunk_keys}
                    chunk_payload = [payload_by_id[k] for k in chunk_keys]
                    chunk_prompt = (
                        VETTING_POLICY
                        + "\nVet ONLY the items in target_candidates. You may merge into any canonical_id from all_candidate_ids.\n"
                        + json.dumps(
                            dict(target_candidates=chunk_payload, all_candidate_ids=compact_index),
                            ensure_ascii=False,
                            separators=(",", ":"),
                        )
                    )
                    if attempt:
                        chunk_prompt += "\n" + prompt.split("\nFix this invalid decision set:", 1)[-1]
                    return _text_vocabulary_decisions(
                        run,
                        run.ROOT / "features" / f"{name}-chunk-{chunk_index:03}",
                        chunk_prompt,
                        chunk_groups,
                    )["decisions"]

                with ThreadPoolExecutor(max_workers=min(8, run.BUDGET.luna_limit)) as pool:
                    merged_decisions = {}
                    for part in pool.map(vet_chunk, enumerate(chunks)):
                        merged_decisions.update(part)
                # Resolve cross-chunk merge cycles, chains, and merges-to-discard
                # deterministically before validation.
                normalized = {k: dict(v) for k, v in merged_decisions.items()}
                for key in sorted(normalized):
                    if normalized[key].get("action") != "merge":
                        continue
                    visited = [key]
                    cur = normalized[key].get("canonical_id", "")
                    while cur in normalized and normalized[cur].get("action") == "merge":
                        if cur in visited:
                            cycle = visited[visited.index(cur) :]
                            root_id = min(cycle)
                            normalized[root_id] = dict(action="file", canonical_id=root_id)
                            for member in visited:
                                if member != root_id:
                                    normalized[member] = dict(action="merge", canonical_id=root_id)
                            cur = root_id
                            break
                        visited.append(cur)
                        cur = normalized[cur].get("canonical_id", "")
                    else:
                        if cur not in normalized or normalized[cur].get("action") == "discard":
                            for member in visited:
                                normalized[member] = dict(action="discard", canonical_id="")
                        else:
                            for member in visited:
                                normalized[member] = dict(action="merge", canonical_id=cur)
                selection = dict(decisions=normalized)
            try:
                entries = vet_recognition_terms(groups, selection["decisions"])
                break
            except ValueError as error:
                if attempt:
                    raise
                prompt += (
                    "\nFix this invalid decision set: "
                    + str(error)
                    + "\n"
                    + json.dumps(selection, ensure_ascii=False, separators=(",", ":"))
                )
        run.save(
            run.ROOT / "features/terminology-vetting.json",
            dict(source_id=run.SID, candidates=payload, decisions=selection["decisions"]),
        )
    return entries
