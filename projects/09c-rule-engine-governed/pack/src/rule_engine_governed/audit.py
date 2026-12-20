"""
Module: rule_engine_governed.audit
Description: Build the audit record of one run from its reports. Pure: no storage, no clock.
            Every fact in the record comes from what actually ran, not from what was requested.
"""

from __future__ import annotations

from collections.abc import Mapping

from rule_engine_governed.composition import RULE_STEP
from rule_engine_governed.models import (
    AuditDocument,
    AuditRule,
    AuditRuleUse,
    AuditStep,
    Outcome,
    Rule,
    RuleReport,
    RunRecord,
)


def _walk(report: RuleReport, known: Mapping[str, Rule], steps: list[AuditStep], used: list[AuditRuleUse]) -> None:
    rule = known.get(report.rule_id)
    definitions = {s.id: s for s in rule.steps} if rule else {}
    for record in report.steps:
        definition = definitions.get(record.id)
        fixed = {"rule": definition.rule} if definition and definition.use == RULE_STEP else {}
        if definition and definition.use != RULE_STEP:
            fixed = dict(definition.with_)
        output = {k: v for k, v in record.output.items() if k != "model_calls"}
        steps.append(
            AuditStep(
                rule_id=report.rule_id,
                step_id=record.id,
                use=record.use,
                fixed_parameters=fixed,
                output=output,
                model_calls=record.model_calls,
            )
        )
        if record.sub_report is not None:
            sub = record.sub_report
            used.append(AuditRuleUse(rule_id=sub.rule_id, version=sub.version, hash=sub.hash))
            _walk(sub, known, steps, used)


def build_record(
    *,
    run_id: str,
    started_at: str,
    prefix: str,
    paths: list[str],
    digests: list[str],
    reports: list[RuleReport],
    known: Mapping[str, Rule],
    outcome: Outcome,
    problems: list[str],
) -> RunRecord:
    steps: list[AuditStep] = []
    rules: list[AuditRule] = []
    for report in reports:
        used: list[AuditRuleUse] = []
        _walk(report, known, steps, used)
        rules.append(
            AuditRule(
                rule_id=report.rule_id,
                version=report.version,
                hash=report.hash,
                outcome=report.outcome,
                used_rules=list({(u.rule_id, u.version, u.hash): u for u in used}.values()),
                problems=report.problems,
            )
        )
    calls = sum(s.model_calls for s in steps)
    return RunRecord(
        run_id=run_id,
        started_at=started_at,
        prefix=prefix,
        documents=[AuditDocument(path=p, sha256=d) for p, d in zip(paths, digests, strict=False)],
        rules=rules,
        steps=steps,
        model_called=calls > 0,
        model_calls=calls,
        outcome=outcome,
        problems=problems,
    )
