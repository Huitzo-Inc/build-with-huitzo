"""
Module: rule_engine_basics.commands.run_rule_pipeline
Description: The same control unit, compiled onto a runtime pipeline. Only linear rules
            compile; the platform then records every stage. A valid rule that is not
            linear is refused with a pointer to run-rule.
"""

from __future__ import annotations

from typing import Any

from huitzo_sdk import Context, command
from huitzo_sdk.errors import PipelineError
from pydantic import BaseModel

from rule_engine_basics.engine import failing_documents, preflight, refused
from rule_engine_basics.models import Rule, RuleReport, RunRuleArgs, StepRecord
from rule_engine_basics.pipeline_compile import compile_pipeline, linear_problems
from rule_engine_basics.references import parse_reference
from rule_engine_basics.registry import INSTRUCTIONS


def _as_dict(data: Any) -> dict[str, Any]:
    return data.model_dump() if isinstance(data, BaseModel) else dict(data)


def _final_data(result: Any, last: Any) -> tuple[dict[str, Any], list[str]]:
    """The last stage's validated output from a pipeline result, or why there is none."""
    status = result.status.value
    if status != "SUCCESS":
        return {}, [f"The pipeline ended with status {status}."]
    if not result.final_output:
        return {}, ["The pipeline returned no output."]
    try:
        model = INSTRUCTIONS[last.use].result_model.model_validate(_as_dict(result.final_output[-1].data))
    except Exception as exc:  # noqa: BLE001
        return {}, [f"The last stage returned something unexpected: {type(exc).__name__}: {exc}"]
    return model.model_dump(), []


@command("run-rule-pipeline", namespace="reef", timeout=120)
async def run_rule_pipeline(args: RunRuleArgs, ctx: Context) -> RuleReport:
    """Run a linear rule as a runtime pipeline, one recorded stage per step."""
    rule: Rule = args.rule
    problems = preflight(rule, args.documents) or linear_problems(rule)
    if problems:
        return refused(rule, "pipeline", problems)

    compiled = compile_pipeline(rule)
    builder = ctx.pipeline.create(f"rule-{rule.id}", timeout=120)
    for stage in compiled.stages:
        builder.add_stage(stage.command, config=stage.config, name=stage.name)

    last = rule.steps[-1]
    outputs: dict[str, dict[str, Any]] = {}
    try:
        result = await builder.execute(compiled.initial_args(args.documents))
    except PipelineError as exc:
        # The platform raises when a stage fails; the exception carries the stages so far.
        stage_results = list(exc.partial_results)
        out_problems = [f"Stage '{exc.failed_stage_name}' failed: {exc}"]
    else:
        stage_results = list(result.stage_results)
        data, out_problems = _final_data(result, last)
        if data:
            outputs[last.id] = data
        for stage_result in stage_results:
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
            output=outputs.get(sr.stage_name) or ({"error": sr.error} if sr.error else {}),
            duration_ms=round(sr.duration_ms, 2),
        )
        for sr in stage_results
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
