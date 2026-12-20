"""
Module: rule_engine_governed.outcome
Description: The three-state outcome, decided in ONE place.

            The verdict tree is evaluated in three-valued logic: true, false or UNKNOWN.

              - A leaf is UNKNOWN when the step it reads is AI-tainted: it is an AI instruction,
                or any of its inputs trace back (through normalize-text and the like) to an AI
                instruction's output. A sub-rule's `passed` leaf carries that sub-rule's own
                three-valued result: pass is true, fail is false, needs_review is unknown.
              - all: false if any operand is false, else unknown if any is unknown, else true.
                any: true if any is true, else unknown if any is unknown, else false.
                not: swaps true and false; unknown stays unknown.

            Outcome: true is pass, false is fail, unknown is needs_review. If the run could not
            complete (a step failed, a rule could not run) it is fail.

            Why: a model can always return something that makes a deterministic comparison come
            out equal (a real word every document shares). No check on the model's output can
            close that, so the verdict is never allowed to rest on it alone. A deterministic
            branch can still decide: any(ids-agree, ai-leaf) passes when the ids agree, and
            all(shape-broken, ai-leaf) fails. The plain true/false answer, as if the model were
            right, is reported as `suggested` for the reviewer and is never a result.
"""

from __future__ import annotations

from rule_engine_governed.models import Outcome, Rule
from rule_engine_governed.references import parse_reference
from rule_engine_governed.registry import INSTRUCTIONS
from rule_engine_governed.verdict import references


def decide_outcome(*, complete: bool, verdict: bool | None) -> Outcome:
    if not complete:
        return "fail"
    if verdict is None:
        return "needs_review"
    return "pass" if verdict else "fail"


def ai_tainted_steps(rule: Rule) -> set[str]:
    """Steps whose output derives from an AI instruction, transitively. 'rule' steps are handled separately."""
    tainted: set[str] = set()
    for step in rule.steps:
        instruction = INSTRUCTIONS.get(step.use)
        if instruction is None:
            continue
        derived = any(
            (ref := parse_reference(text)) is not None and not ref.is_documents and ref.step in tainted
            for text in step.input.values()
        )
        if instruction.ai or derived:
            tainted.add(step.id)
    return tainted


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
