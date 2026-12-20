"""Rule versions and the audit record written for every run."""

from __future__ import annotations

import copy
import hashlib
import json
from datetime import UTC, datetime

import pytest

from rule_engine_governed import runtime
from rule_engine_governed.audit import digest
from rule_engine_governed.commands.extract_entity import ExtractedBatch, ExtractedItem
from rule_engine_governed.commands.load_documents import digest_of
from rule_engine_governed.commands.rules import ListRulesArgs, RuleIdArgs, SaveRuleArgs, get_rule, list_rules, save_rule
from rule_engine_governed.commands.run_ruleset import RunRulesetArgs, run_ruleset
from rule_engine_governed.commands.runs import GetRunArgs, ListRunsArgs, get_run, list_runs
from rule_engine_governed.models import Rule
from rule_engine_governed.store import runs_collection

DOCS = {
    "a": {"holder": {"name": "José Ruiz", "id": "A-1"}, "letter": "I, José Ruiz, confirm."},
    "b": {"holder": {"name": "jose ruiz", "id": "A-1"}, "letter": "Holder: jose ruiz"},
}


async def save(ctx, rule):
    return await save_rule(SaveRuleArgs.model_validate({"rule": rule}), ctx)


def put(world, docs=DOCS):
    for name, doc in docs.items():
        world.files.store[f"d/{name}.json"] = json.dumps(doc)


@pytest.fixture()
def fixed(monkeypatch):
    """A clock that ticks one second per call and ids run-1, run-2, ..."""
    ticks = iter(range(1, 1000))
    ids = iter(f"run-{n}" for n in range(1, 1000))
    monkeypatch.setattr(runtime, "now_utc", lambda: datetime(2026, 1, 1, 0, 0, next(ticks), tzinfo=UTC))
    monkeypatch.setattr(runtime, "new_run_id", lambda: next(ids))


# --- versions ---------------------------------------------------------------


async def test_the_first_save_is_version_one_with_a_hash_of_its_canonical_json(ctx, rules):
    result = await save(ctx, rules.name_match)
    assert (result.version, result.replaced) == (1, False)
    expected = hashlib.sha256(
        json.dumps(
            Rule.model_validate(rules.name_match).model_dump(mode="json", by_alias=True, exclude_defaults=True),
            sort_keys=True,
            separators=(",", ":"),
            ensure_ascii=False,
        ).encode()
    ).hexdigest()
    assert result.hash == expected


async def test_saving_identical_content_does_not_bump_the_version(ctx, rules):
    first = await save(ctx, rules.name_match)
    again = await save(ctx, rules.name_match)
    assert (again.version, again.hash, again.replaced) == (1, first.hash, True)


async def test_key_order_and_formatting_do_not_change_the_hash(ctx, rules):
    first = await save(ctx, rules.name_match)
    shuffled = {k: rules.name_match[k] for k in reversed(list(rules.name_match))}
    shuffled["steps"] = [dict(reversed(list(s.items()))) for s in shuffled["steps"]]
    again = await save(ctx, shuffled)
    assert (again.version, again.hash) == (1, first.hash)


async def test_a_change_bumps_the_version_and_changes_the_hash(ctx, rules):
    first = await save(ctx, rules.name_match)
    changed = copy.deepcopy(rules.name_match)
    changed["description"] = "Reworded"
    second = await save(ctx, changed)
    assert (second.version, second.replaced) == (2, True) and second.hash != first.hash
    third = await save(ctx, rules.name_match)  # back to the original content is still a new version
    assert third.version == 3 and third.hash == first.hash


async def test_get_and_list_show_the_version(ctx, rules):
    await save(ctx, rules.name_match)
    changed = rules.name_match | {"description": "Reworded"}
    saved = await save(ctx, changed)
    got = await get_rule(RuleIdArgs(rule_id="name-match"), ctx)
    assert (got.version, got.hash) == (2, saved.hash)
    [row] = (await list_rules(ListRulesArgs(), ctx)).rules
    assert row.version == 2


async def test_a_refused_save_does_not_touch_the_stored_version(ctx, rules):
    await save(ctx, rules.name_match)
    bad = rules.name_match | {"verdict": "$ghost.equal"}
    assert (await save(ctx, bad)).saved is False
    assert (await get_rule(RuleIdArgs(rule_id="name-match"), ctx)).version == 1


# --- audit ------------------------------------------------------------------


async def run(ctx, *ids):
    return await run_ruleset(RunRulesetArgs(prefix="d/", rule_ids=list(ids)), ctx)


async def test_every_run_writes_one_record_and_returns_its_id(world, ctx, rules, fixed):
    put(world)
    await save(ctx, rules.name_match)
    report = await run(ctx, "name-match")
    assert report.run_id == "run-1"
    got = await get_run(GetRunArgs(run_id="run-1"), ctx)
    assert got.found and got.run is not None
    record = got.run
    assert record.started_at == "2026-01-01T00:00:01+00:00"
    assert record.prefix == "d/" and record.outcome == "pass" and record.problems == []
    assert [d.path for d in record.documents] == ["d/a.json", "d/b.json"]
    assert [d.sha256 for d in record.documents] == [digest_of(DOCS["a"]), digest_of(DOCS["b"])]
    [rule] = record.rules
    stored = await get_rule(RuleIdArgs(rule_id="name-match"), ctx)
    assert (rule.rule_id, rule.version, rule.hash, rule.outcome) == ("name-match", 1, stored.hash, "pass")
    assert [(s.rule_id, s.step_id, s.use) for s in record.steps] == [
        ("name-match", "names", "get-field"),
        ("name-match", "clean", "normalize-text"),
        ("name-match", "same", "texts-equal"),
    ]
    assert record.steps[0].fixed_parameters == {"path": "holder.name"}
    assert record.steps[0].output["values"] == [digest("José Ruiz"), digest("jose ruiz")]
    assert (record.model_called, record.model_calls) == (False, 0)


async def test_the_record_says_whether_and_how_often_the_model_was_called(world, ctx, fixed):
    import pathlib

    put(world)
    letter = json.loads((pathlib.Path(__file__).parent.parent / "rules" / "letter-name-match.json").read_text())
    await save(ctx, letter)
    world.llm.complete.return_value = ExtractedBatch(
        items=[ExtractedItem(value="José Ruiz"), ExtractedItem(value="jose ruiz")]
    )
    report = await run(ctx, "letter-name-match")
    record = (await get_run(GetRunArgs(run_id=report.run_id), ctx)).run
    assert record is not None
    assert (record.model_called, record.model_calls) == (True, 1)
    [found] = [s for s in record.steps if s.use == "extract-entity"]
    assert found.model_calls == 1 and found.fixed_parameters == {"entity": "the full name of the account holder"}
    assert found.output["unverified"] == [] and "model_calls" not in found.output


async def test_sub_rules_are_recorded_with_their_own_version_hash_and_steps(world, ctx, rules, fixed):
    put(world)
    await save(ctx, rules.name_match)
    composed = {"id": "identity", "steps": [{"id": "n", "use": "rule", "rule": "name-match"}], "verdict": "$n.passed"}
    await save(ctx, composed)
    await save(ctx, rules.name_match | {"description": "v2"})  # name-match is now version 2
    report = await run(ctx, "identity")
    record = (await get_run(GetRunArgs(run_id=report.run_id), ctx)).run
    assert record is not None
    [rule] = record.rules
    name_hash = (await get_rule(RuleIdArgs(rule_id="name-match"), ctx)).hash
    assert [(u.rule_id, u.version, u.hash) for u in rule.used_rules] == [("name-match", 2, name_hash)]
    assert [(s.rule_id, s.step_id) for s in record.steps] == [
        ("identity", "n"),
        ("name-match", "names"),
        ("name-match", "clean"),
        ("name-match", "same"),
    ]
    assert record.steps[0].use == "rule" and record.steps[0].fixed_parameters == {"rule": "name-match"}


async def test_document_digests_are_stable_for_identical_content_and_change_with_the_content(world, ctx, rules, fixed):
    put(world)
    await save(ctx, rules.name_match)
    first = await run(ctx, "name-match")
    world.files.store["d/a.json"] = json.dumps(DOCS["a"], indent=4)  # same content, different formatting
    second = await run(ctx, "name-match")
    world.files.store["d/b.json"] = json.dumps(DOCS["b"] | {"holder": {"name": "jose ruiz!", "id": "A-1"}})
    third = await run(ctx, "name-match")
    digests = []
    for report in (first, second, third):
        record = (await get_run(GetRunArgs(run_id=report.run_id), ctx)).run
        assert record is not None
        digests.append([d.sha256 for d in record.documents])
    assert digests[0] == digests[1]
    assert digests[2][0] == digests[0][0] and digests[2][1] != digests[0][1]


async def test_get_run_and_list_runs_round_trip_newest_first(world, ctx, rules, fixed):
    put(world)
    await save(ctx, rules.name_match)
    ids = [(await run(ctx, "name-match")).run_id for _ in range(3)]
    assert ids == ["run-1", "run-2", "run-3"]
    listed = await list_runs(ListRunsArgs(), ctx)
    assert [r.run_id for r in listed.runs] == ["run-3", "run-2", "run-1"]
    assert all((r.outcome, r.documents, r.prefix, r.model_calls) == ("pass", 2, "d/", 0) for r in listed.runs)
    assert listed.runs[0].started_at == "2026-01-01T00:00:03+00:00"
    missing = await get_run(GetRunArgs(run_id="nope"), ctx)
    assert (missing.found, missing.run) == (False, None)
    assert (await get_run(GetRunArgs(run_id="../x"), ctx)).problems


async def test_runs_are_per_tenant(world, ctx, rules, fixed):
    from uuid import uuid4

    put(world)
    await save(ctx, rules.name_match)
    await run(ctx, "name-match")
    other = world.ctx(tenant=uuid4())
    assert (await list_runs(ListRunsArgs(), other)).runs == []


async def test_a_failing_run_is_audited_too_with_its_problems(world, ctx, rules, fixed):
    put(world, DOCS | {"c": {"holder": {"name": "Other", "id": "A-1"}, "letter": "x"}})
    await save(ctx, rules.name_match)
    report = await run(ctx, "name-match")
    record = (await get_run(GetRunArgs(run_id=report.run_id), ctx)).run
    assert record is not None and record.outcome == "fail"
    assert record.rules[0].outcome == "fail"


async def test_if_the_audit_record_cannot_be_written_the_run_is_not_a_pass(world, ctx, rules, fixed, monkeypatch):
    put(world)
    await save(ctx, rules.name_match)

    async def broken(self, key, value):
        raise OSError("storage down")

    monkeypatch.setattr(type(runs_collection(ctx)), "save", broken)
    report = await run(ctx, "name-match")
    assert (report.outcome, report.passed, report.run_id) == ("fail", False, None)
    assert any("audit record could not be written" in p for p in report.problems)
    assert report.rules[0].outcome == "pass", "the rule's own result is reported as it was"


async def test_a_refused_run_writes_no_record(world, ctx, fixed):
    report = await run_ruleset(RunRulesetArgs(prefix="d/", rule_ids=["ghost"]), ctx)
    assert (report.outcome, report.run_id) == ("fail", None)
    assert (await list_runs(ListRunsArgs(), ctx)).runs == []
