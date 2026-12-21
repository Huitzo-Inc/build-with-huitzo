"""Saved rules: refuse invalid ones, store per tenant, round trip."""

from __future__ import annotations

from uuid import uuid4

from rule_engine_documents.commands.rules import (
    ListRulesArgs,
    RuleIdArgs,
    SaveRuleArgs,
    delete_rule,
    get_rule,
    list_rules,
    save_rule,
)


def _save(rule):
    return SaveRuleArgs.model_validate({"rule": rule})


async def test_a_valid_rule_is_saved_then_listed_and_read_back_as_the_json_a_person_wrote(ctx, rules):
    result = await save_rule(_save(rules.name_match), ctx)
    assert (result.saved, result.replaced, result.problems) == (True, False, [])
    listed = await list_rules(ListRulesArgs(), ctx)
    assert [(r.id, r.description) for r in listed.rules] == [("name-match", rules.name_match["description"])]
    got = await get_rule(RuleIdArgs(rule_id="name-match"), ctx)
    assert got.found is True
    assert got.rule == rules.name_match  # 'with' (not 'with_') survives the round trip


async def test_a_verdict_group_survives_the_round_trip(ctx, rules):
    await save_rule(_save(rules.both), ctx)
    got = await get_rule(RuleIdArgs(rule_id="both-checks"), ctx)
    assert got.rule == rules.both


async def test_saving_again_replaces_and_says_so(ctx, rules):
    await save_rule(_save(rules.name_match), ctx)
    again = await save_rule(_save(dict(rules.name_match, description="changed")), ctx)
    assert again.replaced is True
    assert (await get_rule(RuleIdArgs(rule_id="name-match"), ctx)).rule["description"] == "changed"
    assert len((await list_rules(ListRulesArgs(), ctx)).rules) == 1


async def test_an_invalid_rule_is_refused_and_nothing_is_stored(ctx, rules):
    bad = dict(rules.name_match, verdict="$same.outliers")
    result = await save_rule(_save(bad), ctx)
    assert result.saved is False
    assert "must be a boolean field" in result.problems[0]
    assert (await list_rules(ListRulesArgs(), ctx)).rules == []
    assert await ctx.storage.list("", scope="tenant") == []


async def test_delete_removes_the_rule_and_reports_whether_it_existed(ctx, rules):
    await save_rule(_save(rules.name_match), ctx)
    assert (await delete_rule(RuleIdArgs(rule_id="name-match"), ctx)).deleted is True
    assert (await delete_rule(RuleIdArgs(rule_id="name-match"), ctx)).deleted is False
    assert (await get_rule(RuleIdArgs(rule_id="name-match"), ctx)).found is False


async def test_a_missing_or_malformed_id_is_not_found_not_a_crash(ctx):
    assert (await get_rule(RuleIdArgs(rule_id="nope"), ctx)).found is False
    assert (await get_rule(RuleIdArgs(rule_id="../etc"), ctx)).found is False
    assert (await delete_rule(RuleIdArgs(rule_id="a/b"), ctx)).deleted is False


async def test_the_hub_returns_qualified_keys_and_the_listing_still_gives_plain_ids(ctx, rules):
    await save_rule(_save(rules.name_match), ctx)
    raw = await ctx.storage.list("rules/", scope="tenant")
    assert raw and raw[0].startswith("tenant:") and raw[0].endswith("rules/name-match")
    assert [r.id for r in (await list_rules(ListRulesArgs(), ctx)).rules] == ["name-match"]


async def test_rules_are_scoped_to_the_tenant_not_the_user(world, rules):
    mine = world.ctx()
    await save_rule(_save(rules.name_match), mine)
    colleague = world.ctx(user=uuid4())  # same tenant, another user
    stranger = world.ctx(tenant=uuid4())  # another tenant
    assert [r.id for r in (await list_rules(ListRulesArgs(), colleague)).rules] == ["name-match"]
    assert (await list_rules(ListRulesArgs(), stranger)).rules == []
    assert (await get_rule(RuleIdArgs(rule_id="name-match"), stranger)).found is False
    assert (await delete_rule(RuleIdArgs(rule_id="name-match"), stranger)).deleted is False
    assert (await get_rule(RuleIdArgs(rule_id="name-match"), mine)).found is True


async def test_a_bad_rule_id_is_refused_by_every_command_without_an_exception(ctx, rules):
    for bad in ("abc\n", "x" * 300, "../x"):
        saved = await save_rule(_save(dict(rules.name_match, id=bad)), ctx)
        assert saved.saved is False and "Rule id" in saved.problems[0]
        got = await get_rule(RuleIdArgs(rule_id=bad), ctx)
        assert got.found is False and "is not a valid rule id" in got.problems[0]
        gone = await delete_rule(RuleIdArgs(rule_id=bad), ctx)
        assert gone.deleted is False and "is not a valid rule id" in gone.problems[0]
    assert await ctx.storage.list("", scope="tenant") == []


async def test_the_longest_allowed_id_is_accepted(ctx, rules):
    assert (await save_rule(_save(dict(rules.name_match, id="a" * 64)), ctx)).saved is True
    assert (await save_rule(_save(dict(rules.name_match, id="a" * 65)), ctx)).saved is False


async def test_list_rules_still_lists_a_rule_saved_in_an_older_format(ctx, rules):
    await save_rule(_save(rules.name_match), ctx)
    await ctx.storage.save("rules/old", {"junk": True}, scope="tenant")
    listed = {r.id: r.description for r in (await list_rules(ListRulesArgs(), ctx)).rules}
    assert listed["name-match"] == rules.name_match["description"]
    assert listed["old"].startswith("(unreadable")
    got = await get_rule(RuleIdArgs(rule_id="old"), ctx)
    assert got.found is False and got.problems == ["The saved rule no longer fits the rule format."]
