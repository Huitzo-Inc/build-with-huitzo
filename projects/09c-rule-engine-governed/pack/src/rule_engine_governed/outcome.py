"""
Module: rule_engine_governed.outcome
Description: The three-state outcome, decided in ONE place.

            A rule's outcome is pass, fail or needs_review:

              1. If the run could not complete (a step failed, a rule could not run): fail.
              2. If any step the verdict depends on, directly or through other steps or sub-rules,
                 holds a value that could not be verified against its source: needs_review.
                 The model could not be trusted either way, so neither pass nor fail is honest,
                 whatever the boolean says.
              3. Otherwise the boolean verdict decides: true is pass, false is fail.

            So a pass needs every extracted value checked against its document and a
            deterministic comparison. The model's text alone can never produce one.
"""

from __future__ import annotations

from rule_engine_governed.models import Outcome, Rule
from rule_engine_governed.references import parse_reference
from rule_engine_governed.verdict import references


def decide_outcome(*, complete: bool, verdict: bool, depends_on_unverified: bool) -> Outcome:
    if not complete:
        return "fail"
    if depends_on_unverified:
        return "needs_review"
    return "pass" if verdict else "fail"


def verdict_dependencies(rule: Rule) -> set[str]:
    """Every step the verdict depends on: the steps it reads, and what those read, and so on."""
    steps = {s.id: s for s in rule.steps}
    needed: set[str] = set()
    pending = [ref.step for text in references(rule.verdict) if (ref := parse_reference(text)) is not None]
    while pending:
        step_id = pending.pop()
        if step_id in needed or step_id not in steps:
            continue
        needed.add(step_id)
        for text in steps[step_id].input.values():
            ref = parse_reference(text)
            if ref is not None and not ref.is_documents:
                pending.append(ref.step)
    return needed


def overall_outcome(outcomes: list[Outcome], *, clean: bool) -> Outcome:
    """The outcome of a whole run: any fail wins, then any needs_review, else pass.

    `clean` is False when something outside the rules went wrong (a file was skipped, the audit
    record could not be written): that is never a pass.
    """
    if not clean or not outcomes or "fail" in outcomes:
        return "fail"
    return "needs_review" if "needs_review" in outcomes else "pass"
