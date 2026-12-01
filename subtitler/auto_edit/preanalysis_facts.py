"""Resolve only missing source classifications before editor input projection."""

import hashlib
import json

from .run_full import classify
from subtitler.editorial_preanalysis_facts import source_facts, missing_questions, apply_missing_answers, fact_view
from subtitler.editorial_instruction_applicability import questions as applicability_questions, apply_answers


def prepare(run, packet, base_view, folder, *, expanded_instructions=False):
    facts = source_facts(packet)
    missing = missing_questions(facts)
    questions = missing + (applicability_questions() if expanded_instructions else [])
    if questions:
        frames = sorted(packet["frames"], key=lambda f: f["source_ms"])
        indices = sorted({round(i * (len(frames) - 1) / 7) for i in range(8)}) if frames else []
        selected = [frames[i] for i in indices]
        # Full existing source observations and speech support the coarse scope
        # classification. Eight images are visual samples, never full coverage.
        context = {
            k: packet.get(k, [])
            for k in [
                "source_id",
                "scope_ms",
                "connected_episode_observations",
                "semantic_speech",
                "crossing_transcript_context",
            ]
        }
        context["limitation"] = (
            "Sparse image samples; use mixed_or_uncertain if the full-scope classification is not supported."
        )
        response = classify(
            folder / "missing-classifications",
            selected,
            questions,
            json.dumps(run.model_values(context), ensure_ascii=False, separators=(",", ":")),
            budget=run.BUDGET,
            model="gpt-6-luna",
        )
        if [a["name"] for a in response["answers"]] != [q["name"] for q in questions]:
            raise ValueError("Pre-analysis answer ownership mismatch")
        frame_ids = [f["id"] for f in selected]
        facts = apply_missing_answers(facts, dict(answers=response["answers"][: len(missing)]), frame_ids)
        if expanded_instructions:
            facts = apply_answers(facts, dict(answers=response["answers"][len(missing) :]), frame_ids)
    run.save(
        folder / "facts.json",
        dict(
            facts,
            input_sha256=hashlib.sha256(
                json.dumps(packet, sort_keys=True, ensure_ascii=False).encode("utf8")
            ).hexdigest(),
            missing_question_names=[q["name"] for q in questions],
        ),
    )
    view = fact_view(packet, base_view, facts)
    # Internal compiler input; run.model_values excludes it from editor context.
    # Preserve fallback provenance when shared_story.units was unavailable.
    view["_editor_source_facts"] = facts
    from subtitler.editorial_instruction_selection import select_instructions

    run.save(folder / "instruction-selection.json", select_instructions(packet, facts))
    run.save(folder / "planner-view.json", view)
    return view
