"""Test helpers: run one rule through the engine, the way run-ruleset runs each rule."""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel

from rule_engine_documents.engine import preflight, refused, run_steps
from rule_engine_documents.models import Rule, RuleReport


class RunRuleArgs(BaseModel):
    rule: Rule
    documents: list[dict[str, Any]]


async def run_rule(args: RunRuleArgs, ctx: Any) -> RuleReport:
    problems = preflight(args.rule, args.documents)
    if problems:
        return refused(args.rule, "commands", problems)
    return await run_steps(args.rule, args.documents, ctx.commands.execute)
