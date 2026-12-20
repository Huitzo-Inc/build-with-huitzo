"""failing_documents is model-proof; the audit record names model errors and never echoes step errors."""

from __future__ import annotations

import json
from pathlib import Path

from rule_engine_governed.audit import LIST_CAP, _ai, digest, scrub
from rule_engine_governed.commands.extract_entity import ExtractedBatch, ExtractedItem
from rule_engine_governed.commands.rules import SaveRuleArgs, save_rule
from rule_engine_governed.commands.run_ruleset import RunRulesetArgs, run_ruleset
from rule_engine_governed.commands.runs import GetRunArgs, get_run
from rule_engine_governed.commands.seed_documents import SeedDocumentsArgs, seed_documents

RULES = Path(__file__).resolve().parent.parent / "rules"


def sample(name):
    return json.loads((RULES / f"{name}.json").read_text(encoding="utf-8"))


async def save(ctx, rule):
    assert (await save_rule(SaveRuleArgs.model_validate({"rule": rule}), ctx)).saved


def batch(*values):
    return ExtractedBatch(items=[ExtractedItem(value=v) for v in values])


# Paths sort as bank-statement, passport, utility-bill.
MODELS = {
    "honest": batch("Jose Ruis", "José Ruiz", "jose  ruiz"),
    "copied": batch("José Ruiz", "José Ruiz", "José Ruiz"),
    "wrong-count": batch("José Ruiz"),
    "error": RuntimeError("model unavailable"),
}


async def run(world, ctx, model, *rule_ids):
    world.llm.complete.reset_mock()
    if isinstance(model, Exception):
        world.llm.complete.side_effect = model
    else:
        world.llm.complete.side_effect = None
        world.llm.complete.return_value = model
    return await run_ruleset(RunRulesetArgs(rule_ids=list(rule_ids)), ctx)


async def seeded(ctx):
    await seed_documents(SeedDocumentsArgs(), ctx)
    for name in ("name-match", "letter-name-match", "identity-check"):
        await save(ctx, sample(name))


async def test_model_output_cannot_change_which_documents_fail_deterministically(world, ctx):
    await seeded(ctx)
    failing: dict[str, set[tuple[int, ...]]] = {"identity-check": set(), "letter-name-match": set()}
    suggested: dict[str, dict[str, list[int]]] = {"identity-check": {}, "letter-name-match": {}}
    for label, model in MODELS.items():
        report = await run(world, ctx, model, "identity-check", "letter-name-match")
        for row in report.rules:
            failing[row.rule_id].add(tuple(row.failing_documents))
            suggested[row.rule_id][label] = row.suggested_documents
    assert failing["identity-check"] == {(0,)}, "the structured name check alone fails the bank statement"
    assert failing["letter-name-match"] == {()}, "a rule that rests only on the model has no deterministic findings"
    letter = suggested["letter-name-match"]
    assert letter["honest"] == [0] and letter["error"] == [0, 1, 2] and letter["copied"] != letter["honest"]
    assert suggested["identity-check"]["error"] != suggested["identity-check"]["honest"]


async def test_a_sub_rules_split_is_carried_up_unchanged(world, ctx):
    await seeded(ctx)
    report = await run(world, ctx, MODELS["error"], "identity-check")
    [row] = report.rules
    assert row.failing_documents == [0] and row.suggested_documents == [1, 2]


# --- audit: AI entry --------------------------------------------------------------------------


def test_the_ai_entry_flags_every_list_it_cut():
    n = LIST_CAP + 5
    ai = _ai(
        {"values": ["x"] * n, "unverified": [], "proposal_digests": ["d"] * n, "proposals": n, "profile": "default"},
        {"entity": "e"},
    )
    assert len(ai.proposal_digests) == LIST_CAP and len(ai.verified_indexes) == LIST_CAP
    assert ai.capped == ["proposal_digests", "verified_indexes"]
    small = _ai({"values": ["x"], "unverified": [], "proposal_digests": ["d"]}, {"entity": "e"})
    assert small.capped == []


async def test_a_model_that_raises_is_recorded_by_exception_type_only_and_worded_differently(world, ctx):
    await seeded(ctx)
    secret = "temperature is not supported for José Ruiz"
    report = await run(world, ctx, TypeError(secret), "letter-name-match")
    record = (await get_run(GetRunArgs(run_id=report.run_id), ctx)).run
    assert record is not None
    found = next(s for s in record.steps if s.step_id == "found")
    assert found.ai is not None and found.ai.model_error == "TypeError"
    assert "temperature is not supported" not in record.model_dump_json()
    assert {e.problem for e in report.evidence} == {
        "letter: the model could not be used (TypeError), so the value was not checked."
    }
    assert found.ai.proposals == 0 and "model_error" not in found.output


async def test_a_value_not_found_in_the_text_is_not_called_a_model_error(world, ctx):
    await seeded(ctx)
    report = await run(world, ctx, MODELS["copied"], "letter-name-match")
    record = (await get_run(GetRunArgs(run_id=report.run_id), ctx)).run
    assert record is not None
    found = next(s for s in record.steps if s.step_id == "found")
    assert found.ai is not None and found.ai.model_error is None
    assert any("could not verify the extracted value" in e.problem for e in report.evidence)


# --- audit: step errors -------------------------------------------------------------------------


async def test_a_failed_step_is_recorded_by_type_and_digest_not_by_message(world, ctx):
    await seeded(ctx)
    real = ctx.commands.execute
    message = "invalid value 'José Ruiz' at index 1"

    async def failing(name, args):
        if name == "texts-equal":
            raise ValueError(message)
        return await real(name, args)

    ctx.commands.execute = failing
    report = await run_ruleset(RunRulesetArgs(rule_ids=["name-match"]), ctx)
    assert any("José Ruiz" in p for p in report.problems), "the live report still explains the failure"
    record = (await get_run(GetRunArgs(run_id=report.run_id), ctx)).run
    assert record is not None
    dump = record.model_dump_json().lower()
    assert "ruiz" not in dump and "invalid value" not in dump
    bad = next(s for s in record.steps if s.step_id == "same")
    assert bad.ok is False and bad.output == {"error_type": "ValueError", "error_sha256": digest(message)}
    assert any("failed: ValueError (message sha256" in p for p in record.problems)
    assert record.rules[0].problems and "ruiz" not in " ".join(record.rules[0].problems).lower()


def test_scrub_keeps_prefix_and_type_and_leaves_other_problems_alone():
    text = "r: Step 's' (texts-equal) failed: ValueError: bad 'x'\nsecond line"
    assert (
        scrub(text)
        == f"r: Step 's' (texts-equal) failed: ValueError (message sha256 {digest(text.split('ValueError: ')[1])})"
    )
    assert scrub("d/a.json: not a JSON object") == "d/a.json: not a JSON object"
