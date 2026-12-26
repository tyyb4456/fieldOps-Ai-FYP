"""What the search must reach. Written down on 2026-12-25, before the first run (ADR 0014).

The question set is in ``questions.json``: the 49 questions of Spike B ("old"), new English ones,
and 15 questions in Urdu and the same 15 in Roman Urdu. Settings may be tuned on the old ones only.
"""

from dataclasses import dataclass


@dataclass(frozen=True, slots=True, kw_only=True)
class Target:
    name: str
    at_least: float | None = None
    at_most: float | None = None
    # Measured and shown, but nothing is decided by it.
    only_a_goal: bool = False

    def met(self, value: float) -> bool:
        return (self.at_least is None or value >= self.at_least) and (
            self.at_most is None or value <= self.at_most
        )


TARGETS = (
    Target(name="exact_old", at_least=1.0),
    Target(name="exact_new", at_least=0.95),
    Target(name="recall_old", at_least=0.85),
    Target(name="recall_new", at_least=0.80),
    Target(name="mrr_old", at_least=0.65),
    Target(name="mrr_new", at_least=0.65),
    # As the agent searches: in English, whatever language the person writes.
    Target(name="recall_searched_as", at_least=0.80),
    Target(name="recall_urdu", at_least=0.60, only_a_goal=True),
    Target(name="recall_roman_urdu", at_least=0.60, only_a_goal=True),
    # Nothing found, or a warning that an identifier is in no document.
    Target(name="no_answer", at_least=0.90),
    Target(name="wrongly_empty", at_most=0.05),
    Target(name="other_organization", at_most=0.0),
)

# For Part F, written down on 2026-12-26 with ``fresh_questions.json`` and before the first run.
# Every question goes through the search service of the app (``built.py``).
FRESH_TARGETS = (
    Target(name="exact", at_least=0.95),
    Target(name="ordinary", at_least=0.80),
    Target(name="mrr", at_least=0.65),
    # In English, as an assistant would search for a question in Urdu or in Roman Urdu.
    Target(name="searched_as", at_least=0.80),
    # Nothing found, or a warning that a code is in no document.
    Target(name="no_answer", at_least=0.90),
    Target(name="wrongly_empty", at_most=0.05),
    # The question is about another machine than the job: its manual is found and named as such,
    # and no result has a wrong label.
    Target(name="other_model_found", at_least=0.80),
    Target(name="wrong_labels", at_most=0.0),
    Target(name="other_organization", at_most=0.0),
    Target(name="urdu", at_least=0.60, only_a_goal=True),
    Target(name="roman_urdu", at_least=0.60, only_a_goal=True),
)

# For the limit of 0.69, written down with ``second_questions.json`` and before its first run. The
# passages were drawn at random. "ordinary" is not expected to be met: no limit reached it before.
SECOND_TARGETS = (
    Target(name="ordinary", at_least=0.80),
    Target(name="no_answer", at_least=0.90),
    Target(name="wrongly_empty", at_most=0.05),
    Target(name="other_organization", at_most=0.0),
)
