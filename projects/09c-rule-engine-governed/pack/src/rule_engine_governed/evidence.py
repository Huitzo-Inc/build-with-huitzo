"""
Module: rule_engine_governed.evidence
Description: Turn a rule report (indexes) into evidence (files and readable reasons). Pure.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from rule_engine_governed.composition import RULE_STEP
from rule_engine_governed.models import Evidence, Rule, RuleReport, Step
from rule_engine_governed.outcome import ai_tainted_steps, verdict_dependencies
from rule_engine_governed.references import parse_reference
from rule_engine_governed.registry import INSTRUCTIONS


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


AI_PREFIX = "AI suggestion: "


def collect(
    rule: Rule, report: RuleReport, paths: list[str], known: Mapping[str, Rule] | None = None
) -> list[Evidence]:
    """Why each file failed (or needs a person for) this rule. Nothing for a rule that passed.

    One entry per flagged file: the earliest step that flagged it supplies the reason(s), so
    a missing field is reported once, as missing, and not again as "differs" further down.
    A 'rule' step contributes the evidence of the rule it ran, marked with `via` (the parent).
    A finding derived from an AI step reads as a suggestion. An index with no path is left
    out, never guessed.
    """
    if report.outcome == "pass":
        return []
    found: list[Evidence] = []
    _collect(rule, report, paths, known or {}, found, {}, via=None)
    return found


def _collect(
    rule: Rule,
    report: RuleReport,
    paths: list[str],
    known: Mapping[str, Rule],
    found: list[Evidence],
    blamed: dict[str, str],
    via: str | None,
) -> None:
    steps = {s.id: s for s in rule.steps}
    needed = verdict_dependencies(rule)
    tainted = ai_tainted_steps(rule)
    for record in report.steps:
        if not record.ok:
            continue
        step = steps[record.id]
        if step.use == RULE_STEP:
            sub = known.get(step.rule or "")
            if sub is not None and record.sub_report is not None and record.sub_report.outcome != "pass":
                _collect(sub, record.sub_report, paths, known, found, blamed, via=rule.id)
            continue
        instruction = INSTRUCTIONS[step.use]
        result: Any = instruction.result_model.model_validate(record.output)
        if instruction.unverified(result) and step.id not in needed:
            continue  # an unchecked value the verdict never reads is not why this rule failed
        suggestion = step.id in tainted and not instruction.ai
        for index, reason in instruction.explain(result, subject_of(rule, step)):
            if not 0 <= index < len(paths):
                continue
            path = paths[index]
            if blamed.setdefault(path, f"{rule.id}/{step.id}") == f"{rule.id}/{step.id}":
                problem = AI_PREFIX + reason if suggestion else reason
                found.append(Evidence(path=path, rule_id=rule.id, step_id=step.id, problem=problem, via=via))


def unique(evidence: list[Evidence]) -> list[Evidence]:
    """One line per (rule, file, problem). A finding that also came from the rule run directly has no `via`."""
    first: dict[tuple[str, str, str], Evidence] = {}
    for item in evidence:
        key = (item.rule_id, item.path, item.problem)
        if key not in first:
            first[key] = item
        elif item.via is None and first[key].via is not None:
            first[key] = first[key].model_copy(update={"via": None})
    return list(first.values())
