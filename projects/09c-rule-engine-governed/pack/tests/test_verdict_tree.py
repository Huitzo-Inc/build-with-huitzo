"""Nested verdicts: all / any / not over references, checked before anything runs."""

from __future__ import annotations

import itertools

import pytest
from pydantic import ValidationError

from rule_engine_governed.engine import validate_rule
from rule_engine_governed.models import Rule
from rule_engine_governed.verdict import MAX_VERDICT_DEPTH, depth, evaluate, references

STEPS = [
    {"id": "names", "use": "get-field", "with": {"path": "holder.name"}, "input": {"records": "$documents"}},
    {"id": "ids", "use": "get-field", "with": {"path": "holder.id"}, "input": {"records": "$documents"}},
    {"id": "a", "use": "texts-equal", "input": {"values": "$names.values"}},
    {"id": "b", "use": "texts-equal", "input": {"values": "$ids.values"}},
    {"id": "c", "use": "texts-equal", "input": {"values": "$ids.values"}},
]
A, B, C = "$a.equal", "$b.equal", "$c.equal"


def rule(verdict) -> Rule:
    return Rule.model_validate({"id": "r", "steps": STEPS, "verdict": verdict})


def table(verdict) -> dict[tuple[bool, bool, bool], bool]:
    r = rule(verdict)
    out = {}
    for a, b, c in itertools.product([False, True], repeat=3):
        values = {A: a, B: b, C: c}
        out[(a, b, c)] = evaluate(r.verdict, lambda ref, values=values: values[ref])
    return out


def test_a_bare_reference_is_its_own_value():
    assert table(A) == {k: k[0] for k in table(A)}


def test_all_is_true_only_when_every_operand_is():
    assert table({"all": [A, B, C]}) == {k: all(k) for k in itertools.product([False, True], repeat=3)}


def test_any_is_true_when_one_operand_is():
    assert table({"any": [A, B, C]}) == {k: any(k) for k in itertools.product([False, True], repeat=3)}


def test_not_flips_a_reference_and_a_group():
    assert table({"not": A}) == {k: not k[0] for k in table({"not": A})}
    assert table({"not": {"all": [A, B]}}) == {k: not (k[0] and k[1]) for k in table(A)}


def test_groups_nest_inside_groups():
    verdict = {"all": [A, {"any": [B, {"not": C}]}]}
    expected = {k: k[0] and (k[1] or not k[2]) for k in itertools.product([False, True], repeat=3)}
    assert table(verdict) == expected
    assert references(rule(verdict).verdict) == [A, B, C]


def test_double_negation_returns_to_the_original():
    assert table({"not": {"not": B}}) == {k: k[1] for k in itertools.product([False, True], repeat=3)}


def test_a_tree_is_valid_up_to_the_depth_cap_and_refused_past_it():
    def nested(levels):
        node = A
        for _ in range(levels):
            node = {"not": node}
        return node

    assert depth(rule(nested(MAX_VERDICT_DEPTH)).verdict) == MAX_VERDICT_DEPTH
    assert validate_rule(rule(nested(MAX_VERDICT_DEPTH))) == []
    problems = validate_rule(rule(nested(MAX_VERDICT_DEPTH + 1)))
    assert any("nested 6 deep; the limit is 5" in p for p in problems)


@pytest.mark.parametrize(
    "verdict",
    [
        {"all": [A], "any": [B]},
        {"all": [A], "not": B},
        {},
        {"nope": [A]},
        {"all": "$a.equal"},
        {"not": [A]},
        {"all": [3]},
        {"not": None},
    ],
)
def test_a_malformed_tree_cannot_even_be_built(verdict):
    with pytest.raises(ValidationError):
        rule(verdict)


@pytest.mark.parametrize("verdict", [{"all": []}, {"any": []}, {"all": [A, {"any": []}]}, {"not": {"all": []}}])
def test_an_empty_group_anywhere_is_refused_not_vacuously_true(verdict):
    assert any("no references" in p for p in validate_rule(rule(verdict)))


def test_every_leaf_must_be_a_boolean_reference():
    problems = validate_rule(rule({"all": [A, {"not": "$names.values"}]}))
    assert any("'$names.values' must be a boolean field" in p for p in problems)
    assert any("must be a reference" in p for p in validate_rule(rule({"any": [A, {"not": "yes"}]})))
    assert any("is not a step" in p for p in validate_rule(rule({"all": [A, {"not": "$ghost.equal"}]})))
    assert any("no output 'nope'" in p for p in validate_rule(rule({"all": [{"any": ["$a.nope"]}]})))
    assert validate_rule(rule({"all": [A, {"any": [B, {"not": C}]}]})) == []


async def test_a_nested_verdict_decides_a_real_run(ctx, docs):
    from tests.helpers import RunRuleArgs, run_rule

    # Raw names differ (a false); ids are equal (b and c true).
    for verdict, expected in (
        ({"all": [B, {"not": {"not": C}}]}, True),
        ({"all": [B, {"not": A}]}, True),
        ({"any": [{"not": B}, {"not": C}]}, False),
        ({"all": [B, A]}, False),
    ):
        report = await run_rule(RunRuleArgs.model_validate({"rule": rule(verdict), "documents": docs.match}), ctx)
        assert report.problems == []
        assert (report.outcome, report.passed) == (("pass", True) if expected else ("fail", False)), verdict


# --- three-valued logic ---------------------------------------------------------------------

T, F, U = True, False, None
VALUES = [T, F, U]


def tri(verdict, a, b, c=T):
    values = {A: a, B: b, C: c}
    return evaluate(rule(verdict).verdict, lambda ref: values[ref])


def test_kleene_all_is_false_if_any_false_else_unknown_if_any_unknown_else_true():
    expected = {
        (T, T): T, (T, F): F, (T, U): U,
        (F, T): F, (F, F): F, (F, U): F,
        (U, T): U, (U, F): F, (U, U): U,
    }  # fmt: skip
    for (a, b), want in expected.items():
        assert tri({"all": [A, B]}, a, b) is want, (a, b)


def test_kleene_any_is_true_if_any_true_else_unknown_if_any_unknown_else_false():
    expected = {
        (T, T): T, (T, F): T, (T, U): T,
        (F, T): T, (F, F): F, (F, U): U,
        (U, T): T, (U, F): U, (U, U): U,
    }  # fmt: skip
    for (a, b), want in expected.items():
        assert tri({"any": [A, B]}, a, b) is want, (a, b)


def test_kleene_not_swaps_true_and_false_and_leaves_unknown_alone():
    assert [tri({"not": A}, v, T) for v in VALUES] == [F, T, U]


def test_kleene_nested_trees_follow_the_same_tables():
    verdict = {"all": [A, {"any": [B, {"not": C}]}]}
    for a, b, c in itertools.product(VALUES, repeat=3):
        not_c = None if c is None else (not c)
        inner = T if T in (b, not_c) else (U if U in (b, not_c) else F)
        want = F if F in (a, inner) else (U if U in (a, inner) else T)
        assert tri(verdict, a, b, c) is want, (a, b, c)


def test_with_no_unknowns_it_is_ordinary_two_valued_logic():
    for a, b in itertools.product([T, F], repeat=2):
        assert tri({"any": [{"not": A}, B]}, a, b) is ((not a) or b)
