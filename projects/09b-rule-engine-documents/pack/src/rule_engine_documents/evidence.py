"""
Module: rule_engine_documents.evidence
Description: Turn a rule report (indexes) into evidence (files and readable reasons). Pure.
"""

from __future__ import annotations

from typing import Any

from rule_engine_documents.models import Evidence, Rule, RuleReport, Step
from rule_engine_documents.references import parse_reference
from rule_engine_documents.registry import INSTRUCTIONS


def subject_of(rule: Rule, step: Step) -> str:
    """What a step is looking at, in words: the field behind its values, found by walking back."""
    if step.use == "get-field":
        return str(step.with_.get("path", step.id))
    by_id = {s.id: s for s in rule.steps}
    for text in step.input.values():
        ref = parse_reference(text)
        if ref is not None and ref.step in by_id and by_id[ref.step] is not step:
            return subject_of(rule, by_id[ref.step])
    return step.id


def collect(rule: Rule, report: RuleReport, paths: list[str]) -> list[Evidence]:
    """Why each file failed this rule. Nothing for a rule that passed.

    One entry per flagged file: the earliest step that flagged it supplies the reason(s), so
    a missing field is reported once, as missing, and not again as "differs" further down.
    An index with no path is left out, never guessed.
    """
    if report.passed:
        return []
    steps = {s.id: s for s in rule.steps}
    found: list[Evidence] = []
    blamed: dict[str, str] = {}  # path -> the step that blamed it first
    for record in report.steps:
        if not record.ok:
            continue
        step = steps[record.id]
        instruction = INSTRUCTIONS[step.use]
        result: Any = instruction.result_model.model_validate(record.output)
        for index, reason in instruction.explain(result, subject_of(rule, step)):
            if not 0 <= index < len(paths):
                continue
            path = paths[index]
            if blamed.setdefault(path, step.id) == step.id:
                found.append(Evidence(path=path, rule_id=rule.id, step_id=step.id, problem=reason))
    return found
