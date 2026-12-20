"""
Module: rule_engine_basics.commands.run_rule_pipeline
Description: The same control unit, compiled onto a runtime pipeline. Only linear rules
            compile; the platform then records every stage. A valid rule that is not
            linear is refused with a pointer to run-rule.
"""

from __future__ import annotations

from typing import Any

from huitzo_sdk import Context, command
from pydantic import BaseModel

from rule_engine_basics.engine import failing_documents, refused, validate_rule
from rule_engine_basics.models import Rule, RuleReport, RunRuleArgs, StepRecord
from rule_engine_basics.pipeline_compile import compile_pipeline, linear_problems
from rule_engine_basics.references import parse_reference
from rule_engine_basics.registry import INSTRUCTIONS


def _as_dict(data: Any) -> dict[str, Any]:
    return data.model_dump() if isinstance(data, BaseModel) else dict(data)


@command("run-rule-pipeline", namespace="reef", timeout=120)
async def run_rule_pipeline(args: RunRuleArgs, ctx: Context) -> RuleReport:
    """Run a linear rule as a runtime pipeline, one recorded stage per step."""
    rule: Rule = args.rule
    problems = validate_rule(rule) or linear_problems(rule)
    if problems:
        return refused(rule, "pipeline", problems)

    compiled = compile_pipeline(rule)
    builder = ctx.pipeline.create(f"rule-{rule.id}", timeout=120)
    for stage in compiled.stages:
        builder.add_stage(stage.command, config=stage.config, name=stage.name)
    result = await builder.execute(compiled.initial_args(args.documents))

    last = rule.steps[-1]
    outputs: dict[str, dict[str, Any]] = {}
    out_problems: list[str] = []
    if result.status.value == "SUCCESS" and result.final_output:
        try:
            outputs[last.id] = (
                INSTRUCTIONS[last.use].result_model.model_validate(_as_dict(result.final_output[-1].data)).model_dump()
            )
        except Exception as exc:  # noqa: BLE001
            out_problems.append(f"The last stage returned something unexpected: {type(exc).__name__}: {exc}")
    elif result.status.value != "SUCCESS":
        out_problems.append(f"The pipeline ended with status {result.status.value}.")
    for stage_result in result.stage_results:
        if stage_result.status == "failed":
            detail = (stage_result.error or {}).get("message", "no detail")
            out_problems.append(f"Stage '{stage_result.stage_name}' failed: {detail}")

    # The pipeline hands back only the last stage's output; earlier stages keep a record
    # (status, duration) but their data stays inside the pipeline.
    uses = {s.id: s.use for s in rule.steps}
    steps = [
        StepRecord(
            id=sr.stage_name,
            use=uses.get(sr.stage_name, ""),
            ok=sr.status == "success",
            output=outputs.get(sr.stage_name, {}),
            duration_ms=round(sr.duration_ms, 2),
        )
        for sr in result.stage_results
    ]
    verdict = parse_reference(rule.verdict)
    assert verdict is not None and verdict.field is not None
    passed = not out_problems and outputs.get(last.id, {}).get(verdict.field) is True
    return RuleReport(
        rule_id=rule.id,
        passed=passed,
        engine="pipeline",
        steps=steps,
        failing_documents=failing_documents(outputs, rule),
        problems=out_problems,
    )
