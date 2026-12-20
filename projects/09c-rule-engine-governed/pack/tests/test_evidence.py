"""evidence.collect on its own: its guards, with reports built by hand."""

from __future__ import annotations

from rule_engine_governed.evidence import collect
from rule_engine_governed.models import Rule, RuleReport, StepRecord


def _report(steps, passed=False):
    outcome = "pass" if passed else "fail"
    return RuleReport(rule_id="r", outcome=outcome, passed=passed, steps=steps, failing_documents=[], problems=[])


def _rule(rules):
    return Rule.model_validate(rules.name_match)


def test_an_index_past_the_paths_is_dropped_not_guessed_or_crashed_on(rules):
    names = StepRecord(id="names", use="get-field", ok=True, output={"values": [None] * 5, "missing": [1, 4, -1]})
    found = collect(_rule(rules), _report([names]), ["a.json", "b.json"])
    assert [(e.path, e.problem) for e in found] == [("b.json", "missing field holder.name")]


def test_a_step_that_failed_is_skipped_even_though_its_output_is_not_a_result(rules):
    failed = StepRecord(id="names", use="get-field", ok=False, output={"error": "RuntimeError: boom"})
    assert collect(_rule(rules), _report([failed]), ["a.json"]) == []


def test_a_rule_that_passed_has_no_evidence_even_if_a_step_flagged_something(rules):
    names = StepRecord(id="names", use="get-field", ok=True, output={"values": [None], "missing": [0]})
    assert collect(_rule(rules), _report([names], passed=True), ["a.json"]) == []


def test_two_steps_blaming_one_file_give_one_line_from_the_earlier_step(rules):
    names = StepRecord(id="names", use="get-field", ok=True, output={"values": [None], "missing": [0]})
    same = StepRecord(
        id="same",
        use="texts-equal",
        ok=True,
        output={"equal": False, "values": [""], "outliers": [0], "uncomparable": [0]},
    )
    found = collect(_rule(rules), _report([names, same]), ["a.json"])
    assert [(e.step_id, e.problem) for e in found] == [("names", "missing field holder.name")]
