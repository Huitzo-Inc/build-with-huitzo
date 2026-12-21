"""
Module: rule_engine_basics.commands.run_rule
Description: The control unit. Validates a rule, then runs its steps by dispatching the
            instruction commands one at a time. It never changes: new checks are new
            rules, new capabilities are new instructions.
"""

from __future__ import annotations

from huitzo_sdk import Context, command

from rule_engine_basics.engine import preflight, refused, run_steps
from rule_engine_basics.models import RuleReport, RunRuleArgs


@command("run-rule", namespace="reef", timeout=120)
async def run_rule(args: RunRuleArgs, ctx: Context) -> RuleReport:
    """Run a rule against a batch of documents, dispatching each step by name."""
    problems = preflight(args.rule, args.documents)
    if problems:
        return refused(args.rule, "commands", problems)
    report = await run_steps(args.rule, args.documents, ctx.commands.execute)
    ctx.log.info(f"run-rule: rule={report.rule_id} passed={report.passed} steps={len(report.steps)}")
    return report
