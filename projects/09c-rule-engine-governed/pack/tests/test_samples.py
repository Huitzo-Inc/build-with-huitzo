"""The shipped sample rules and documents work together, and the catalogue lists the AI step."""

from __future__ import annotations

import json
from pathlib import Path

from rule_engine_governed.commands.extract_entity import ExtractedBatch, ExtractedItem
from rule_engine_governed.commands.list_instructions import ListInstructionsArgs, list_instructions
from rule_engine_governed.commands.rules import SaveRuleArgs, save_rule
from rule_engine_governed.commands.run_ruleset import RunRulesetArgs, run_ruleset
from rule_engine_governed.commands.seed_documents import SeedDocumentsArgs, seed_documents
from rule_engine_governed.samples import DEFAULT_PREFIX, SAMPLE_DOCUMENTS

RULES = Path(__file__).resolve().parent.parent / "rules"


def rule_file(name):
    return json.loads((RULES / f"{name}.json").read_text(encoding="utf-8"))


async def save_all(ctx, *names):
    for name in names:
        result = await save_rule(SaveRuleArgs.model_validate({"rule": rule_file(name)}), ctx)
        assert result.saved, (name, result.problems)


def answer(*values):
    return ExtractedBatch(items=[ExtractedItem(value=v) for v in values])


def test_every_sample_document_carries_free_text_that_names_the_holder():
    for document in SAMPLE_DOCUMENTS.values():
        assert isinstance(document["letter"], str) and document["letter"].strip()


async def test_the_sample_ai_rule_finds_the_misspelt_name_in_the_bank_statement(world, ctx):
    await seed_documents(SeedDocumentsArgs(), ctx)
    await save_all(ctx, "letter-name-match")
    # Paths sort as bank-statement, passport, utility-bill. A faithful model copies each name.
    world.llm.complete.return_value = answer("Jose Ruis", "José Ruiz", "jose  ruiz")
    report = await run_ruleset(RunRulesetArgs(), ctx)
    [row] = report.rules
    # Everything was verified, and the AI step still cannot decide: a person gets the suggestion.
    assert (report.outcome, row.outcome, row.suggested, row.unverified_documents) == ("needs_review",) * 2 + (False, [])
    assert [(e.path, e.problem) for e in report.evidence] == [
        (f"{DEFAULT_PREFIX}bank-statement.json", "AI suggestion: letter differs from the other documents")
    ]


async def test_the_sample_composed_rule_uses_rules_and_a_nested_verdict(world, ctx):
    await seed_documents(SeedDocumentsArgs(), ctx)
    await save_all(ctx, "name-match", "letter-name-match", "identity-check")
    world.llm.complete.return_value = answer("Jose Ruis", "José Ruiz", "jose  ruiz")
    report = await run_ruleset(RunRulesetArgs(rule_ids=["identity-check"]), ctx)
    [row] = report.rules
    assert [s.use for s in row.steps] == ["rule", "rule", "get-field", "texts-equal"]
    assert (row.outcome, report.outcome) == ("fail", "fail")  # the structured name check fails, deterministically
    assert world.llm.complete.await_count == 1


async def test_the_sample_composed_rule_asks_for_a_person_when_the_model_cannot_be_checked(world, ctx):
    await seed_documents(SeedDocumentsArgs(), ctx)
    await save_all(ctx, "name-match", "letter-name-match", "identity-check")
    world.llm.complete.side_effect = RuntimeError("no model")
    report = await run_ruleset(RunRulesetArgs(rule_ids=["letter-name-match"]), ctx)
    assert report.outcome == "needs_review" and report.rules[0].unverified_documents == [0, 1, 2]


async def test_the_catalogue_lists_the_ai_step_like_any_other_instruction(ctx):
    infos = {i.name: i for i in (await list_instructions(ListInstructionsArgs(), ctx)).instructions}
    info = infos["extract-entity"]
    assert info.inputs == ["values"] and info.parameters == ["entity"]
    assert info.outputs[:3] == ["values", "unverified", "model_calls"]
    assert info.description.startswith("Instruction:")
