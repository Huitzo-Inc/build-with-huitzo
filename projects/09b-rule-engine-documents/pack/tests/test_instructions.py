"""Each instruction on its own: batch in, batch out."""

from __future__ import annotations

import pytest
from pydantic import ValidationError

from rule_engine_documents.commands.get_field import GetFieldArgs, get_field
from rule_engine_documents.commands.normalize_text import NormalizeTextArgs, normalize_text
from rule_engine_documents.commands.texts_equal import TextsEqualArgs, texts_equal
from rule_engine_documents.commands.validate_shape import ValidateShapeArgs, failing_indexes, validate_shape


async def test_get_field_reads_a_dotted_path_for_every_record(ctx):
    records = [{"holder": {"name": "Ana"}}, {"holder": {"name": "Luis"}}]
    result = await get_field(GetFieldArgs(records=records, path="holder.name"), ctx)
    assert result.values == ["Ana", "Luis"]
    assert result.missing == []


async def test_get_field_reports_missing_records_with_a_null_value(ctx):
    records = [{"holder": {"name": "Ana"}}, {"holder": {}}, {"holder": "not-an-object"}, {}]
    result = await get_field(GetFieldArgs(records=records, path="holder.name"), ctx)
    assert result.values == ["Ana", None, None, None]
    assert result.missing == [1, 2, 3]


async def test_get_field_keeps_an_explicit_null_as_found(ctx):
    result = await get_field(GetFieldArgs(records=[{"a": None}], path="a"), ctx)
    assert result.values == [None]
    assert result.missing == []


async def test_texts_equal_ignores_case_and_surrounding_whitespace(ctx):
    result = await texts_equal(TextsEqualArgs(values=["Ana Ruiz", "  ana ruiz ", "ANA RUIZ"]), ctx)
    assert result.equal is True
    assert result.values == ["ana ruiz"] * 3
    assert result.outliers == []


async def test_texts_equal_names_the_outliers_against_the_most_common_value(ctx):
    result = await texts_equal(TextsEqualArgs(values=["a", "b", "a", "c", "a"]), ctx)
    assert result.equal is False
    assert result.outliers == [1, 3]


async def test_texts_equal_case_sensitive_mode_keeps_case(ctx):
    result = await texts_equal(TextsEqualArgs(values=["Ana", "ana"], case_sensitive=True), ctx)
    assert result.equal is False
    assert result.values == ["Ana", "ana"]
    assert result.outliers == [0, 1]  # two different values, no majority: nobody is the odd one out


async def test_texts_equal_a_null_is_never_equal_to_anything(ctx):
    result = await texts_equal(TextsEqualArgs(values=["ana", None, "ana"]), ctx)
    assert result.equal is False
    assert result.outliers == [1]


async def test_texts_equal_all_nulls_are_all_outliers_not_a_pass(ctx):
    result = await texts_equal(TextsEqualArgs(values=[None, None]), ctx)
    assert result.equal is False
    assert result.outliers == [0, 1]


async def test_texts_equal_a_null_does_not_hide_a_real_difference(ctx):
    result = await texts_equal(TextsEqualArgs(values=["a", None, "b", "a"]), ctx)
    assert result.outliers == [1, 2]


async def test_texts_equal_on_an_empty_batch_is_equal(ctx):
    result = await texts_equal(TextsEqualArgs(values=[]), ctx)
    assert result.equal is True


async def test_validate_shape_passes_when_every_record_has_the_keys(ctx):
    args = ValidateShapeArgs(
        records=[{"a": "x", "n": 1, "ok": True, "o": {}, "l": []}],
        required={"a": "string", "n": "number", "ok": "boolean", "o": "object", "l": "array"},
    )
    result = await validate_shape(args, ctx)
    assert result.valid is True
    assert result.failures == []


async def test_validate_shape_reports_missing_and_wrong_type_with_the_index(ctx):
    args = ValidateShapeArgs(
        records=[{"a": "x", "n": 1}, {"a": "x", "n": "1"}, {"n": 2}],
        required={"a": "string", "n": "number"},
    )
    result = await validate_shape(args, ctx)
    assert result.valid is False
    found = {(f.index, f.key, f.problem) for f in result.failures}
    assert found == {(1, "n", "expected number, got string"), (2, "a", "missing")}


async def test_validate_shape_does_not_count_a_boolean_as_a_number(ctx):
    args = ValidateShapeArgs(records=[{"n": True}], required={"n": "number"})
    result = await validate_shape(args, ctx)
    assert [f.problem for f in result.failures] == ["expected number, got boolean"]


def test_validate_shape_rejects_an_unknown_type_name():
    with pytest.raises(ValidationError):
        ValidateShapeArgs(records=[], required={"a": "integer"})


async def test_texts_equal_compares_only_strings_and_numbers(ctx):
    result = await texts_equal(TextsEqualArgs(values=["1", 1, 1.0, "1.0"]), ctx)
    assert result.values == ["1", "1", "1.0", "1.0"]
    for odd in (True, {"a": 1}, [1]):
        flagged = await texts_equal(TextsEqualArgs(values=["1", odd, "1"]), ctx)
        assert flagged.equal is False
        assert flagged.outliers == [1]
        assert flagged.values[1] == ""
    assert (await texts_equal(TextsEqualArgs(values=[True, True]), ctx)).equal is False


async def test_normalize_text_strips_accents_collapses_spaces_and_lowers(ctx):
    result = await normalize_text(NormalizeTextArgs(values=["  José   RUIZ ", "Ana"]), ctx)
    assert result.values == ["jose ruiz", "ana"]


async def test_normalize_text_each_switch_can_be_turned_off(ctx):
    values = ["  José  Ruiz "]
    assert (await normalize_text(NormalizeTextArgs(values=values, strip_accents=False), ctx)).values == ["josé ruiz"]
    assert (await normalize_text(NormalizeTextArgs(values=values, collapse_spaces=False), ctx)).values == ["jose  ruiz"]
    assert (await normalize_text(NormalizeTextArgs(values=values, lower=False), ctx)).values == ["Jose Ruiz"]


async def test_normalize_text_passes_non_text_through_as_null(ctx):
    result = await normalize_text(NormalizeTextArgs(values=[None, True, {"a": 1}, [1], 7, "x"]), ctx)
    assert result.values == [None, None, None, None, "7", "x"]


async def test_texts_equal_with_no_shared_value_blames_every_document(ctx):
    result = await texts_equal(TextsEqualArgs(values=["ana", "luis", "marta"]), ctx)
    assert result.equal is False
    assert result.outliers == [0, 1, 2]


async def test_texts_equal_with_a_strict_majority_blames_only_the_minority(ctx):
    result = await texts_equal(TextsEqualArgs(values=["ana", "ana", "ana", "luis"]), ctx)
    assert result.outliers == [3]
    assert (await texts_equal(TextsEqualArgs(values=["a", "a", "b", "c"]), ctx)).outliers == [2, 3]


async def test_texts_equal_with_an_exact_tie_blames_every_document(ctx):
    result = await texts_equal(TextsEqualArgs(values=["ana", "luis", "ana", "luis"]), ctx)
    assert result.outliers == [0, 1, 2, 3]


async def test_texts_equal_a_single_comparable_value_is_equal(ctx):
    assert (await texts_equal(TextsEqualArgs(values=["ana"]), ctx)).equal is True


async def test_texts_equal_says_which_indexes_have_no_comparable_value(ctx):
    result = await texts_equal(TextsEqualArgs(values=["a", None, "a", {"x": 1}]), ctx)
    assert result.uncomparable == [1, 3]
    assert result.outliers == [1, 3]


async def test_validate_shape_lists_a_record_with_several_failures_once(ctx):
    args = ValidateShapeArgs(records=[{}, {"a": 1}], required={"a": "string", "b": "string"})
    result = await validate_shape(args, ctx)
    assert len(result.failures) == 4
    assert failing_indexes(result) == [0, 1]
