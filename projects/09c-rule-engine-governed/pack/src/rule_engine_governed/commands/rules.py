"""
Module: rule_engine_governed.commands.rules
Description: Save, list, read and delete the tenant's rules. A rule is checked with the same
            static checks a run uses, and an invalid one is never stored. Every saved rule
            carries a version counter and a content hash.
"""

from __future__ import annotations

from typing import Any

from huitzo_sdk import Context, command
from pydantic import BaseModel, Field, ValidationError

from rule_engine_governed.composition import used_rule_ids
from rule_engine_governed.engine import validate_rule
from rule_engine_governed.models import Rule, StoredRule
from rule_engine_governed.references import valid_id
from rule_engine_governed.store import as_json, content_hash, dependants_of, load_closure, rules_collection


class SaveRuleArgs(BaseModel):
    rule: Rule


class SaveRuleResult(BaseModel):
    rule_id: str
    saved: bool
    replaced: bool = Field(description="True when a rule with this id already existed.")
    version: int | None = Field(
        default=None, description="The version now stored. Goes up only when the content changes."
    )
    hash: str | None = Field(default=None, description="sha256 of the rule's canonical JSON.")
    problems: list[str]


@command("save-rule", namespace="reef", timeout=30, description="Validate a rule and save it for the tenant.")
async def save_rule(args: SaveRuleArgs, ctx: Context) -> SaveRuleResult:
    """Store a rule, but only if it passes every static check. Identical content keeps its version."""
    rule = args.rule
    closure = await load_closure(ctx, used_rule_ids(rule), overrides={rule.id: rule})
    problems = validate_rule(rule, closure.rules)
    if problems:
        return SaveRuleResult(rule_id=rule.id, saved=False, replaced=False, problems=problems)
    rules = rules_collection(ctx)
    digest = content_hash(rule)
    try:
        existing = await rules.get(rule.id)
    except ValidationError:  # an older, unreadable copy is replaced as a first version
        existing = None
    replaced = existing is not None or await rules.exists(rule.id)
    if existing is not None and existing.hash == digest:
        return SaveRuleResult(
            rule_id=rule.id, saved=True, replaced=True, version=existing.version, hash=digest, problems=[]
        )
    version = existing.version + 1 if existing is not None else 1
    await rules.save(rule.id, StoredRule(rule=rule, version=version, hash=digest))
    return SaveRuleResult(rule_id=rule.id, saved=True, replaced=replaced, version=version, hash=digest, problems=[])


class RuleSummary(BaseModel):
    id: str
    description: str
    version: int | None = None


class ListRulesArgs(BaseModel):
    pass


class ListRulesResult(BaseModel):
    rules: list[RuleSummary]


@command("list-rules", namespace="reef", timeout=30, description="List the tenant's saved rules.")
async def list_rules(args: ListRulesArgs, ctx: Context) -> ListRulesResult:
    """Ids, descriptions and versions of every saved rule."""
    rules = rules_collection(ctx)
    summaries: list[RuleSummary] = []
    for rule_id in await rules.ids():
        try:
            stored = await rules.get(rule_id)
        except ValidationError:  # a stored rule that no longer fits the model is still listed
            summaries.append(RuleSummary(id=rule_id, description="(unreadable: saved in an older format)"))
            continue
        if stored is not None:
            summaries.append(
                RuleSummary(id=stored.rule.id, description=stored.rule.description, version=stored.version)
            )
    return ListRulesResult(rules=summaries)


class RuleIdArgs(BaseModel):
    rule_id: str = Field(min_length=1, description="The id of a saved rule.")


class GetRuleResult(BaseModel):
    found: bool
    rule: dict[str, Any] | None = Field(description="The rule as JSON, or null when there is none.")
    version: int | None = None
    hash: str | None = None
    problems: list[str] = Field(default_factory=list, description="Why the id was refused, if it was.")


def bad_id_problem(rule_id: str) -> str:
    shown = rule_id.replace("\n", "\\n")
    shown = shown if len(shown) <= 40 else shown[:40] + "..."
    return f"'{shown}' is not a valid rule id: 1 to 64 characters, lower-case letters, digits, '-' or '_'."


@command("get-rule", namespace="reef", timeout=30, description="Read one saved rule.")
async def get_rule(args: RuleIdArgs, ctx: Context) -> GetRuleResult:
    """One saved rule, as the JSON a person would write, with its version and hash."""
    if not valid_id(args.rule_id):
        return GetRuleResult(found=False, rule=None, problems=[bad_id_problem(args.rule_id)])
    try:
        stored = await rules_collection(ctx).get(args.rule_id)
    except ValidationError:
        return GetRuleResult(found=False, rule=None, problems=["The saved rule no longer fits the rule format."])
    if stored is None:
        return GetRuleResult(found=False, rule=None)
    return GetRuleResult(found=True, rule=as_json(stored.rule), version=stored.version, hash=stored.hash)


class DeleteRuleResult(BaseModel):
    rule_id: str
    deleted: bool
    dependants: list[str] = Field(default_factory=list, description="Saved rules that still run this one.")
    problems: list[str] = Field(default_factory=list, description="Why the delete was refused, if it was.")


@command("delete-rule", namespace="reef", timeout=30, description="Delete one saved rule.")
async def delete_rule(args: RuleIdArgs, ctx: Context) -> DeleteRuleResult:
    """Remove a saved rule, unless another saved rule runs it. Reports whether it existed."""
    if not valid_id(args.rule_id):
        return DeleteRuleResult(rule_id=args.rule_id, deleted=False, problems=[bad_id_problem(args.rule_id)])
    dependants, unreadable = await dependants_of(ctx, args.rule_id)
    if unreadable:
        return DeleteRuleResult(
            rule_id=args.rule_id,
            deleted=False,
            problems=[
                "Not deleted: these saved rules cannot be read, so it cannot be shown that none of them runs "
                + f"'{args.rule_id}': {', '.join(unreadable)}. Delete or re-save them first."
            ],
        )
    if dependants:
        return DeleteRuleResult(
            rule_id=args.rule_id,
            deleted=False,
            dependants=dependants,
            problems=[f"Not deleted: these saved rules run '{args.rule_id}': {', '.join(dependants)}."],
        )
    return DeleteRuleResult(rule_id=args.rule_id, deleted=await rules_collection(ctx).delete(args.rule_id))
