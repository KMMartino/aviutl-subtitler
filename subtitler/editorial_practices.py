"""Compact research-derived policy for factual story and narration synthesis."""

from __future__ import annotations


EDITORIAL_PRACTICES_POLICY = """Viewing contract
- Classify the project as discovery_first_look, constraint_challenge, gameplay_continuous, or narration_led_retrospective.
- Choose narrated_setup, cold_open, or gameplay_first deliberately. Later narration should honor the opening's production contract or enter at a clearly signaled structural change.
- Use the user's objective, title familiarity, series context, and run type as evidence. No single reference determines every project.

Narration test
- Narration earns its place by closing a viewer knowledge gap that retained source audio and footage cannot close cleanly.
- Valid jobs include opaque mechanics or consequences, route/session bridges, retry compression, lore synthesis, boss context, factual callbacks, content mediation, provenance disclosure, and outcome context.
- Use source audio for discovery, surprise, uncertainty, humor, pressure, and payoff. Narration supplies retrospective structure rather than describing visible actions.
- Preserve knowledge-state honesty. State guide use, later discoveries, resets, changed sessions, external footage, and unresolved outcomes directly.

Narration passage
- Write one cohesive brief per continuous explanatory idea.
- Identify the knowledge gap, specific factual talking points, and evidence-bearing visuals.
- Use the rhythm: source discovery or setup -> concise retrospective explanation -> source reaction or payoff.
- End where source audio can carry the event itself. Adjacent briefs serving one explanation should become one passage.

Evidence
- Treat the transcript as the spoken backbone and visual state as the scene backbone.
- Track discoveries, decisions, changed plans, failures, retries, state changes, lore, and outcomes across every source.
- Build long-horizon threads only from concrete contributing anchors. Present uncertainty when evidence conflicts.
"""


NARRATION_SELECTION_POLICY = (
    "Choose retain/remove/narrate before writing a factual narration reference. "
    "A factual event list proves what happened, not that it deserves narration. "
    "Narration must carry viewer-relevant consequence, discovery, setup, plan or causal connection "
    "that should survive removing the long original process. If the passage only lists options "
    "examined or actions not taken and nothing important needs to carry forward, prefer removal "
    "over explaining inactivity. A decision not to act can still matter when its reason or later "
    "consequence is material; do not require a purchase or success for every worthwhile narration. "
    "Consider a simple cut and original commentary before adding narration. "
)
