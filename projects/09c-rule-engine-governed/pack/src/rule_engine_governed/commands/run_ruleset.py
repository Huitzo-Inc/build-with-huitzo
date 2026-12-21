"""
Module: rule_engine_governed.commands.run_ruleset
Description: Run a set of saved rules over a folder of documents. The documents are loaded
            once, every rule runs over the same records, and the answer is per-file evidence.
"""

from __future__ import annotations

from typing import Any

from huitzo_sdk import Context, command
from pydantic import BaseModel, Field

from rule_engine_governed import runtime
from rule_engine_governed.audit import build_record
from rule_engine_governed.commands.load_documents import LoadDocumentsResult
from rule_engine_governed.commands.rules import bad_id_problem
from rule_engine_governed.engine import refused, run_steps, validate_rule
from rule_engine_governed.evidence import collect, unique
from rule_engine_governed.models import Evidence, RuleReport, RulesetReport
from rule_engine_governed.outcome import overall_outcome
from rule_engine_governed.references import valid_id
from rule_engine_governed.samples import DEFAULT_PREFIX, prefix_problem, with_prefix
from rule_engine_governed.store import Closure, load_closure, rules_collection, runs_collection


class RunRulesetArgs(BaseModel):
    prefix: str = Field(default=DEFAULT_PREFIX, description="The folder of documents to check.")
    rule_ids: list[str] | None = Field(default=None, description="Saved rules to run. Null runs every saved rule.")


async def _resolve(ctx: Context, rule_ids: list[str] | None) -> tuple[list[str], list[str]]:
    """The valid, de-duplicated ids to run (in order), and the problems for ids that cannot run."""
    wanted = list(dict.fromkeys(rule_ids)) if rule_ids is not None else await rules_collection(ctx).ids()
    problems = [bad_id_problem(r) for r in wanted if not valid_id(r)]
    return [r for r in wanted if valid_id(r)], problems


@command("run-ruleset", namespace="reef", timeout=300, description="Run saved rules over a folder of documents.")
async def run_ruleset(args: RunRulesetArgs, ctx: Context) -> RulesetReport:
    """Load the documents once, run each saved rule over them, report evidence per file, and write the audit record."""
    prefix = with_prefix(args.prefix)

    def refuse(problems: list[str], documents: list[str] | None = None) -> RulesetReport:
        return RulesetReport(
            prefix=prefix,
            documents=documents or [],
            outcome="fail",
            passed=False,
            rules=[],
            evidence=[],
            problems=problems,
        )

    if (problem := prefix_problem(prefix)) is not None:
        return refuse([problem])
    ids, problems = await _resolve(ctx, args.rule_ids)
    if problems:
        return refuse(problems)
    closure = await load_closure(ctx, ids)
    missing = [r for r in ids if r not in closure.rules and r not in closure.unreadable | closure.tampered]
    if missing:
        return refuse([f"No saved rule '{r}'." for r in missing])
    if not ids:
        return refuse(["There are no saved rules to run. Save one with save-rule first."])

    started_at = runtime.now_utc().isoformat()
    raw: Any = await ctx.commands.execute("load-documents", {"prefix": prefix})  # once, whatever the rule count
    docs = LoadDocumentsResult.model_validate(raw)
    skipped = [f"{s.path}: {s.problem}" for s in docs.skipped]
    if not docs.records:
        return refuse([f"No usable documents under '{prefix}'.", *skipped], docs.paths)

    reports, evidence = await _run_all(ids, closure, docs, ctx)
    problems = [f"{r.rule_id}: {p}" for r in reports for p in r.problems] + skipped
    outcome = overall_outcome([r.outcome for r in reports], clean=not skipped)

    run_id = runtime.new_run_id()
    written_id: str | None = run_id
    record = build_record(
        run_id=run_id,
        started_at=started_at,
        prefix=prefix,
        paths=docs.paths,
        digests=docs.digests,
        reports=reports,
        known=closure.rules,
        outcome=outcome,
        problems=problems,
    )
    try:
        await runs_collection(ctx).save(run_id, record)
    except Exception as exc:  # noqa: BLE001 - an unaudited run is never a pass
        written_id = None
        outcome = "fail"
        problems.append(f"The audit record could not be written ({type(exc).__name__}), so this run is not a pass.")
    return RulesetReport(
        run_id=written_id,
        prefix=prefix,
        documents=docs.paths,
        outcome=outcome,
        passed=outcome == "pass",
        rules=reports,
        evidence=evidence,
        problems=problems,
    )


async def _run_all(
    ids: list[str], closure: Closure, docs: LoadDocumentsResult, ctx: Context
) -> tuple[list[RuleReport], list[Evidence]]:
    reports: list[RuleReport] = []
    evidence: list[Evidence] = []
    cache: dict[str, RuleReport] = {}  # one result per rule per run, wherever the rule is used
    for rule_id in ids:
        rule = closure.rules.get(rule_id)
        if rule is None and rule_id in closure.tampered:
            reports.append(
                refused(
                    rule_id, ["The saved rule does not match its recorded hash (changed outside save-rule); not run."]
                )
            )
            continue
        if rule is None:  # stored in a format this pack no longer reads
            reports.append(refused(rule_id, ["The saved rule no longer fits the rule format."]))
            continue
        rule_problems = validate_rule(rule, closure.rules)
        if rule_problems:  # saved while valid, stale now (an instruction or a sub-rule changed)
            reports.append(refused(rule_id, [f"Saved rule is no longer valid: {p}" for p in rule_problems]))
            continue
        report = await run_steps(rule, docs.records, ctx.commands.execute, closure.rules, closure.meta, cache)
        reports.append(report)
        evidence.extend(collect(rule, report, docs.paths, closure.rules))
    return reports, unique(evidence)
