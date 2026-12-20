"""The same rule, compiled onto a runtime pipeline."""

from __future__ import annotations

from dataclasses import replace

from rule_engine_basics.commands.run_rule import run_rule
from rule_engine_basics.commands.run_rule_pipeline import run_rule_pipeline
from rule_engine_basics.models import Rule, RunRuleArgs
from rule_engine_basics.pipeline_compile import StageSpec, compile_pipeline, linear_problems
from rule_engine_basics.registry import INSTRUCTIONS


def _args(rule, documents) -> RunRuleArgs:
    return RunRuleArgs.model_validate({"rule": rule, "documents": documents})


def test_name_match_compiles_to_exactly_these_stages(rules):
    compiled = compile_pipeline(Rule.model_validate(rules.name_match))
    assert compiled.stages == [
        StageSpec(name="names", command="rule-engine-basics:get-field", config={"path": "holder.name"}),
        StageSpec(name="same", command="rule-engine-basics:texts-equal", config={}),
    ]
    assert compiled.document_args == ["records"]
    assert compiled.initial_args([{"a": 1}]) == {"records": [{"a": 1}]}


def test_the_linear_sample_rules_have_no_linearity_problems(rules):
    assert linear_problems(Rule.model_validate(rules.name_match)) == []
    assert linear_problems(Rule.model_validate(rules.shape_check)) == []


def test_the_non_linear_sample_is_named_as_such(rules):
    problems = linear_problems(Rule.model_validate(rules.with_ids))
    assert any("Step 'ids': reads '$documents' again" in p for p in problems)
    assert any("Step 'same'" in p and "directly before it ('ids')" in p for p in problems)
    assert problems[-1].endswith("Use run-rule.")


def test_stages_are_wired_by_key_name_only(rules):
    rule = Rule.model_validate(rules.name_match)
    rule.steps[1].input = {"values": "$names.missing"}
    problems = linear_problems(rule)
    assert any("wired by key name" in p for p in problems)


def test_an_implicit_carry_over_that_run_rule_would_not_do_is_refused(rules):
    # texts-equal gets 'values' from get-field automatically. Not declaring it must not be allowed
    # to compile, because run-rule would then fail that step instead.
    rule = Rule.model_validate(rules.name_match)
    rule.steps[1].input = {}
    assert any("would pass 'names.values' into 'values' on its own" in p for p in linear_problems(rule))


def test_a_verdict_that_is_not_the_last_step_is_refused(rules):
    rule = Rule.model_validate(rules.name_match)
    rule.verdict = "$names.missing"  # list, so this is also non-boolean, but linearity is checked after validity
    assert any("verdict must read the last step" in p for p in linear_problems(rule))


async def test_pipeline_and_commands_give_the_same_verdict_on_linear_rules(ctx, rules, docs):
    for rule in (rules.name_match, rules.shape_check):
        for documents in (docs.match, docs.mismatch):
            by_commands = await run_rule(_args(rule, documents), ctx)
            by_pipeline = await run_rule_pipeline(_args(rule, documents), ctx)
            assert by_pipeline.engine == "pipeline"
            assert by_pipeline.passed == by_commands.passed, (rule["id"], documents)
            assert by_pipeline.failing_documents == by_commands.failing_documents
            assert by_pipeline.problems == []
            # A pipeline returns only the last stage's output, so that is what it can compare;
            # for these rules the last step carries the whole answer.
            last = by_commands.steps[-1].id
            assert by_pipeline.steps[-1].output == next(s.output for s in by_commands.steps if s.id == last)


async def test_pipeline_report_has_one_record_per_stage_and_the_compiled_wiring(ctx, rules, docs):
    report = await run_rule_pipeline(_args(rules.name_match, docs.mismatch), ctx)
    assert [(s.id, s.use, s.ok) for s in report.steps] == [
        ("names", "get-field", True),
        ("same", "texts-equal", True),
    ]
    assert report.steps[0].output == {}  # earlier stages keep a record, not their data
    assert report.failing_documents == [2]
    builder = ctx.pipeline.builders[0]
    assert builder.initial_args == {"records": docs.mismatch}
    assert [s["command"] for s in builder.stages] == ["rule-engine-basics:get-field", "rule-engine-basics:texts-equal"]


async def test_the_non_linear_rule_is_refused_by_the_pipeline_and_runs_under_run_rule(ctx, rules, docs):
    refused = await run_rule_pipeline(_args(rules.with_ids, docs.mismatch), ctx)
    assert refused.passed is False
    assert refused.steps == []
    assert refused.problems[-1].endswith("Use run-rule.")
    assert ctx.pipeline.builders == [], "nothing may be built for a rule that does not compile"

    ran = await run_rule(_args(rules.with_ids, docs.mismatch), ctx)
    assert ran.problems == []
    assert [s.id for s in ran.steps] == ["names", "ids", "same"]


async def test_the_pipeline_orchestrator_also_validates_the_rule_first(ctx, rules, docs):
    rule = dict(rules.name_match, verdict="$same.outliers")
    report = await run_rule_pipeline(_args(rule, docs.match), ctx)
    assert report.passed is False
    assert "must be a boolean field" in report.problems[0]
    assert ctx.pipeline.builders == []


async def test_a_failed_stage_is_reported(ctx, rules, docs):
    original = ctx.pipeline.create

    def create(name, *, timeout=300):
        builder = original(name, timeout=timeout)
        real_execute = builder.execute

        async def execute_with_bad_input(initial_args, **kw):
            # The first stage rejects a records value that is not a list.
            return await real_execute({"records": "not-a-list"}, **kw)

        builder.execute = execute_with_bad_input
        return builder

    ctx.pipeline.create = create
    failed = await run_rule_pipeline(_args(rules.name_match, docs.match), ctx)
    assert failed.passed is False
    assert any("Stage 'names' failed" in p for p in failed.problems)
    assert failed.steps[0].ok is False
    assert [s.id for s in failed.steps] == ["names"]


async def test_a_non_success_pipeline_status_is_reported_too(ctx, rules, docs):
    from datetime import UTC, datetime

    from huitzo_sdk.pipeline.types import PipelineResult, PipelineStatus

    original = ctx.pipeline.create

    def create(name, *, timeout=300):
        builder = original(name, timeout=timeout)

        async def execute(initial_args, **kw):
            return PipelineResult(
                id="p", correlation_id="c", status=PipelineStatus.FAILED, stage_results=[], started_at=datetime.now(UTC)
            )

        builder.execute = execute
        return builder

    ctx.pipeline.create = create
    report = await run_rule_pipeline(_args(rules.name_match, docs.match), ctx)
    assert report.passed is False
    assert "status FAILED" in report.problems[0]


async def test_failing_documents_come_from_the_last_stage_only_under_the_pipeline(ctx, rules, docs, monkeypatch):
    # Make the first step flag document 0. run-rule sees it; the pipeline only gets the last output.
    first = INSTRUCTIONS["get-field"]
    monkeypatch.setitem(INSTRUCTIONS, "get-field", replace(first, failing=lambda result: [0]))
    by_commands = await run_rule(_args(rules.name_match, docs.match), ctx)
    by_pipeline = await run_rule_pipeline(_args(rules.name_match, docs.match), ctx)
    assert by_commands.failing_documents == [0]
    assert by_pipeline.failing_documents == []
    assert by_commands.steps[0].output["values"]  # earlier outputs exist here...
    assert by_pipeline.steps[0].output == {}  # ...and not there


def test_a_fixed_value_the_previous_stage_would_overwrite_is_refused(rules):
    rule = Rule.model_validate(rules.name_match)
    rule.steps[1].with_ = {"values": ["fixed"]}
    rule.steps[1].input = {}
    assert any("would be overwritten by the previous stage's 'values'" in p for p in linear_problems(rule))


def test_a_pipeline_holds_at_most_32_stages(rules):
    step = {"id": "s0", "use": "get-field", "with": {"path": "a"}, "input": {"records": "$documents"}}
    steps = [dict(step, id=f"s{i}") for i in range(33)]
    rule = Rule.model_validate({"id": "long", "steps": steps, "verdict": "$s32.missing"})
    assert any("at most 32 stages; this rule has 33" in p for p in linear_problems(rule))
    rule.steps = rule.steps[:32]
    assert not any("at most 32" in p for p in linear_problems(rule))


async def test_the_pipeline_vacuous_cases_match_run_rule(ctx, rules, docs):
    for documents, expected in (([{}, {}, {}], False), (docs.match[:1], True)):
        report = await run_rule_pipeline(_args(rules.name_match, documents), ctx)
        assert report.passed is expected
    assert (await run_rule_pipeline(_args(rules.name_match, [{}, {}]), ctx)).failing_documents == [0, 1]
    ctx.pipeline.builders.clear()
    refused = await run_rule_pipeline(_args(rules.name_match, []), ctx)
    assert refused.passed is False
    assert "No documents" in refused.problems[0]
    assert ctx.pipeline.builders == []
