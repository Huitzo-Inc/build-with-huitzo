"""
Module: rule_engine_governed.audit
Description: Build the audit record of one run from its reports. Pure: no storage, no clock.
            Every fact in the record comes from what actually ran, not from what was requested.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from typing import Any

from rule_engine_governed.composition import RULE_STEP
from rule_engine_governed.models import (
    AuditAI,
    AuditDocument,
    AuditRule,
    AuditRuleUse,
    AuditStep,
    Outcome,
    Rule,
    RuleReport,
    RunRecord,
)
from rule_engine_governed.registry import INSTRUCTIONS
from rule_engine_governed.verify import digest

AI_USES = frozenset(name for name, i in INSTRUCTIONS.items() if i.ai)
LIST_CAP = 200  # longest list kept in a step's recorded output; a longer one is cut and named in `capped`
_DIGEST_KEYS = ("values", "records")  # output lists whose items are document-derived: recorded as digests only


def redact(output: dict[str, Any]) -> tuple[dict[str, Any], list[str]]:
    """The output as the record keeps it: no document text or extracted value, only digests.

    Every item of a `values` or `records` list becomes its sha256 (null stays null). Verdict-relevant
    fields (equal, outliers, missing, unverified, failures) stay as they are. Lists longer than
    LIST_CAP are cut, and the field is named in the second result.
    """
    kept: dict[str, Any] = {}
    capped: list[str] = []
    for key, value in output.items():
        if key in AI_KEYS:
            continue
        if key in _DIGEST_KEYS and isinstance(value, list):
            value = [None if item is None else digest(item) for item in value]
        if isinstance(value, list) and len(value) > LIST_CAP:
            value = value[:LIST_CAP]
            capped.append(key)
        kept[key] = value
    return kept, capped


# Output fields that describe the model call. They are recorded in `ai`, not in `output`.
AI_KEYS = ("model_calls", "profile", "prompt_sha256", "proposals", "proposal_digests", "model_error")


def _ai(record_output: dict[str, Any], fixed: dict[str, Any]) -> AuditAI:
    unverified = set(record_output.get("unverified", []))
    count = len(record_output.get("values", []))
    digests = list(record_output.get("proposal_digests", []))
    verified = [i for i in range(count) if i not in unverified]
    capped = [
        name for name, items in (("proposal_digests", digests), ("verified_indexes", verified)) if len(items) > LIST_CAP
    ]
    return AuditAI(
        entity=str(fixed.get("entity", "")),
        profile=str(record_output.get("profile", "")),
        prompt_sha256=record_output.get("prompt_sha256"),
        proposals=int(record_output.get("proposals", 0)),
        proposal_digests=digests[:LIST_CAP],
        verified_indexes=verified[:LIST_CAP],
        model_error=record_output.get("model_error"),
        capped=capped,
    )


_FAILED = re.compile(r"( failed: \w+): .*", re.DOTALL)


def scrub(problem: str) -> str:
    """A step failure message can echo input values, so keep its type and a digest of the message only."""
    match = _FAILED.search(problem)
    if match is None:
        return problem
    return problem[: match.start()] + f"{match.group(1)} (message sha256 {digest(problem[match.end(1) + 2 :])})"


def _error_output(output: dict[str, Any]) -> dict[str, Any]:
    text = str(output.get("error", ""))
    kind, _, message = text.partition(": ")
    return {"error_type": kind, "error_sha256": digest(message)}


def _walk(
    report: RuleReport,
    known: Mapping[str, Rule],
    steps: list[AuditStep],
    used: list[AuditRuleUse],
    walked: set[str],
) -> None:
    """Add the report's steps once per rule per run: a rule reused in the run is recorded once."""
    rule = known.get(report.rule_id)
    definitions = {s.id: s for s in rule.steps} if rule else {}
    first_time = report.rule_id not in walked
    walked.add(report.rule_id)
    for record in report.steps:
        definition = definitions.get(record.id)
        if definition and definition.use == RULE_STEP:
            fixed: dict[str, Any] = {"rule": definition.rule}
        else:
            fixed = dict(definition.with_) if definition else {}
        if first_time:
            output, capped = redact(record.output) if record.ok else (_error_output(record.output), [])
            steps.append(
                AuditStep(
                    rule_id=report.rule_id,
                    step_id=record.id,
                    use=record.use,
                    ok=record.ok,
                    fixed_parameters=fixed,
                    output=output,
                    capped=capped,
                    model_calls=record.model_calls,
                    ai=_ai(record.output, fixed) if record.ok and record.use in AI_USES else None,
                )
            )
        if record.sub_report is not None:
            sub = record.sub_report
            used.append(AuditRuleUse(rule_id=sub.rule_id, version=sub.version, hash=sub.hash))
            _walk(sub, known, steps, used, walked)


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
    walked: set[str] = set()
    for report in reports:
        used: list[AuditRuleUse] = []
        _walk(report, known, steps, used, walked)
        rules.append(
            AuditRule(
                rule_id=report.rule_id,
                version=report.version,
                hash=report.hash,
                outcome=report.outcome,
                used_rules=list({(u.rule_id, u.version, u.hash): u for u in used}.values()),
                problems=[scrub(p) for p in report.problems],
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
        problems=[scrub(p) for p in problems],
    )
