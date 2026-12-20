"""The engine over the real instruction commands (the fake dispatcher, real functions)."""

from __future__ import annotations

from tests.helpers import RunRuleArgs, run_rule


def _args(rule, documents) -> RunRuleArgs:
    return RunRuleArgs.model_validate({"rule": rule, "documents": documents})


async def test_name_match_passes_when_the_names_agree_after_cleaning(ctx, rules, docs):
    report = await run_rule(_args(rules.name_match, docs.match), ctx)
    assert report.passed is True
    assert report.problems == []
    assert [s.id for s in report.steps] == ["names", "clean", "same"]
    assert report.steps[1].output["values"] == ["jose ruiz"] * 3


async def test_name_match_fails_and_points_at_the_differing_document(ctx, rules, docs):
    report = await run_rule(_args(rules.name_match, docs.mismatch), ctx)
    assert report.passed is False
    assert report.failing_documents == [2]


async def test_shape_check_lists_the_document_that_breaks_the_shape(ctx, rules, docs):
    report = await run_rule(_args(rules.shape_check, docs.mismatch), ctx)
    assert report.passed is False
    assert report.failing_documents == [1]
    assert (await run_rule(_args(rules.shape_check, docs.match), ctx)).passed is True


async def test_a_brand_new_rule_given_only_as_data_runs_with_no_code_change(ctx, docs):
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
    assert failed.failing_documents == [1]


async def test_dispatches_equal_steps_whatever_the_number_of_documents(ctx, rules, docs):
    for count in (1, 3, 300):
        ctx.commands.calls.clear()
        report = await run_rule(_args(rules.name_match, [docs.match[i % 3] for i in range(count)]), ctx)
        assert report.passed is True
        assert len(ctx.commands.calls) == 3 == len(rules.name_match["steps"])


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


async def test_a_single_document_can_pass(ctx, rules, docs):
    assert (await run_rule(_args(rules.name_match, docs.match[:1]), ctx)).passed is True
    assert (await run_rule(_args(rules.name_match, [{}]), ctx)).passed is False


def _holders(names, ids):
    return [{"holder": {"name": n, "id": i}} for n, i in zip(names, ids, strict=True)]


async def test_all_needs_every_reference_true(ctx, rules):
    assert (await run_rule(_args(rules.both, _holders("aaa", ["1", "1", "1"])), ctx)).passed is True
    assert (await run_rule(_args(rules.both, _holders("aaa", ["1", "9", "1"])), ctx)).passed is False
    assert (await run_rule(_args(rules.both, _holders(["a", "b", "a"], "111")), ctx)).passed is False


async def test_any_needs_one_reference_true(ctx, rules):
    assert (await run_rule(_args(rules.either, _holders("aaa", ["1", "9", "1"])), ctx)).passed is True
    assert (await run_rule(_args(rules.either, _holders(["a", "b", "a"], "111")), ctx)).passed is True
    assert (await run_rule(_args(rules.either, _holders(["a", "b", "a"], ["1", "9", "1"])), ctx)).passed is False
