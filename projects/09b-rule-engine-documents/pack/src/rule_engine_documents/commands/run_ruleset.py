"""
Module: rule_engine_documents.commands.run_ruleset
Description: Run a set of saved rules over a folder of documents. The documents are loaded
            once, every rule runs over the same records, and the answer is per-file evidence.
"""

from __future__ import annotations

from typing import Any

from huitzo_sdk import Context, command
from pydantic import BaseModel, Field, ValidationError

from rule_engine_documents.commands.load_documents import LoadDocumentsResult
from rule_engine_documents.commands.rules import bad_id_problem
from rule_engine_documents.engine import refused, run_steps, validate_rule
from rule_engine_documents.evidence import collect
from rule_engine_documents.models import Evidence, Rule, RuleReport, RulesetReport
from rule_engine_documents.references import valid_id
from rule_engine_documents.samples import DEFAULT_PREFIX, prefix_problem, with_prefix
from rule_engine_documents.store import rules_collection


class RunRulesetArgs(BaseModel):
    prefix: str = Field(default=DEFAULT_PREFIX, description="The folder of documents to check.")
    rule_ids: list[str] | None = Field(default=None, description="Saved rules to run. Null runs every saved rule.")


def _empty_report(rule_id: str, problems: list[str]) -> RuleReport:
    return RuleReport(
        rule_id=rule_id, passed=False, engine="commands", steps=[], failing_documents=[], problems=problems
    )


async def _load_rules(ctx: Context, rule_ids: list[str] | None) -> tuple[list[Rule | RuleReport], list[str]]:
    """Saved rules by id. A rule that cannot be read comes back as a failed report, not an error."""
    rules = rules_collection(ctx)
    wanted = list(dict.fromkeys(rule_ids)) if rule_ids is not None else await rules.ids()  # in order, once each
    loaded: list[Rule | RuleReport] = []
    problems: list[str] = []
    for rule_id in wanted:
        if not valid_id(rule_id):
            problems.append(bad_id_problem(rule_id))
            continue
        try:
            rule = await rules.get(rule_id)
        except ValidationError:
            loaded.append(_empty_report(rule_id, ["The saved rule no longer fits the rule format."]))
            continue
        if rule is None:
            problems.append(f"No saved rule '{rule_id}'.")
        else:
            loaded.append(rule)
    return loaded, problems


@command("run-ruleset", namespace="reef", timeout=300, description="Run saved rules over a folder of documents.")
async def run_ruleset(args: RunRulesetArgs, ctx: Context) -> RulesetReport:
    """Load the documents once, run each saved rule over them, and report evidence per file."""
    prefix = with_prefix(args.prefix)

    def refuse(problems: list[str], documents: list[str] | None = None) -> RulesetReport:
        return RulesetReport(
            prefix=prefix, documents=documents or [], passed=False, rules=[], evidence=[], problems=problems
        )

    if (problem := prefix_problem(prefix)) is not None:
        return refuse([problem])
    loaded_rules, problems = await _load_rules(ctx, args.rule_ids)
    if problems:
        return refuse(problems)
    if not loaded_rules:
        return refuse(["There are no saved rules to run. Save one with save-rule first."])

    raw: Any = await ctx.commands.execute("load-documents", {"prefix": prefix})  # once, whatever the rule count
    docs = LoadDocumentsResult.model_validate(raw)
    skipped = [f"{s.path}: {s.problem}" for s in docs.skipped]
    if not docs.records:
        return refuse([f"No usable documents under '{prefix}'.", *skipped], docs.paths)

    reports: list[RuleReport] = []
    evidence: list[Evidence] = []
    for item in loaded_rules:
        if isinstance(item, RuleReport):
            reports.append(item)
            continue
        rule_problems = validate_rule(item)
        if rule_problems:  # saved while valid, stale now (for example an instruction was removed)
            reports.append(refused(item, "commands", [f"Saved rule is no longer valid: {p}" for p in rule_problems]))
            continue
        report = await run_steps(item, docs.records, ctx.commands.execute)
        reports.append(report)
        evidence.extend(collect(item, report, docs.paths))

    problems = [f"{r.rule_id}: {p}" for r in reports for p in r.problems] + skipped
    return RulesetReport(
        prefix=prefix,
        documents=docs.paths,
        passed=all(r.passed for r in reports) and not skipped,
        rules=reports,
        evidence=evidence,
        problems=problems,
    )
