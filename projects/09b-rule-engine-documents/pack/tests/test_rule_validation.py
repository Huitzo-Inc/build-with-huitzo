"""A rule is checked in full before anything is dispatched."""

from __future__ import annotations

import copy

import pytest

from tests.helpers import RunRuleArgs, run_rule


async def _refused(ctx, rule, docs):
    report = await run_rule(RunRuleArgs.model_validate({"rule": rule, "documents": docs}), ctx)
    assert report.passed is False
    assert report.steps == []
    assert ctx.commands.calls == [], "an invalid rule must dispatch nothing"
    assert report.problems
    return report


def _mutated(rule, change):
    rule = copy.deepcopy(rule)
    change(rule)
    return rule


async def test_unknown_instruction_is_refused_and_lists_the_available_ones(ctx, rules, docs):
    rule = _mutated(rules.name_match, lambda r: r["steps"][0].update(use="send-email"))
    report = await _refused(ctx, rule, docs.match)
    assert "unknown instruction 'send-email'" in report.problems[0]
    assert "normalize-text" in report.problems[0]


@pytest.mark.parametrize("name", ["run-ruleset", "save-rule", "load-documents", "no-such-command"])
async def test_a_rule_cannot_dispatch_anything_outside_the_instruction_set(ctx, rules, docs, name):
    rule = _mutated(rules.name_match, lambda r: r["steps"][0].update(use=name))
    report = await _refused(ctx, rule, docs.match)
    assert f"unknown instruction '{name}'" in report.problems[0]


async def test_reference_to_an_unknown_step_is_refused(ctx, rules, docs):
    rule = _mutated(rules.name_match, lambda r: r["steps"][1]["input"].update(values="$nobody.values"))
    report = await _refused(ctx, rule, docs.match)
    assert "'$nobody' is not a step in this rule" in report.problems[0]


async def test_forward_reference_is_refused(ctx, rules, docs):
    rule = _mutated(rules.name_match, lambda r: r["steps"][0]["input"].update(records="$same.outliers"))
    report = await _refused(ctx, rule, docs.match)
    assert any("later step" in p for p in report.problems)


async def test_reference_to_a_field_the_instruction_does_not_return_is_refused(ctx, rules, docs):
    rule = _mutated(rules.name_match, lambda r: r["steps"][1]["input"].update(values="$names.texts"))
    report = await _refused(ctx, rule, docs.match)
    assert "has no output 'texts'" in report.problems[0]
    assert "values" in report.problems[0]


async def test_duplicate_step_id_reports_only_the_duplicate(ctx, rules, docs):
    rule = _mutated(rules.name_match, lambda r: (r["steps"][2].update(id="names"), r.update(verdict="$names.equal")))
    report = await _refused(ctx, rule, docs.match)
    assert report.problems == ["Step 'names': duplicate step id."]


async def test_unknown_instruction_reports_only_its_own_problem(ctx, rules, docs):
    rule = _mutated(rules.name_match, lambda r: r["steps"][0].update(use="send-email"))
    report = await _refused(ctx, rule, docs.match)
    assert len(report.problems) == 1


async def test_non_boolean_verdict_is_refused(ctx, rules, docs):
    rule = _mutated(rules.name_match, lambda r: r.update(verdict="$same.outliers"))
    report = await _refused(ctx, rule, docs.match)
    assert "must be a boolean field" in report.problems[0]


async def test_verdict_must_be_a_step_reference(ctx, rules, docs):
    rule = _mutated(rules.name_match, lambda r: r.update(verdict="$documents"))
    report = await _refused(ctx, rule, docs.match)
    assert "must be a reference" in report.problems[0]


async def test_every_reference_in_a_verdict_group_is_checked(ctx, rules, docs):
    rule = _mutated(
        rules.both, lambda r: r.update(verdict={"all": ["$same-name.equal", "$same-id.outliers", "$nobody.equal"]})
    )
    report = await _refused(ctx, rule, docs.match)
    text = " ".join(report.problems)
    assert "'$same-id.outliers' must be a boolean field" in text
    assert "'$nobody' is not a step" in text


async def test_an_empty_verdict_group_is_refused(ctx, rules, docs):
    rule = _mutated(rules.both, lambda r: r.update(verdict={"all": []}))
    report = await _refused(ctx, rule, docs.match)
    assert "no references" in report.problems[0]


def test_a_verdict_group_needs_exactly_one_operator(rules):
    from pydantic import ValidationError

    from rule_engine_documents.models import Rule

    for verdict in ({"all": ["$a.b"], "any": ["$a.b"]}, {}, {"not": ["$a.b"]}):
        with pytest.raises(ValidationError):
            Rule.model_validate(dict(rules.both, verdict=verdict))


async def test_unknown_with_parameter_and_missing_required_input_are_refused(ctx, rules, docs):
    rule = _mutated(rules.name_match, lambda r: r["steps"][0].update(input={}, **{"with": {"path": "a", "nope": 1}}))
    report = await _refused(ctx, rule, docs.match)
    text = " ".join(report.problems)
    assert "no parameter 'nope'" in text
    assert "needs 'records'" in text


async def test_a_fixed_value_of_the_wrong_type_is_refused(ctx, rules, docs):
    rule = _mutated(rules.shape_check, lambda r: r["steps"][0]["with"].update(required={"holder": "integer"}))
    report = await _refused(ctx, rule, docs.match)
    assert "fixed value for 'required' is not valid" in report.problems[0]


async def test_a_fixed_value_that_breaks_a_field_constraint_is_refused(ctx, rules, docs):
    rule = _mutated(rules.name_match, lambda r: r["steps"][0]["with"].update(path=""))
    report = await _refused(ctx, rule, docs.match)
    assert "fixed value for 'path' is not valid" in report.problems[0]


async def test_a_list_of_strings_wired_into_a_list_of_objects_is_refused(ctx, rules, docs):
    rule = _mutated(
        rules.name_match,
        lambda r: r["steps"].append(
            {"id": "shape", "use": "validate-shape", "with": {"required": {}}, "input": {"records": "$same.values"}}
        ),
    )
    report = await _refused(ctx, rule, docs.match)
    assert any("expects list[dict[str, Any]] but '$same.values' is list[str]" in p for p in report.problems)


async def test_a_key_in_both_with_and_input_is_refused(ctx, rules, docs):
    rule = _mutated(rules.name_match, lambda r: r["steps"][2].update({"with": {"values": []}}))
    report = await _refused(ctx, rule, docs.match)
    assert any("'values' is set in both 'with' and 'input'" in p for p in report.problems)


async def test_input_that_is_not_a_reference_is_refused(ctx, rules, docs):
    rule = _mutated(rules.name_match, lambda r: r["steps"][1]["input"].update(values="names.values"))
    report = await _refused(ctx, rule, docs.match)
    assert "not a reference" in report.problems[0]


@pytest.mark.parametrize("bad_id", ["Name Match", "", "-x", "a.b"])
async def test_a_bad_rule_id_is_refused(ctx, rules, docs, bad_id):
    rule = _mutated(rules.name_match, lambda r: r.update(id=bad_id))
    report = await _refused(ctx, rule, docs.match)
    assert "Rule id" in report.problems[0]


async def test_a_bad_step_id_is_refused(ctx, rules, docs):
    rule = _mutated(rules.name_match, lambda r: r["steps"][0].update(id="documents"))
    report = await _refused(ctx, rule, docs.match)
    assert any("not 'documents'" in p for p in report.problems)


async def test_a_rule_with_no_steps_is_refused(ctx, rules, docs):
    rule = _mutated(rules.name_match, lambda r: r.update(steps=[]))
    report = await _refused(ctx, rule, docs.match)
    assert "no steps" in report.problems[0]


async def test_empty_documents_are_refused_without_dispatching(ctx, rules):
    report = await _refused(ctx, rules.name_match, [])
    assert "No documents" in report.problems[0]


async def test_texts_equal_cannot_be_given_its_values_through_with(ctx, rules, docs):
    # A fixed list would make the evidence blame a file for a value no file contains.
    rule = _mutated(rules.name_match, lambda r: r["steps"][2].update({"with": {"values": ["a", "b"]}, "input": {}}))
    report = await _refused(ctx, rule, docs.match)
    assert any("'values' is a batch input of 'texts-equal'" in p and "not through 'with'" in p for p in report.problems)


async def test_validate_shape_cannot_be_given_its_records_through_with(ctx, rules, docs):
    rule = _mutated(
        rules.shape_check,
        lambda r: r["steps"][0].update({"with": {"required": {}, "records": [{"a": 1}]}, "input": {}}),
    )
    report = await _refused(ctx, rule, docs.match)
    assert any("'records' is a batch input of 'validate-shape'" in p for p in report.problems)


async def test_other_parameters_may_still_be_fixed_through_with(ctx, rules, docs):
    from rule_engine_documents.engine import validate_rule
    from rule_engine_documents.models import Rule

    assert validate_rule(Rule.model_validate(rules.shape_check)) == []
    assert validate_rule(Rule.model_validate(rules.name_match)) == []


@pytest.mark.parametrize("bad", ["abc\n", "x" * 300, "../x"])
async def test_a_bad_rule_id_or_step_id_is_a_problem_never_an_exception(ctx, rules, docs, bad):
    report = await _refused(ctx, _mutated(rules.name_match, lambda r: r.update(id=bad)), docs.match)
    assert "Rule id" in report.problems[0]
    report = await _refused(ctx, _mutated(rules.name_match, lambda r: r["steps"][0].update(id=bad)), docs.match)
    assert any("the id must be" in p for p in report.problems)


async def test_a_reference_with_a_trailing_newline_is_not_a_reference(ctx, rules, docs):
    rule = _mutated(rules.name_match, lambda r: r["steps"][1]["input"].update(values="$names.values\n"))
    report = await _refused(ctx, rule, docs.match)
    assert "not a reference" in report.problems[0]
