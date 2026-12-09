"""One planner contract and one coherent editorial brief, without incident addenda."""

from .editorial_completion import VIEWER_COMPLETION_POLICY

BRIEF_MARKER = "Editorial selection brief v3."

PLANNER_CONTRACT = """Plan the assigned source passage using the supplied strict schema and boundary IDs.
Partition its complete scope, ordered and gap-free, into keep/remove/narrate. Ownership boundaries
are not mandatory retained footage; other owners' material is context, not local edit authority.
Use Japanese editor-facing reasons. Never invent words, identity, victory, purchase or unseen actions.
Section evidence_ids must overlap that section's half-open [start_ms,end_ms) source interval;
a frame exactly at end_ms belongs to the following section. Context outside the section may
explain a choice in prose but cannot be cited as evidence owned by that section.
speech_context.records, when present, contains each approximate transcript passage once; speech_context.roles
identifies local, neighboring and crossing IDs; speech_thoughts links those same IDs. protected_audio
is local native voice; context_voice_owners adds other native records. Approximate passages convey meaning;
protected_audio gives native voice intervals, and voice_cut_envelopes add safety margins, not new speech.
Preserve complete selected words/sounds and supplied dialogue/transition guards. A broad semantic
envelope is not continuous speech. Use the strongest supported reading for editorial judgment; request
bounded evidence when a missing fact could materially change the choice. Missing inspection is not proof nothing happened.

Evidence IDs retain their supplied types. In unit_ledger:
- native_frame references claim retained visuals (including visuals under narration);
- approximate_transcript/exact_words claim original speech and require the whole cited interval under keep;
- narrated_meaning preserves meaning through factual narration references;
- keep_setup_and_outcome requires EVERY cited setup and outcome interval to be fully retained;
- unresolved_uncut requires uninterrupted retention across the cited span (no omission inside it);
- outcome_only cannot retain its cited setup.
Factual narration anchors must be affirmative observed visual facts. Keep/remove sections have no
narration purpose or facts; narrate has one concise purpose and factual references (reference footage
length is not final narration length).
Select a continuous source range for each narrated beat. Include useful lead-in before its first
illustration and usable tail after its last illustration so the editor can trim against the recorded
narration. Keep intervening footage within the narrated beat, including between separated visual
highlights. Use facts to identify the strongest material inside the range. Omit unrelated footage
outside the narrated beat at the normal legal boundaries.

Every keep after remove needs an entry_context_audit establishing an independently understandable
entry or retained antecedents before dependent words. Choose one honest provisional entry purpose:
- punctual_event: land ~200ms before the actual onset of a strong attention redirect (at most 400ms).
  Passive item notifications, routine movement, or a new backdrop alone do not qualify. Cite event onset, not a precursor.
- essential_establishing: reserve up to 5000ms before the payoff when the viewer needs time to register
  a distinctive detail or concrete causal setup that changes the payoff. Name what cutting closer would lose
  and cite the payoff. Ordinary orientation, idle prompts, or mere object presence do not qualify.
- active_buildup: use only when an opening cue creates a specific felt expectation that the intervening
  footage sustains or intensifies until payoff onset (>=3000ms after entry; no upper limit). Name what
  the viewer is waiting for and cite payoff onset. A quick camera reveal is punctual_event; routine travel
  before a surprise is not buildup.
- motion_continuity: cite the dominant subject in motion at entry (<=400ms) and how its screen-space
  direction carries through from departure. Propose provisional timing when content is right; downstream
  checks certify exact motion.

When neighbor_omissions.right_neighbor_omitted is true, the right edge cuts into omitted footage.
Close on the last completed beat or safe voice tail. Do not leave trailing setup or cursor motion
that depends on the next owner for resolution.
When neighbor_omissions.left_neighbor_omitted is true, the left edge lands after omitted footage.
Make that landing clean and readable, with an entry_context_audit for a leading keep section
unless the owner is a fixed cutscene or deterministic continuous keep_whole plan.

A voice_tail_trims record permits only its listed departure before a separately confirmed incidental sound;
one frame of grid rounding is permitted, not extra padding. Software derives sound IDs; do not generate them.
Use sufficient_context only with missing_context empty; otherwise list a concrete missing fact, bounded
affected span (<=30s), and why it changes the decision. Return the strict schema.
"""

MACRO_RETENTION_RULE = ("If you omit the dispensable beat named in macro_culling.retention_basis_ja "
                        "and only routine combat or traversal surrounds it, mark the whole owner remove.")

EDITORIAL_POLICY = BRIEF_MARKER + "\n" + """Choose the viewer's experience: meaningful action, discovery, progress, tension, personality and
banter can earn time. Silence does not establish low value; routine movement, minor collection, UI
residence and breathing do not earn retention alone. There is no cut quota, narration quota, or target runtime.
Select whether an activity earns screen time before trimming its process. Evaluate neighboring small
units together; a complete minor beat or understandable join does not by itself earn retention.
When introducing a new concept or item, keep the most meaningful core of the creator's reaction and
commentary rather than the whole explanation. Retained reactions, jokes and conclusions need their
actual context. Use the strongest supported interpretation of likely links across actions, visuals,
speech and reactions—even across owners or without an explicit graph edge (read event_context links
with from_id as subject: produces, responds_to, continues, explains; unresolved labels are proposals,
not facts). A retained intention needs enough fulfillment or resolution; an omitted intention creates
no obligation. Do not leave a low-value conclusion as the sole remnant of an unestablished activity.
After an interruption, resumed purposeful action can establish a return without an announcement;
jumping straight to an activity's conclusion may fail even when its sentence is self-contained.
Preserve source speech with its selected visuals; never mute it to remove an inconvenient remark.
Explain consequential choices in existing reasons and episode_choices.

For evidenced retries, use the supplied route: show meaningful new progress and distinct
reactions without repeating the same reveal. When a changed attempt matters, establish the reset through
a concise real cue or unmistakable handoff, rather than showing all loading and restoration. Only substantial pre-/between-run construction uses the long-setup condensation approach; an in-run
equipment screen remains active gameplay. 
Narration must earn its interruption through consequential compression or essential missing context.
Do not narrate routine administration or inactivity. Avoid a narrated introduction immediately
followed by the same original explanation, and consolidate one idea into one cohesive passage.
Distinctive original discovery, humor or performance can earn footage within condensation.
Finish or omit the original thought before narration; establish the returning original referent.

Once a death reaction or a reaction to an already-read tutorial lands, prefer the earliest legal
tail-voice-* departure. Keep later footage for a new outcome, needed demonstration (including
an unread tutorial), a second utterance, or unresolved action.
Choose departures from the last worthwhile retained action, line, reaction or legible result, with
only the hold needed to read it (the next omitted action/line is a latest safe exit, not a reason to
keep intervening traversal). A static reference can appear with its commentary; previous browsing is unnecessary merely to
prove it existed. Judge adjacent material independently: an acknowledgment and clarifying speech may
belong together while preceding footage still needs its own value. A reaction to a mistake, crash or sound must
retain its actual trigger and enough context, or disappear as a coherent unit. Sound classes do not
mandate retention or prove humor. Generic combat barks are optional; necessary story dialogue has its
supplied guard authority. Prior retained exposure and a brief remark can acknowledge a tutorial; avoid
flashing an unacknowledged new display before a cut, and ensure arrivals have prompt activity with
enough follow-through rather than flashing an opening before another skip.

""" + VIEWER_COMPLETION_POLICY + """
Choose endpoints and transitions together. Redirect attention with a strong event or carry it through
with compatible motion. Routine movement may be cut mid-action when it carries no unresolved viewer
expectation, whereas approaching a target, continuing a confrontation, or retaining a physical
pickup/use setup needs a worthwhile resolution or omission before it begins (passive reward notices
do not). Show how a retained combat encounter begins when practical, then compress within it; prefer
impact plus reaction/recovery, a lull, or departure before the next wind-up, without inferring
completion from an audio peak or single pose. Clear scene jumps and compatible motion can use hard
cuts; imperfect same-scene joins may use crossfade handles (fades never repair missing meaning or
empty arrivals).

Select content before exact placement: deterministic arrival-black trimming and automatic source-bound
motion checks handle exact cut placement and small speech-safe timing adjustments downstream. Use
supplied legal boundaries without retaining dispensable footage solely for uncertain placement.
sufficient_context concerns content selection, not motion certification. Routing is fallible; explain
deviations. No game-specific mandates or creative additions.
"""

EDITORIAL_POLICY += "\n" + MACRO_RETENTION_RULE
