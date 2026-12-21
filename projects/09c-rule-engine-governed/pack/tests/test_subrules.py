"""Rules built from rules: a 'rule' step runs another saved rule over the same documents."""

from __future__ import annotations

import json

from rule_engine_governed.commands.rules import RuleIdArgs, SaveRuleArgs, delete_rule, save_rule
from rule_engine_governed.commands.run_ruleset import RunRulesetArgs, run_ruleset
from rule_engine_governed.composition import MAX_RULE_DEPTH
from rule_engine_governed.models import StoredRule
from rule_engine_governed.store import content_hash, rules_collection


def composed(rule_id, *used, verdict=None):
    """A rule whose steps each run one saved rule."""
    steps = [{"id": f"s{n}", "use": "rule", "rule": r} for n, r in enumerate(used)]
    return {"id": rule_id, "steps": steps, "verdict": verdict or {"all": [f"$s{n}.passed" for n in range(len(used))]}}


async def save(ctx, rule):
    return await save_rule(SaveRuleArgs.model_validate({"rule": rule}), ctx)


async def run(ctx, world, docs, *rule_ids):
    for n, record in enumerate(docs):
        world.files.store[f"d/{n}.json"] = json.dumps(record)
    ctx.commands.calls.clear()
    return await run_ruleset(RunRulesetArgs(prefix="d/", rule_ids=list(rule_ids)), ctx)


async def test_a_composed_rule_passes_when_the_rule_it_runs_passes(ctx, world, rules, docs):
    await save(ctx, rules.name_match)
    assert (await save(ctx, composed("identity", "name-match"))).saved
    report = await run(ctx, world, docs.match, "identity")
    assert (report.outcome, report.passed, report.problems) == ("pass", True, [])
    [step] = report.rules[0].steps
    assert step.use == "rule" and step.output == {"passed": True, "needs_review": False}
    assert step.sub_report is not None and step.sub_report.rule_id == "name-match"


async def test_a_composed_rule_fails_when_the_rule_it_runs_fails_and_evidence_points_at_the_file(
    ctx, world, rules, docs
):
    await save(ctx, rules.name_match)
    await save(ctx, composed("identity", "name-match"))
    report = await run(ctx, world, docs.mismatch, "identity")
    assert (report.outcome, report.passed) == ("fail", False)
    assert [(e.path, e.rule_id, e.step_id, e.problem) for e in report.evidence] == [
        ("d/2.json", "name-match", "same", "holder.name differs from the other documents")
    ]


async def test_the_sub_rule_runs_its_own_steps_as_normal_dispatches_not_a_dispatch_of_run_ruleset(
    ctx, world, rules, docs
):
    await save(ctx, rules.name_match)
    await save(ctx, composed("identity", "name-match"))
    await run(ctx, world, docs.match, "identity")
    assert ctx.commands.names() == ["load-documents", "get-field", "normalize-text", "texts-equal"]


async def test_a_step_can_run_the_same_sub_rule_in_two_rules_without_confusing_them(ctx, world, rules, docs):
    await save(ctx, rules.name_match)
    await save(ctx, rules.shape_check)
    await save(ctx, composed("both", "name-match", "shape-check"))
    report = await run(ctx, world, docs.match, "both")
    [row] = report.rules
    assert [s.sub_report.rule_id for s in row.steps if s.sub_report] == ["name-match", "shape-check"]


async def test_saving_refuses_a_rule_that_is_not_saved_yet(ctx):
    result = await save(ctx, composed("identity", "ghost"))
    assert result.saved is False
    assert any("no saved rule 'ghost'" in p for p in result.problems)
    assert await rules_collection(ctx).exists("identity") is False


async def test_a_rule_step_needs_a_rule_and_takes_no_parameters(ctx, rules):
    await save(ctx, rules.name_match)
    bare = {"id": "x", "steps": [{"id": "s", "use": "rule"}], "verdict": "$s.passed"}
    assert any("needs 'rule'" in p for p in (await save(ctx, bare)).problems)
    extra = {
        "id": "x",
        "steps": [{"id": "s", "use": "rule", "rule": "name-match", "with": {"a": 1}}],
        "verdict": "$s.passed",
    }
    assert any("takes no 'with' or 'input'" in p for p in (await save(ctx, extra)).problems)


async def test_a_rule_step_exposes_only_passed_and_needs_review(ctx, rules):
    await save(ctx, rules.name_match)
    bad = composed("x", "name-match", verdict="$s0.equal")
    assert any("has no output 'equal'" in p for p in (await save(ctx, bad)).problems)


async def test_a_rule_cannot_run_itself(ctx):
    result = await save(ctx, composed("a", "a"))
    assert result.saved is False
    assert any("loop: a -> a" in p for p in result.problems)


async def test_a_loop_of_two_is_refused_at_save(ctx, rules):
    await save(ctx, rules.name_match)
    assert (await save(ctx, composed("a", "name-match"))).saved
    assert (await save(ctx, composed("b", "a"))).saved
    closing = await save(ctx, composed("a", "b"))  # a -> b -> a
    assert closing.saved is False
    assert any("loop: a -> b -> a" in p for p in closing.problems)
    stored = await rules_collection(ctx).get("a")
    assert stored is not None and stored.version == 1, "the refused change was not stored"


async def test_a_loop_of_three_is_refused_at_save(ctx, rules):
    await save(ctx, rules.name_match)
    await save(ctx, composed("a", "name-match"))
    await save(ctx, composed("b", "a"))
    await save(ctx, composed("c", "b"))
    closing = await save(ctx, composed("a", "c"))  # a -> c -> b -> a
    assert closing.saved is False
    assert any("loop: a -> c -> b -> a" in p for p in closing.problems)


async def test_nesting_is_allowed_up_to_the_cap_and_refused_past_it(ctx, rules):
    await save(ctx, rules.name_match)
    previous = "name-match"
    for level in range(1, MAX_RULE_DEPTH + 1):
        result = await save(ctx, composed(f"level{level}", previous))
        assert result.saved, (level, result.problems)
        previous = f"level{level}"
    too_deep = await save(ctx, composed("level-too-deep", previous))
    assert too_deep.saved is False
    assert any(f"nested {MAX_RULE_DEPTH + 1} deep; the limit is {MAX_RULE_DEPTH}" in p for p in too_deep.problems)


async def test_a_referenced_rule_that_was_deleted_after_saving_is_reported_at_run_not_crashed_on(
    ctx, world, rules, docs
):
    await save(ctx, rules.name_match)
    await save(ctx, composed("identity", "name-match"))
    await rules_collection(ctx).delete("name-match")  # behind the guard, as a stale store would be
    report = await run(ctx, world, docs.match, "identity")
    assert (report.outcome, report.passed) == ("fail", False)
    assert any("no saved rule 'name-match'" in p for p in report.problems)
    assert report.rules[0].steps == []
    assert ctx.commands.names() == ["load-documents"], "nothing dispatched for a rule that cannot run"


async def test_a_sub_rule_changed_into_a_broken_rule_is_reported_at_run(ctx, world, rules, docs):
    await save(ctx, rules.name_match)
    await save(ctx, composed("identity", "name-match"))
    broken = rules.name_match["steps"][0] | {"use": "gone"}
    stored = await rules_collection(ctx).get("name-match")
    assert stored is not None
    stale = stored.rule.model_copy(update={"steps": [stored.rule.steps[0].model_validate(broken)]})
    await rules_collection(ctx).save("name-match", StoredRule(rule=stale, version=2, hash=content_hash(stale)))
    report = await run(ctx, world, docs.match, "identity")
    assert report.passed is False
    assert any("no longer valid" in p and "unknown instruction 'gone'" in p for p in report.problems)


async def test_a_sub_rule_that_vanishes_mid_run_fails_the_parent_without_a_crash(ctx, world, rules, docs):
    """The run-time guard in the engine itself, below the validation in run_ruleset."""
    from rule_engine_governed.engine import run_steps
    from rule_engine_governed.models import Rule

    parent = Rule.model_validate(composed("identity", "name-match"))
    report = await run_steps(parent, docs.match, ctx.commands.execute, known={})
    assert (report.outcome, report.passed) == ("fail", False)
    assert any("no saved rule 'name-match'" in p for p in report.problems)


async def test_delete_is_refused_while_another_rule_runs_it_and_lists_the_dependants(ctx, rules):
    await save(ctx, rules.name_match)
    await save(ctx, composed("identity", "name-match"))
    await save(ctx, composed("other", "name-match"))
    refused = await delete_rule(RuleIdArgs(rule_id="name-match"), ctx)
    assert refused.deleted is False
    assert refused.dependants == ["identity", "other"]
    assert "identity, other" in refused.problems[0]
    assert await rules_collection(ctx).exists("name-match")


async def test_delete_works_once_the_dependants_are_gone(ctx, rules):
    await save(ctx, rules.name_match)
    await save(ctx, composed("identity", "name-match"))
    assert (await delete_rule(RuleIdArgs(rule_id="identity"), ctx)).deleted is True
    done = await delete_rule(RuleIdArgs(rule_id="name-match"), ctx)
    assert (done.deleted, done.dependants, done.problems) == (True, [], [])
