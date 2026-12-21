"""The control unit: run-rule over the real instruction commands."""

from __future__ import annotations

from rule_engine_basics.commands.run_rule import run_rule
from rule_engine_basics.models import RunRuleArgs


def _args(rule, documents) -> RunRuleArgs:
    return RunRuleArgs.model_validate({"rule": rule, "documents": documents})


async def test_name_match_passes_when_the_names_agree(ctx, rules, docs):
    report = await run_rule(_args(rules.name_match, docs.match), ctx)
    assert report.passed is True
    assert report.engine == "commands"
    assert report.failing_documents == []
    assert report.problems == []
    assert [s.id for s in report.steps] == ["names", "same"]
    assert all(s.ok for s in report.steps)
    assert report.steps[1].output["equal"] is True


async def test_name_match_fails_and_points_at_the_differing_document(ctx, rules, docs):
    report = await run_rule(_args(rules.name_match, docs.mismatch), ctx)
    assert report.passed is False
    assert report.failing_documents == [2]
    assert report.problems == []
    assert report.steps[1].output["outliers"] == [2]


async def test_shape_check_lists_the_document_that_breaks_the_shape(ctx, rules, docs):
    report = await run_rule(_args(rules.shape_check, docs.mismatch), ctx)
    assert report.passed is False
    assert report.failing_documents == [1]
    assert report.steps[0].output["failures"][0]["key"] == "amount"
    assert (await run_rule(_args(rules.shape_check, docs.match), ctx)).passed is True


async def test_failing_documents_is_the_union_across_steps(ctx, rules, docs):
    report = await run_rule(_args(rules.with_ids, docs.mismatch), ctx)
    assert report.passed is False
    assert report.failing_documents == [1, 2]  # 1: no holder id, 2: different name


async def test_a_brand_new_rule_given_only_as_data_runs_with_no_code_change(ctx, docs):
    # "every document has a holder id, and the ids agree": new data, same engine.
    rule = {
        "id": "id-match",
        "steps": [
            {"id": "ids", "use": "get-field", "with": {"path": "holder.id"}, "input": {"records": "$documents"}},
            {"id": "same", "use": "texts-equal", "with": {"case_sensitive": True}, "input": {"values": "$ids.values"}},
        ],
        "verdict": "$same.equal",
    }
    assert (await run_rule(_args(rule, docs.match), ctx)).passed is True
    failed = await run_rule(_args(rule, docs.mismatch), ctx)
    assert failed.passed is False
    assert failed.failing_documents == [1]  # the missing id is the odd one out


async def test_dispatches_equal_steps_whatever_the_number_of_documents(ctx, rules, docs):
    for count in (1, 3, 300):
        ctx.commands.calls.clear()
        documents = [docs.match[i % 3] for i in range(count)]
        report = await run_rule(_args(rules.name_match, documents), ctx)
        assert report.passed is True
        assert len(ctx.commands.calls) == 2 == len(rules.name_match["steps"])


async def test_each_step_receives_the_resolved_arguments(ctx, rules, docs):
    await run_rule(_args(rules.name_match, docs.match), ctx)
    (first_name, first_args), (second_name, second_args) = ctx.commands.calls
    assert first_name == "get-field"
    assert first_args == {"path": "holder.name", "records": docs.match}
    assert second_name == "texts-equal"
    assert second_args == {"values": ["Ana Ruiz", "  ana ruiz ", "ANA RUIZ"]}


async def test_a_failing_instruction_stops_the_run_and_is_reported_not_raised(ctx, rules, docs):
    async def boom(name, args):
        raise RuntimeError("instruction exploded")

    ctx.commands.execute = boom
    report = await run_rule(_args(rules.name_match, docs.match), ctx)
    assert report.passed is False
    assert [s.ok for s in report.steps] == [False]
    assert "instruction exploded" in report.problems[0]


async def test_a_malformed_instruction_result_is_reported(ctx, rules, docs):
    async def wrong_shape(name, args):
        return {"unexpected": True}

    ctx.commands.execute = wrong_shape
    report = await run_rule(_args(rules.name_match, docs.match), ctx)
    assert report.passed is False
    assert "ValidationError" in report.problems[0]


async def test_every_field_missing_does_not_pass(ctx, rules):
    report = await run_rule(_args(rules.name_match, [{}, {}, {}]), ctx)
    assert report.passed is False
    assert report.failing_documents == [0, 1, 2]


async def test_some_fields_missing_does_not_pass(ctx, rules, docs):
    report = await run_rule(_args(rules.name_match, [docs.match[0], {"holder": {}}, docs.match[2]]), ctx)
    assert report.passed is False
    assert report.failing_documents == [1]


async def test_empty_documents_are_refused_without_dispatching(ctx, rules):
    report = await run_rule(_args(rules.name_match, []), ctx)
    assert report.passed is False
    assert report.steps == []
    assert "No documents" in report.problems[0]
    assert ctx.commands.calls == []


async def test_a_single_document_can_pass(ctx, rules, docs):
    report = await run_rule(_args(rules.name_match, docs.match[:1]), ctx)
    assert report.passed is True
    assert (await run_rule(_args(rules.name_match, [{}]), ctx)).passed is False
