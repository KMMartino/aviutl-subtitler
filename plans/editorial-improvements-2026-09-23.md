# Bounded editorial improvements after the GPT-6 baseline

This is a proposal, not authorization for more paid runs. The current comparison changes editorial model assignments only. Its measured results belong in `testing-grounds/2026-09-23-model-comparison`; no improvement below should be credited to GPT-6 until inspected.

## What the historical experiments change

The repository already contains semantic passages, source-addressable evidence, comparisons between repeated attempts, dependencies, speech-safe boundaries, targeted frame retrieval, retained-sequence tracking and join review. Re-adding these under new names would not address the failures. Crucially, several belong to the **dormant adaptive cutter**, not the current production execution path. The current hosted path collects facts, makes activity recommendations and subtitle/narration suggestions, and emits deterministic voice-gap cuts. `plan_actions` does not call `run_adaptive_cutting`, even with an adaptive setting. The model-only comparison leaves that wiring unchanged.

Locations 1, 3, 4, 6 and 7 can improve current evidence or recommendations. Locations 2 and 5 can additionally reconnect source inspection and executable adaptive selection; location 8 applies once that path is restored. Reconnecting it is a separate, explicit experiment, never a hidden change to the baseline. Reuse its existing contracts and tests rather than treating the older findings as proof of current active behavior.

The [September 9 completed loops](experiment-findings/documents/86edcbc32019bd31-final-review.md) demonstrated that meaningful passage packing and targeted evidence can change useful decisions. More compression did not establish better entertainment. The [later semantic review](experiment-findings/documents/993b9b8e15c5ba43-review-findings.json) identifies the remaining causal problem: preserving a meaningful state or an overly broad utterance often preserves its entire duration. One localized uncertainty restored 90.440 seconds. Exact token coverage does not establish meaningful segmentation or accurate acoustics.

The [earlier adaptive review](experiment-findings/documents/1e240d1082a121e5-review.md) found a lost joke, combat described as a menu, and frozen gameplay obscured by moving facecam. Regional motion and timestamped interior evidence helped. Those mechanisms should survive the model migration.

The [September 17 B-roll comparison](experiment-findings/documents/9b67bfdd44737ddf-comparison.md) also matters: a converter discarded a valid label-only section, creating a gap the model had not created. The [repeated uncached comparison](experiment-findings/documents/693ea609e92f599a-comparison.md) reversed the first sample's apparent Luna latency disadvantage. This is evidence for testing downstream interpretation and measuring repeated latency, not proof of gameplay editing quality. Cache-write premiums were missing from that older application's cost total; audit raw usage where available.

## Fixed scope: eight change locations

The corrected GPT-6 baseline is now complete. It preserves all 152 raw visual observations versus the control's 134; both produce 23 activity recommendations. Recorded full-run cost is $0.9501271 versus $1.0593938 (10.3% lower), including the same $0.2298966 of upstream transcription reused by the candidate. This is a ledger comparison, not an invoice; preserved cache details expose additional adjustments. New Sol produces 21 shorten/2 retain recommendations versus 18 shorten/4 retain/1 inspect, 163 versus 152 subtitle units, and three versus one narration suggestions. These are behavioral differences, not automatic quality gains. The same 77 deterministic silence markers remain, with the same unresolved 57 aligned-token overlap flags.

The ending is preserved in the corrected recommendations, while raw visual descriptions still misread Japanese names and an HP value. Restart guidance is less specific about the 120%→100% change than the control. Many recommendations describe uncertainty without selecting `inspect`. These valid model behaviors motivate factual reinspection, better evidence transfer, and calibrated abstention. See the comparison's `qualitative-review.md` and `audit.json` for the evidence and limitations.

The initial GPT-6 attempt is invalid as a comparison because a system bug corrupted its handoff. It still supplies diagnostic evidence: GPT-6 Luna returned 141 raw visual ranges, but only 133 survived conversion. Three windows exceeded the requested cap; the existing `ranges = ranges[:range_limit]` discarded eight tail ranges. In the final window, 34 became 29 and the last retained battle description was stretched through the remaining ending. The old control's 134 ranges were all within the caps. This is a new-model contract violation interacting with an existing lossy converter, not proof that the model never observed the ending. Separately, new Luna misread the visible ロングソード acquisition as ロードゲート in the raw response, so restoring the discarded data would not fix every factual error. Evidence: `testing-grounds/2026-09-23-model-comparison/range-truncation-audit.json` and reconstructed final-window frames 165–170.

That invalid run's activity grouping produced 11 recommendations versus the control's 23; all 11 recommend shortening. New Sol's ending recommendation nevertheless preserves the commander defeat based on speech and explicitly says the visual state record only shows the enemy reappearing. That is useful acknowledgement of a real evidence gap, not a repair to the missing visual observations. Fewer recommendation calls reduce cost but also change granularity, so lower total cost cannot be attributed to token rates alone.

### 1. Evidence collection

Location: visual learning and adaptive passage collection, including region-specific motion and acoustic cues.

Try: new Luna first; Qwen as an alternative collector or narrowly invoked audiovisual observer. Supply synchronized gameplay and facecam with explicit roles. Preserve observed events, reactions, state changes and uncertainty separately from inferred meaning. Treat non-speech reaction understanding as a distinct hypothesis.

Possible benefit: fewer false descriptions and more short events/reactions available to the editor. A smarter downstream model cannot recover evidence that was omitted here.

Test: freeze a representative set of source windows and annotate visible events, reactions and brief transitions. Compare event recall, false claims, timestamp error, Japanese text accuracy, latency and measured cost. Inspect regions separately; a static menu is not automatically a recording freeze. Keep downstream decisions out of this first test.

Preservation requirement for future tests: keep the actual submitted frame files or request image bytes with timestamp/hash manifests. The current production collector deletes temporary samples. The control and invalid attempt have deterministic offline reconstructions; the corrective run also captures all 972 actual input frames before the provider reads them. Their timestamps and hashes match the reconstruction. This verifies the corrective inputs but cannot retrospectively certify deleted control request-image bytes. Full provider input capture belongs to this collection boundary, not a separate ninth experiment category.

Earliest boundary: `visual_learning`, unless the experiment changes only the collector inside `action_planning`.

### 2. Media sampling and focused reinspection

Location: frame/clip selection, timestamp labels and media supplied for a specific uncertain question.

Try: compare current sampling against motion/scene-change bursts and bounded reinspection. For the same difficult decision, compare Luna summaries alone, summaries plus actual frames to Luna/Sol, and summaries plus the relevant audiovisual excerpt to Qwen. Use the same temporal coverage first, then separately test a changed sampling policy.

Possible benefit: recover context lost in textual summaries without paying to reprocess the entire video at every stage. Qwen's potential advantage is joint audiovisual context, not an assumption that video input sees every frame or understands taste.

Test: known brief events and decisions where the summary conflicts with source footage. Measure corrected and newly introduced mistakes, inspected seconds/frames, extra cost and elapsed time. Fixed-rate frames remain a valid control; raw-frame access alone is not a reason to prefer Qwen.

Earliest boundary: whichever stage first consumes the changed media. Keep question-directed reinspection inside `action_planning` when upstream collection remains fixed.

### 3. Evidence representation and decision granularity

Location: collection-to-planner handoff, meaningful states, semantic utterances and candidate boundary construction.

Try: distinguish an event's occurrence from the time needed to communicate it. Subdivide routine dwell time from setup, change, payoff and reaction. Preserve evidence IDs and provenance through compression. Let new Luna propose finer coherent units; let Sol handle ambiguous dependencies. Jev can evaluate supplied units, but cannot rescue boundaries it never receives.

Immediate prerequisite: validate returned range counts and index coverage before conversion. Never silently discard the tail and extend the preceding description to fabricate coverage. Test a bounded schema, explicit overflow handling, or deterministic lossless grouping of saved observations; compare them offline against the same saved responses before paying for another model run. Retain the raw observations even if a planner receives a compressed view.

Possible benefit: preserve a purchase, discovery or technical-failure explanation without preserving the entire menu or frozen interval. This directly targets the strongest archived failure.

Test: freeze the transcript and observations; manually label a small set of meaningful units and optional dwell spans. Measure dependency preservation, boundary validity, unnecessary retained duration, and recovery of details after handoff. Replay through the converter to distinguish model omissions from parser losses. Reject gains obtained by clipping words, reactions or necessary context.

Earliest boundary: `semantic_spans` for upstream meaning changes; `action_planning` for adaptive-only state/utterance changes.

### 4. Broad editorial direction and comparison across scenes

Location: activity-level priorities, attempt comparisons and desired local treatments.

Try: new Sol with the existing brief and complete evidence index before changing prompts. Then test explicit comparison of learning, progress, distinct reactions and repetition, with reasoned references back to specific evidence. Broad planning may still use Luna summaries; local implementation can inspect raw media selectively.

Possible benefit: better choice of which attempt or explanation represents the story, rather than many locally plausible choices that retain everything.

Test: hold collection and candidate units fixed. Compare passage treatments and justified dependencies against a small human-reviewed preference set. Evaluate the assembled sequence, not just each rationale. Count lost setup/payoff, redundant repeats and distinct reactions retained. Report taste disagreements separately from factual errors.

Earliest boundary: `global_reconciliation` if the responsibility lives there; in the current adaptive workflow, its internal comparative director is inside `action_planning`. Follow the actual code boundary.

### 5. Local keep, shorten and remove decisions

Location: selecting source intervals and realizing the broad treatment as executable cuts.

Current availability: this automatic selection path is dormant. First make a separate, reviewable decision to reconnect it behind an explicit experimental mode; preserve today's human recommendations as the control. Its first test must be an offline replay/integrity check of existing contracts before commissioning new decisions.

Try: new Luna versus Sol on identical candidate units before adding a new architecture. Require evidence for preservation and removal, plus the minimum sufficient representative interval where appropriate. Keep authoritative speech and dependency checks. Explore Jev as the next location's scoring component, not as an unchecked cutter.

Possible benefit: less all-or-nothing retention, with fewer expensive calls for routine cases.

Test: label candidate units for keep/remove/shorten and acceptable boundary ranges. Measure harmful removal, missed removable material, feasible cut yield, reversals by later review and actual per-decision cost. Analyze proposed, rejected and exported cuts separately. More exported cuts alone is not success.

Earliest boundary: `action_planning`.

### 6. Jev decomposition, calibration and aggregation

Location: a bounded decision/scoring layer over existing evidence and candidates.

Try: turn one complex editorial judgment into a small fixed set of answerable questions: new state or information, necessary setup, payoff support, repeated content, distinctive reaction, alternative coverage and evidence insufficiency. Keep relevance-to-brief separate from factual certainty and omission risk. Retain evidence IDs beside scores. Permit abstention and Sol escalation.

Possible benefit: cheaper, inspectable selection rules and better discrimination between truly optional material and uncertain observations. The user's “ten cheap decisions” hypothesis is testable, but ten correlated or badly posed answers do not equal one stronger judgment.

Test: same frozen units and independently reviewed labels; compare one Luna judgment, one Sol judgment and a bounded Jev question bundle at matched quality or total cost. Calibrate thresholds on one subset and evaluate a held-out subset. Report false-removal rate, recall of necessary units, calibration/reliability, abstention/escalation, total prompt repetition, token cost and end-to-end latency. Do not multiply probabilities or treat model scores as calibrated probabilities without evidence. Japanese questions and evidence require their own checks.

Reject: unlimited micro-question trees, one universal confidence score, or deleting a scene because a single relevance score is low. A joke can be highly valuable without advancing game progress.

Earliest boundary: `action_planning`, unless scores are made part of an upstream stored evidence contract.

### 7. Context retrieval and escalation

Location: persistent game/project knowledge, evidence index, source retrieval and expensive-model routing.

Try: reuse existing stores and add retrieval by event, dependency and unresolved question. Fetch source-backed details when summaries are inadequate. Consider Qwen reinspection or an audiovisual memory workflow only after a simpler evidence index fails on demonstrated cases. Use new Luna for routine indexing and Sol for consequential unresolved decisions; Jev could triage uncertainty after calibration.

Possible benefit: preserve long-range context without repeatedly sending the full recording or growing summaries until earlier details disappear.

Test: hide selected setup/payoff dependencies across distant windows; measure retrieval recall, wrong-game contamination, unsupported memories, corrected decisions, calls avoided and total cost. Compare memory against the same source-backed retrieval baseline. Store provenance and uncertainty; do not promote speculation into durable fact.

Earliest boundary: `visual_learning` for learned knowledge changes, otherwise the first stage whose retrieved context changes.

### 8. Final joins, assembly review and targeted restoration

Location: the existing review of proposed removals and the final retained sequence.

Current availability: adaptive join review is also dormant; evaluate this only after location 5 is intentionally restored. The current model-only runs cannot establish whether GPT-6 reduces adaptive over-restoration.

Try: localize why a join is unsafe and send the smallest affected region back to the upstream selector, with its evidence and allowed boundaries. Restore the necessary setup/reaction rather than a whole long candidate when finer units already exist. Sol can review uncertain joins; Qwen can inspect audiovisual continuity; Jev may triage clearly safe cases after validation.

Possible benefit: retain existing integrity protection while reducing over-restoration and contextless fragments. Fix bad candidate boundaries at location 3 before trying to outsmart them here.

Test: replay frozen candidate cuts and inspect before/interior/after plus actual retained neighbors. Measure harmful joins, protected content lost, unnecessary seconds restored, fragments left, review cost and manual-review burden. Render/listen to the actual joined footage. A schema-valid plan and complete token partition cannot certify acoustic continuity.

Earliest boundary: `action_planning`. Keep deterministic layer, coverage, encoding and reference checks independent of model confidence.

## Suggested sequence after the current comparison

1. Baseline established: the user-authorized fix preserves all returned valid ranges; offline replay recovered all eight and left the old control unchanged. The fresh corrective run passed range-preservation and artifact-integrity checks. Keep its OCR, specificity and uncertainty-handling errors as valid model evidence. Add no model until there is a named failure it might address.
2. Then test location 3 on frozen evidence: meaningful subdivision and minimum sufficient retention. If executable automatic editing is the next product goal, separately reconnect location 5 and replay its integrity checks; then test location 8 only on the cuts affected by that change.
3. If collection is factually wrong or misses reactions, test locations 1–2 on those windows. Include new Luna plus raw frames as a cheaper control for Qwen.
4. Test Jev at location 6 on the resulting stable candidates and independently labeled decisions. A shadow scorer can be evaluated without changing exported cuts.
5. Revisit location 4 if local choices are valid but the assembled sequence is weak. Revisit location 7 only when distant-context failures are demonstrated.

Every experiment changes one responsibility, preserves its inputs and raw outputs, and ends with a pass/fail decision against a stated defect. Separate measured improvements, regressions and lateral changes. No broad factorial sweep or further paid call is implied by this list.

## Ideas retained, reconsidered and excluded

- Retained: timestamped frames, region-specific motion, evidence identities, dependency checks, source-time integrity, paired-media roles, retained-sequence review and rejection of redundant narration.
- Reconsidered: cheap models making smaller decisions, summaries plus raw media, and stronger broad planning. Better prices make these worth testing; the current two-arm comparison must establish their new reference point first.
- Deferred: a new Omni memory subsystem, universal Qwen replacement and subjective automated entertainment scoring. Demonstrate a specific missing capability before adding their cost and complexity.
- Excluded from this list: Gemini, transcription/alignment model changes, UI redesign, custom model training, forced compression targets, unrestricted automatic narration, and repeated downstream “repair” that hides upstream bad decisions.
- Historical negative results constrain a technique under its tested inputs and contract. They do not prove a newer model can never work. Conversely, low prices cannot make unsupported evidence or an invalid decision unit correct.

## Capability backlog after the September 26 join experiments

This updates the sequence above; these capabilities remain experimental, not a claim of general editing reliability.

- Implemented at locations 3, 5 and 8: preserve meaning-sized utterances while supplying local acoustic cut handles to selection and marker export; refine a previous edit without replacing successful broad treatments; review only bounded narration-adjacent joins. Existing alignment is reused; no new transcription or alignment model has been promoted.
- Next validation for those capabilities: different recordings, background noise and soft speech. Quiet around a cut is measurable, but neither the current threshold nor a valid cut proves semantic or audiovisual continuity. Include held-out games before generalizing prompt improvements.
- Speech-timing correction: display holds were incorrectly used as spoken evidence, and overlap-only silence trimming could attach a phrase to a neighboring utterance. Editorial evidence and experimental selection now restore timing by exact ordered text association to saved alignment, then use unpadded VAD; review markers leave internal pauses blank. Verify word/audio association separately from quiet cut handles. Reject incomplete or changed text rather than guessing a nearby speech interval; missing VAD support remains an alignment limitation. Review repaired markers before rerunning decisions that consumed the old timing.
- Implemented at locations 3 and 8: opt-in refinement of a saved plan adds finer quiet handles only near retained narration edges, independently protects detected speech, and supplies the actual surviving words with adjacent narration. Remap references without changing footage or broad treatment; reject restoration that silently broadens this local operation. Preserve source-window endpoints as experimental inputs rather than claiming this pass verifies them. This separates join execution from fresh editorial treatment and supports cheap targeted review.
- Remaining location 5 gap: corrected timing alone does not stabilize the amount of material a fresh selection retains. Evaluate broad-treatment consistency separately from join quality. Prefer preserving a reviewed plan during local revisions, and measure whether newly retained material earns its runtime rather than assuming a fresh model answer is an improvement.
- Locations 1–2: targeted frame inspection supplied a corrected name and visible combat evidence in this experiment. Automate uncertainty-triggered transcript/screen reconciliation only with source provenance and explicit conflicts; a guessed term must not silently become durable knowledge. Test correction precision and downstream contamination against the uncorrected baseline.
- Locations 1–2 and 8: collect temporal evidence for music changes, attack onset, retreat/pursuit and unresolved actions. Compare focused audiovisual inspection against current summaries plus frames; isolated frames cannot prove an entire transition. Qwen Omni is a candidate for this named gap, not a default replacement.
- Location 6: once evidence and decision units are stable, shadow-test cheap, narrow judgments about missing referents, setup/payoff and unresolved actions. Jev is a candidate only if calibrated judgments improve retained edits at lower total cost; confidence alone is not validation.
- Locations 4 and 7: test whole-episode coherence and distant dependencies after local joins are reliable. Add retrieval or memory only for demonstrated context failures, and retain user-supplied editing preferences as a possible later input rather than game-specific prompt rules.

Immediate priority: user review of the refined transitions and the separate retention trade-off, followed by cross-recording timing validation and focused missing-event evidence. Preserve fresh-replan treatment differences as experimental evidence; do not hide extra narration behind successful local refinement.
