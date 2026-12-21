"""extract-entity: one model call per batch, and nothing the model says is kept unless the text backs it."""

from __future__ import annotations

import re
from pathlib import Path

import pytest
from pydantic import BaseModel

from rule_engine_governed.commands.extract_entity import (
    ExtractedBatch,
    ExtractedItem,
    ExtractEntityArgs,
    extract_entity,
)
from rule_engine_governed.verify import appears_in, fold

SRC = Path(__file__).resolve().parent.parent / "src"
TEXTS = ["Welcome, I am José Ruiz.", "Holder: jose  ruiz", "Prepared for Ana Pérez"]


def batch(*values):
    return ExtractedBatch(items=[ExtractedItem(value=v) for v in values])


async def extract(world, ctx, values, *answers, entity="the holder's name"):
    world.llm.complete.reset_mock()
    world.llm.complete.return_value = batch(*answers)
    return await extract_entity(ExtractEntityArgs(values=values, entity=entity), ctx)


async def test_one_model_call_for_the_whole_batch_never_one_per_document(world, ctx):
    result = await extract(world, ctx, TEXTS, "José Ruiz", "jose  ruiz", "Ana Pérez")
    world.llm.complete.assert_awaited_once()
    assert result.model_calls == 1
    assert result.values == ["José Ruiz", "jose  ruiz", "Ana Pérez"] and result.unverified == []


async def test_the_call_uses_the_default_profile_and_a_pydantic_schema(world, ctx):
    await extract(world, ctx, TEXTS, "José Ruiz", "jose  ruiz", "Ana Pérez")
    kwargs = world.llm.complete.await_args.kwargs
    assert kwargs["profile"] == "default"
    assert kwargs["schema"] is ExtractedBatch and issubclass(kwargs["schema"], BaseModel)
    assert "model" not in kwargs, "a model is never named; the Hub resolves the profile"
    prompt = kwargs["prompt"]
    assert all(text in prompt for text in TEXTS) and "the holder's name" in prompt
    assert "Number of texts: 3" in prompt


def test_no_model_is_named_anywhere_in_the_pack_source():
    names = re.compile(
        r"claude|gpt|gemini|llama|mistral|qwen|sonnet|opus|haiku|anthropic|openai|deepseek", re.IGNORECASE
    )
    offenders = [
        f"{path.relative_to(SRC)}:{n}"
        for path in SRC.rglob("*.py")
        for n, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1)
        if names.search(line)
    ]
    assert offenders == []


async def test_a_value_the_document_does_not_contain_becomes_null_and_unverified(world, ctx):
    result = await extract(world, ctx, TEXTS, "José Ruiz", "Maria Lopez", "Ana Pérez")
    assert result.values == ["José Ruiz", None, "Ana Pérez"]
    assert result.unverified == [1]


async def test_a_value_found_in_another_documents_text_is_still_unverified_here(world, ctx):
    result = await extract(world, ctx, TEXTS, "José Ruiz", "José Ruiz", "Ana Pérez")  # doc 1 never says "José"
    assert result.unverified == [1] and result.values[1] is None


async def test_case_and_spacing_are_ignored_when_looking_for_the_value(world, ctx):
    result = await extract(world, ctx, ["holder: JOSE   RUIZ  "], "  jose ruiz ")
    assert result.unverified == [] and result.values == ["jose ruiz"]


async def test_accents_stay_significant_so_the_model_cannot_quietly_rewrite_a_name(world, ctx):
    result = await extract(world, ctx, ["Holder: José Ruiz"], "Jose Ruiz")
    assert result.values == [None] and result.unverified == [0]
    assert appears_in("José", "Hola José") and not appears_in("Jose", "Hola José")
    assert fold("e\u0301") == fold("\u00e9"), "composed and decomposed accents are the same letter"


async def test_null_empty_and_blank_answers_are_unverified(world, ctx):
    result = await extract(world, ctx, TEXTS, None, "", "   ")
    assert result.values == [None, None, None] and result.unverified == [0, 1, 2]


async def test_a_wrong_number_of_answers_leaves_every_index_unverified(world, ctx):
    short = await extract(world, ctx, TEXTS, "José Ruiz", "jose  ruiz")
    assert short.values == [None] * 3 and short.unverified == [0, 1, 2] and short.model_calls == 1
    long = await extract(world, ctx, TEXTS, "José Ruiz", "jose  ruiz", "Ana Pérez", "extra")
    assert long.unverified == [0, 1, 2]


async def test_a_model_error_is_every_index_unverified_never_an_exception(world, ctx):
    world.llm.complete.reset_mock()
    world.llm.complete.side_effect = RuntimeError("model unavailable")
    result = await extract_entity(ExtractEntityArgs(values=TEXTS, entity="name"), ctx)
    assert result.values == [None] * 3 and result.unverified == [0, 1, 2]
    world.llm.complete.assert_awaited_once()


async def test_inputs_that_are_not_text_are_unverified_and_never_sent(world, ctx):
    values = [None, "  ", 7, True, {"a": 1}, ["x"], "Holder: Ana"]
    result = await extract(world, ctx, values, "Ana")
    assert result.unverified == [0, 1, 2, 3, 4, 5]
    assert result.values == [None] * 6 + ["Ana"]
    prompt = world.llm.complete.await_args.kwargs["prompt"]
    assert "Number of texts: 1" in prompt and "Holder: Ana" in prompt


async def test_when_nothing_is_text_the_model_is_not_called_at_all(world, ctx):
    world.llm.complete.reset_mock()
    result = await extract_entity(ExtractEntityArgs(values=[None, 3, ""], entity="name"), ctx)
    world.llm.complete.assert_not_awaited()
    assert result.model_calls == 0 and result.unverified == [0, 1, 2]


async def test_an_empty_batch_is_empty(world, ctx):
    result = await extract_entity(ExtractEntityArgs(values=[], entity="name"), ctx)
    assert (result.values, result.unverified, result.model_calls) == ([], [], 0)


async def test_the_answer_is_matched_to_its_own_document_when_some_are_skipped(world, ctx):
    result = await extract(world, ctx, [None, "Holder: Ana", None, "Holder: Beto"], "Ana", "Beto")
    assert result.values == [None, "Ana", None, "Beto"] and result.unverified == [0, 2]


@pytest.mark.parametrize("entity", ["", "x" * 101])
async def test_the_entity_description_is_bounded(entity):
    with pytest.raises(ValueError):
        ExtractEntityArgs(values=["a"], entity=entity)


async def test_a_fragment_of_a_word_or_a_very_short_value_is_not_found(world, ctx):
    texts = ["Holder: Ruiz", "Holder: Li Wei", "Holder: Ruiz Lopez de la Vega"]
    result = await extract(world, ctx, texts, "ru", "Li", "Lopez de la")
    assert result.values == [None, None, "Lopez de la"], "'ru' is part of a word, 'Li' is under three characters"
    assert result.unverified == [0, 1]


@pytest.mark.parametrize(
    ("value", "source", "found"),
    [
        ("Ruiz Lopez", "Mr. Ruiz Lopez, signed", True),
        ("Lopez Ruiz", "Mr. Ruiz Lopez, signed", False),
        ("Ruiz  LOPEZ", "ruiz lopez", True),
        ("e", "e e e", False),
        ("abc", "xabcx", False),
        ("A-1", "id A-1 ok", True),
        ("...", "a ... b", False),
    ],
)
def test_the_value_must_be_a_run_of_whole_words_in_order(value, source, found):
    assert appears_in(value, source) is found


async def test_the_call_asks_for_temperature_zero(world, ctx):
    await extract(world, ctx, TEXTS, "José Ruiz", "jose  ruiz", "Ana Pérez")
    assert world.llm.complete.await_args.kwargs["temperature"] == 0
