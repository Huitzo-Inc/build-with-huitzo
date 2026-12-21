"""Audit content, one result per rule per run, unique evidence, hash checks and composition corner cases."""

from __future__ import annotations

import json
from pathlib import Path

from rule_engine_governed.audit import LIST_CAP, digest, redact
from rule_engine_governed.commands.extract_entity import ExtractedBatch, ExtractedItem
from rule_engine_governed.commands.rules import RuleIdArgs, SaveRuleArgs, delete_rule, save_rule
from rule_engine_governed.commands.run_ruleset import RunRulesetArgs, run_ruleset
from rule_engine_governed.commands.runs import GetRunArgs, get_run
from rule_engine_governed.commands.seed_documents import SeedDocumentsArgs, seed_documents
from rule_engine_governed.composition import composition_problems
from rule_engine_governed.models import Rule, StoredRule
from rule_engine_governed.samples import DEFAULT_PREFIX
from rule_engine_governed.store import content_hash, rules_collection

RULES = Path(__file__).resolve().parent.parent / "rules"
# Paths sort as bank-statement, passport, utility-bill.
FAITHFUL = ExtractedBatch(items=[ExtractedItem(value=v) for v in ("Jose Ruis", "José Ruiz", "jose  ruiz")])


def sample(name):
    return json.loads((RULES / f"{name}.json").read_text(encoding="utf-8"))


async def save(ctx, rule):
    result = await save_rule(SaveRuleArgs.model_validate({"rule": rule}), ctx)
    assert result.saved, result.problems


def sub_rule_chain(rule_id, *used):
    steps = [{"id": f"s{n}", "use": "rule", "rule": r} for n, r in enumerate(used)]
    return Rule.model_validate(
        {"id": rule_id, "steps": steps, "verdict": {"all": [f"$s{n}.passed" for n in range(len(used))]}}
    )


# --- the record never holds document text or extracted values -----------------------------------


async def test_the_record_holds_digests_not_document_text_or_extracted_values(world, ctx):
    await seed_documents(SeedDocumentsArgs(), ctx)
    await save(ctx, sample("letter-name-match"))
    world.llm.complete.return_value = FAITHFUL
    report = await run_ruleset(RunRulesetArgs(), ctx)
    record = (await get_run(GetRunArgs(run_id=report.run_id), ctx)).run
    assert record is not None
    text = record.model_dump_json().lower()
    for leaked in ("ruiz", "ruis", "jose", "josé", "reforma", "welcome", "nautilus"):
        assert leaked not in text, leaked
    by_step = {s.step_id: s for s in record.steps}
    assert by_step["letters"].output["values"] == [digest(d) for d in _letters()]
    assert by_step["found"].output["values"] == [digest(v) for v in ("Jose Ruis", "José Ruiz", "jose  ruiz")]


def _letters():
    from rule_engine_governed.samples import SAMPLE_DOCUMENTS

    return [SAMPLE_DOCUMENTS[f"{n}.json"]["letter"] for n in ("bank-statement", "passport", "utility-bill")]


async def test_the_verdict_relevant_fields_stay_readable_in_the_record(world, ctx):
    await seed_documents(SeedDocumentsArgs(), ctx)
    await save(ctx, sample("letter-name-match"))
    world.llm.complete.return_value = FAITHFUL
    report = await run_ruleset(RunRulesetArgs(), ctx)
    record = (await get_run(GetRunArgs(run_id=report.run_id), ctx)).run
    assert record is not None
    same = next(s for s in record.steps if s.step_id == "same")
    assert same.output["equal"] is False and same.output["outliers"] == [0]
    found = next(s for s in record.steps if s.step_id == "found")
    assert found.output["unverified"] == []


async def test_an_ai_step_records_what_was_asked_and_digests_of_what_came_back(world, ctx):
    await seed_documents(SeedDocumentsArgs(), ctx)
    await save(ctx, sample("letter-name-match"))
    world.llm.complete.return_value = ExtractedBatch(
        items=[ExtractedItem(value=v) for v in ("Jose Ruis", "Maria Lopez", "jose  ruiz")]
    )
    report = await run_ruleset(RunRulesetArgs(), ctx)
    record = (await get_run(GetRunArgs(run_id=report.run_id), ctx)).run
    assert record is not None
    found = next(s for s in record.steps if s.step_id == "found")
    prompt = world.llm.complete.await_args.kwargs["prompt"]
    import hashlib

    assert found.ai is not None
    assert found.ai.entity == "the full name of the account holder" and found.ai.profile == "default"
    assert found.ai.prompt_sha256 == hashlib.sha256(prompt.encode()).hexdigest()
    assert found.ai.proposals == 3
    assert found.ai.proposal_digests == [digest(v) for v in ("Jose Ruis", "Maria Lopez", "jose  ruiz")]
    assert found.ai.verified_indexes == [0, 2]
    assert "prompt_sha256" not in found.output and "proposal_digests" not in found.output
    other = next(s for s in record.steps if s.step_id == "same")
    assert other.ai is None


def test_lists_in_a_recorded_output_are_capped_and_the_cut_is_named():
    kept, capped = redact({"values": ["x"] * (LIST_CAP + 50), "missing": list(range(LIST_CAP + 1)), "small": [1]})
    assert len(kept["values"]) == LIST_CAP and len(kept["missing"]) == LIST_CAP and kept["small"] == [1]
    assert capped == ["values", "missing"]
    assert redact({"values": ["x"] * LIST_CAP})[1] == []
    assert redact({"values": [None, "a"]})[0]["values"] == [None, digest("a")], "null stays null"


# --- one result per rule per run ------------------------------------------------------------------


async def run_all_four(ctx, order):
    return await run_ruleset(RunRulesetArgs(rule_ids=order), ctx)


async def test_a_rule_used_twice_in_one_run_runs_once_and_both_places_agree(world, ctx):
    await seed_documents(SeedDocumentsArgs(), ctx)
    for name in ("name-match", "letter-name-match", "identity-check"):
        await save(ctx, sample(name))
    for order in (["letter-name-match", "identity-check"], ["identity-check", "letter-name-match"]):
        world.llm.complete.reset_mock()
        world.llm.complete.return_value = FAITHFUL
        report = await run_all_four(ctx, order)
        assert world.llm.complete.await_count == 1, order
        direct = next(r for r in report.rules if r.rule_id == "letter-name-match")
        inside = next(r for r in report.rules if r.rule_id == "identity-check").steps[1].sub_report
        assert inside is not None and inside.model_dump() == direct.model_dump()
        record = (await get_run(GetRunArgs(run_id=report.run_id), ctx)).run
        assert record is not None and record.model_calls == 1
        assert sum(s.step_id == "found" for s in record.steps) == 1, "the shared rule's steps are recorded once"


# --- evidence is unique, and says when it came through another rule ------------------------------


async def test_evidence_has_one_line_per_finding_and_names_the_parent_when_it_came_through_one(world, ctx):
    await seed_documents(SeedDocumentsArgs(), ctx)
    for name in ("name-match", "shape-check", "letter-name-match", "identity-check"):
        await save(ctx, sample(name))
    world.llm.complete.return_value = FAITHFUL
    report = await run_ruleset(RunRulesetArgs(), ctx)
    keys = [(e.rule_id, e.path, e.problem) for e in report.evidence]
    assert len(keys) == len(set(keys))
    bank = f"{DEFAULT_PREFIX}bank-statement.json"
    name_match = [e for e in report.evidence if e.rule_id == "name-match" and e.path == bank]
    assert len(name_match) == 1 and name_match[0].via is None, "it was also run directly, so it needs no 'via'"
    only_parent = await run_ruleset(RunRulesetArgs(rule_ids=["identity-check"]), ctx)
    via = [e for e in only_parent.evidence if e.rule_id == "name-match"]
    assert [(e.path, e.via) for e in via] == [(bank, "identity-check")]


# --- the three corners the reviewer deleted without a failure -------------------------------------


async def test_a_rule_reached_two_ways_is_listed_once_in_used_rules(world, ctx):
    for rule in (
        sample("name-match"),
        {"id": "mid", "steps": [{"id": "s", "use": "rule", "rule": "name-match"}], "verdict": "$s.passed"},
        {
            "id": "top",
            "steps": [{"id": "a", "use": "rule", "rule": "mid"}, {"id": "b", "use": "rule", "rule": "name-match"}],
            "verdict": {"all": ["$a.passed", "$b.passed"]},
        },
    ):
        await save(ctx, rule)
    world.files.store["d/a.json"] = json.dumps({"holder": {"name": "Ana"}})
    report = await run_ruleset(RunRulesetArgs(prefix="d/", rule_ids=["top"]), ctx)
    record = (await get_run(GetRunArgs(run_id=report.run_id), ctx)).run
    assert record is not None
    assert [u.rule_id for u in record.rules[0].used_rules] == ["mid", "name-match"]


def test_the_same_loop_reached_by_two_paths_is_reported_once():
    known = {r.id: r for r in (sub_rule_chain("x", "z"), sub_rule_chain("z", "x"), sub_rule_chain("y", "x"))}
    problems = composition_problems(sub_rule_chain("r", "x", "y"), known)
    assert [p for p in problems if "loop" in p] == ["Rules form a loop: x -> z -> x."]


def test_the_rule_being_saved_wins_over_the_stored_copy_with_its_id():
    stored = {r.id: r for r in (sub_rule_chain("a", "b"), sub_rule_chain("b", "a"))}  # a stale, looping pair
    replacement = Rule.model_validate(
        {"id": "a", "steps": [{"id": "g", "use": "get-field", "with": {"path": "x"}, "input": {"records": "$documents"}},
                              {"id": "t", "use": "texts-equal", "input": {"values": "$g.values"}}], "verdict": "$t.equal"}
    )  # fmt: skip
    assert composition_problems(replacement, stored) == []


# --- integrity ----------------------------------------------------------------------------------


async def put_with_wrong_hash(ctx, rule_json):
    rule = Rule.model_validate(rule_json)
    await rules_collection(ctx).save(rule.id, StoredRule(rule=rule, version=1, hash=content_hash(rule)[::-1]))


async def test_a_rule_whose_content_does_not_match_its_hash_is_reported_and_not_run(world, ctx, rules):
    await save(ctx, rules.shape_check)
    await put_with_wrong_hash(ctx, rules.name_match)
    world.files.store["d/a.json"] = json.dumps({"holder": {"name": "Ana", "id": "1"}, "address": "x", "amount": 1})
    ctx.commands.calls.clear()
    report = await run_ruleset(RunRulesetArgs(prefix="d/"), ctx)
    by_rule = {r.rule_id: r for r in report.rules}
    assert by_rule["name-match"].outcome == "fail" and by_rule["name-match"].steps == []
    assert "does not match its recorded hash" in by_rule["name-match"].problems[0]
    assert by_rule["shape-check"].steps, "other rules still run"
    assert "normalize-text" not in ctx.commands.names(), "the rule that failed its check dispatched nothing"
    assert (report.outcome, report.passed) == ("fail", False)


async def test_a_sub_rule_that_fails_its_integrity_check_stops_the_parent(world, ctx, rules):
    await put_with_wrong_hash(ctx, rules.name_match)
    parent = Rule.model_validate(
        {"id": "identity", "steps": [{"id": "s", "use": "rule", "rule": "name-match"}], "verdict": "$s.passed"}
    )
    await rules_collection(ctx).save("identity", StoredRule(rule=parent, version=1, hash=content_hash(parent)))
    world.files.store["d/a.json"] = json.dumps({"holder": {"name": "Ana"}})
    report = await run_ruleset(RunRulesetArgs(prefix="d/", rule_ids=["identity"]), ctx)
    assert (report.outcome, report.rules[0].steps) == ("fail", [])
    assert "integrity check" in report.rules[0].problems[0]


async def test_delete_is_refused_when_a_saved_rule_cannot_be_read(ctx, rules):
    await save(ctx, rules.name_match)
    await ctx.storage.save("rules/old", {"junk": True}, scope="tenant")
    refused = await delete_rule(RuleIdArgs(rule_id="name-match"), ctx)
    assert refused.deleted is False and "cannot be read" in refused.problems[0] and "old" in refused.problems[0]
    assert await rules_collection(ctx).exists("name-match")


def test_unique_keeps_the_first_line_and_drops_via_only_when_a_direct_run_exists():
    from rule_engine_governed.evidence import unique
    from rule_engine_governed.models import Evidence

    def line(via, problem="differs", path="p"):
        return Evidence(path=path, rule_id="r", step_id="s", problem=problem, via=via)

    assert unique([line(None), line("parent")]) == [line(None)]
    assert unique([line("parent"), line(None)]) == [line(None)]
    assert unique([line("a"), line("b")]) == [line("a")]
    assert unique([line(None), line(None, problem="other")]) == [line(None), line(None, problem="other")]
    assert unique([line(None), line(None, path="q")]) == [line(None), line(None, path="q")]


async def test_a_rule_that_needs_review_is_a_known_true_leaf_for_the_parent(world, ctx):
    letter = sample("letter-name-match")
    await save(ctx, letter)
    parent = {
        "id": "flagged",
        "steps": [{"id": "letter", "use": "rule", "rule": "letter-name-match"}],
        "verdict": {"not": "$letter.needs_review"},
    }
    await save(ctx, parent)
    world.files.store["d/a.json"] = json.dumps({"letter": "Name: Ana Ruiz"})
    world.llm.complete.return_value = ExtractedBatch(items=[ExtractedItem(value="Ana Ruiz")])
    report = await run_ruleset(RunRulesetArgs(prefix="d/", rule_ids=["flagged"]), ctx)
    assert report.rules[0].steps[0].output == {"passed": False, "needs_review": True}
    assert report.outcome == "fail", "needs_review is a known fact, so the parent is decided without a person"
