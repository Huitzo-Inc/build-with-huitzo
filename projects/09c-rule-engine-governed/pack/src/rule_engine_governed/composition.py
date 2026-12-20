"""
Module: rule_engine_governed.composition
Description: Rules built from rules. A step `{"use": "rule", "rule": "<id>"}` runs another saved
            rule over the same documents. This module is the pure part: which rules a rule uses,
            and whether the nesting is acyclic and shallow enough. Pure: no storage.
"""

from __future__ import annotations

from collections.abc import Mapping

from rule_engine_governed.models import Rule

RULE_STEP = "rule"
MAX_RULE_DEPTH = 3
# What a 'rule' step exposes to references.
RULE_STEP_FIELDS = ("passed", "needs_review")


def used_rule_ids(rule: Rule) -> list[str]:
    """The ids of the saved rules this rule runs as steps, in step order, without repeats."""
    ids = [s.rule for s in rule.steps if s.use == RULE_STEP and s.rule]
    return list(dict.fromkeys(ids))


def composition_problems(rule: Rule, known: Mapping[str, Rule]) -> list[str]:
    """Cycles and nesting depth. A missing rule is reported by the step check, not here.

    `known` holds the saved rules reachable from `rule`; the rule being checked always wins over
    a saved rule with the same id, so saving a change that closes a loop is caught.
    """
    catalogue = {**known, rule.id: rule}
    problems: list[str] = []

    def walk(current_id: str, path: list[str]) -> int:
        """Depth below current_id (0 for a rule with no sub-rules). Reports a cycle once."""
        current = catalogue.get(current_id)
        if current is None:
            return 0
        deepest = 0
        for sub_id in used_rule_ids(current):
            if sub_id in path:
                loop = " -> ".join([*path[path.index(sub_id) :], sub_id])
                message = f"Rules form a loop: {loop}."
                if message not in problems:
                    problems.append(message)
                continue
            deepest = max(deepest, 1 + walk(sub_id, [*path, sub_id]))
        return deepest

    levels = walk(rule.id, [rule.id])
    if levels > MAX_RULE_DEPTH:
        problems.append(f"Rules are nested {levels} deep; the limit is {MAX_RULE_DEPTH}.")
    return problems
