"""run-ruleset: saved rules over a folder, with per-file evidence."""

from __future__ import annotations

import json
from uuid import uuid4

from rule_engine_documents.commands.rules import SaveRuleArgs, save_rule
from rule_engine_documents.commands.run_ruleset import RunRulesetArgs, run_ruleset
from rule_engine_documents.commands.seed_documents import SeedDocumentsArgs, seed_documents
from rule_engine_documents.models import Rule
from rule_engine_documents.samples import DEFAULT_PREFIX
from rule_engine_documents.store import rules_collection

BANK = f"{DEFAULT_PREFIX}bank-statement.json"
UTILITY = f"{DEFAULT_PREFIX}utility-bill.json"


async def _save(ctx, *rules):
    for rule in rules:
        assert (await save_rule(SaveRuleArgs.model_validate({"rule": rule}), ctx)).saved


async def _run(ctx, **kw):
    ctx.commands.calls.clear()
    return await run_ruleset(RunRulesetArgs(**kw), ctx)


async def test_evidence_names_the_right_file_and_a_readable_reason(ctx, rules):
    await seed_documents(SeedDocumentsArgs(), ctx)
    await _save(ctx, rules.name_match, rules.shape_check)
    report = await _run(ctx)
    assert report.passed is False
    assert report.prefix == DEFAULT_PREFIX
    assert report.documents == sorted(report.documents) and len(report.documents) == 3
    found = {(e.path, e.rule_id, e.step_id, e.problem) for e in report.evidence}
    assert found == {
        (BANK, "name-match", "same", "holder.name differs from the other documents"),
        (UTILITY, "shape-check", "shape", "address: expected string, got number"),
    }
    by_rule = {r.rule_id: r for r in report.rules}
    assert by_rule["name-match"].passed is False and by_rule["shape-check"].passed is False


async def test_a_missing_field_is_named_as_such(ctx, world, rules):
    world.files.store["d/a.json"] = json.dumps({"holder": {"name": "Ana"}})
    world.files.store["d/b.json"] = json.dumps({"holder": {}})
    await _save(ctx, rules.name_match)
    report = await _run(ctx, prefix="d/")
    reasons = {(e.path, e.problem) for e in report.evidence}
    assert ("d/b.json", "missing field holder.name") in reasons


async def test_a_clean_folder_passes_with_no_evidence(ctx, world, rules, docs):
    for i, doc in enumerate(docs.match):
        world.files.store[f"ok/{i}.json"] = json.dumps(doc)
    await _save(ctx, rules.name_match, rules.shape_check)
    report = await _run(ctx, prefix="ok/")
    assert report.passed is True
    assert report.evidence == [] and report.problems == []


async def test_documents_are_loaded_once_whatever_the_number_of_rules(ctx, rules):
    await seed_documents(SeedDocumentsArgs(), ctx)
    for count, rule_set in enumerate(
        ([rules.name_match], [rules.name_match, rules.shape_check], [rules.name_match, rules.shape_check, rules.both]),
        1,
    ):
        await _save(ctx, *rule_set)
        await _run(ctx)
        assert ctx.commands.names().count("load-documents") == 1
        assert len(rule_set) == count


async def test_dispatch_count_is_one_plus_every_step_of_every_rule(ctx, rules):
    await seed_documents(SeedDocumentsArgs(), ctx)
    chosen = [rules.name_match, rules.shape_check, rules.both]
    await _save(ctx, *chosen)
    await _run(ctx)
    assert len(ctx.commands.calls) == 1 + sum(len(r["steps"]) for r in chosen)
    assert ctx.commands.names()[0] == "load-documents"


async def test_the_same_dispatches_whatever_the_number_of_files(ctx, world, rules, docs):
    await _save(ctx, rules.name_match)
    for count in (3, 30):
        world.files.store = {f"many/{i:03}.json": json.dumps(docs.match[i % 3]) for i in range(count)}
        await _run(ctx, prefix="many/")
        assert len(ctx.commands.calls) == 1 + len(rules.name_match["steps"])


async def test_rule_ids_picks_a_subset(ctx, rules):
    await seed_documents(SeedDocumentsArgs(), ctx)
    await _save(ctx, rules.name_match, rules.shape_check)
    report = await _run(ctx, rule_ids=["shape-check"])
    assert [r.rule_id for r in report.rules] == ["shape-check"]
    assert {e.rule_id for e in report.evidence} == {"shape-check"}


async def test_an_unknown_rule_id_is_refused_before_anything_is_dispatched(ctx, rules):
    await seed_documents(SeedDocumentsArgs(), ctx)
    await _save(ctx, rules.name_match)
    report = await _run(ctx, rule_ids=["name-match", "nope"])
    assert report.passed is False and report.rules == []
    assert report.problems == ["No saved rule 'nope'."]
    assert ctx.commands.calls == []


async def test_all_and_any_verdicts_work_through_a_ruleset(ctx, world, rules):
    holders = [{"holder": {"name": "a", "id": "1"}}, {"holder": {"name": "a", "id": "9"}}]
    for i, doc in enumerate(holders):
        world.files.store[f"h/{i}.json"] = json.dumps(doc)
    await _save(ctx, rules.both, rules.either)
    report = await _run(ctx, prefix="h/")
    passed = {r.rule_id: r.passed for r in report.rules}
    assert passed == {"both-checks": False, "either-check": True}
    assert {(e.rule_id, e.path, e.step_id, e.problem) for e in report.evidence} == {
        (rule_id, "h/1.json", "same-id", "holder.id differs from the other documents")
        for rule_id in ("both-checks", "either-check")
    }


async def test_a_saved_rule_that_is_no_longer_valid_is_reported_not_crashed_on(ctx, rules):
    await seed_documents(SeedDocumentsArgs(), ctx)
    await _save(ctx, rules.shape_check)
    # Saved while valid, stale now: an instruction it names has since been removed.
    stale = Rule.model_validate(
        dict(rules.name_match, id="stale", steps=[dict(rules.name_match["steps"][0], use="gone")])
    )
    await rules_collection(ctx).save("stale", stale)
    report = await _run(ctx)
    by_rule = {r.rule_id: r for r in report.rules}
    assert by_rule["stale"].passed is False and by_rule["stale"].steps == []
    assert "no longer valid" in by_rule["stale"].problems[0]
    assert "unknown instruction 'gone'" in by_rule["stale"].problems[0]
    assert by_rule["shape-check"].steps, "the other rules still ran"
    assert report.passed is False
    assert any(p.startswith("stale:") for p in report.problems)


async def test_a_saved_rule_in_an_old_format_is_reported(ctx, rules):
    await seed_documents(SeedDocumentsArgs(), ctx)
    await ctx.storage.save("rules/old", {"junk": True}, scope="tenant")
    report = await _run(ctx)
    assert [r.rule_id for r in report.rules] == ["old"]
    assert "no longer fits" in report.rules[0].problems[0]
    assert report.passed is False


async def test_an_empty_folder_is_refused(ctx, rules):
    await _save(ctx, rules.name_match)
    report = await _run(ctx, prefix="empty/")
    assert report.passed is False and report.rules == []
    assert "No usable documents under 'empty/'" in report.problems[0]
    assert ctx.commands.names() == ["load-documents"]


async def test_no_saved_rules_is_refused_without_loading_anything(ctx):
    await seed_documents(SeedDocumentsArgs(), ctx)
    report = await _run(ctx)
    assert report.passed is False
    assert "no saved rules" in report.problems[0]
    assert ctx.commands.calls == []


async def test_a_file_that_is_not_an_object_fails_the_run_and_is_named(ctx, world, rules, docs):
    for i, doc in enumerate(docs.match):
        world.files.store[f"s/{i}.json"] = json.dumps(doc)
    world.files.store["s/list.json"] = "[1]"
    await _save(ctx, rules.name_match)
    report = await _run(ctx, prefix="s/")
    assert report.rules[0].passed is True
    assert report.passed is False
    assert report.problems == ["s/list.json: not a JSON object"]


async def test_rules_are_read_from_the_tenant_scope_only(world, rules):
    mine = world.ctx()
    await seed_documents(SeedDocumentsArgs(), mine)
    await _save(mine, rules.name_match)
    colleague = world.ctx(user=uuid4())
    assert len((await _run(colleague)).rules) == 1
    stranger = world.ctx(tenant=uuid4())
    assert "no saved rules" in (await _run(stranger)).problems[0]
