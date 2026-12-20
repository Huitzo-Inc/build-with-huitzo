"""
Module: rule_engine_documents.commands.rules
Description: Save, list, read and delete the tenant's rules. A rule is checked with the same
            static checks `run-rule` uses, and an invalid one is never stored.
"""

from __future__ import annotations

from typing import Any

from huitzo_sdk import Context, command
from pydantic import BaseModel, Field

from rule_engine_documents.engine import validate_rule
from rule_engine_documents.models import Rule
from rule_engine_documents.references import ID_PATTERN
from rule_engine_documents.store import as_json, rules_collection


class SaveRuleArgs(BaseModel):
    rule: Rule


class SaveRuleResult(BaseModel):
    rule_id: str
    saved: bool
    replaced: bool = Field(description="True when a rule with this id already existed.")
    problems: list[str]


@command("save-rule", namespace="reef", timeout=30, description="Validate a rule and save it for the tenant.")
async def save_rule(args: SaveRuleArgs, ctx: Context) -> SaveRuleResult:
    """Store a rule, but only if it passes every static check."""
    problems = validate_rule(args.rule)
    if problems:
        return SaveRuleResult(rule_id=args.rule.id, saved=False, replaced=False, problems=problems)
    rules = rules_collection(ctx)
    replaced = await rules.exists(args.rule.id)
    await rules.save(args.rule.id, args.rule)
    return SaveRuleResult(rule_id=args.rule.id, saved=True, replaced=replaced, problems=[])


class RuleSummary(BaseModel):
    id: str
    description: str


class ListRulesArgs(BaseModel):
    pass


class ListRulesResult(BaseModel):
    rules: list[RuleSummary]


@command("list-rules", namespace="reef", timeout=30, description="List the tenant's saved rules.")
async def list_rules(args: ListRulesArgs, ctx: Context) -> ListRulesResult:
    """Ids and descriptions of every saved rule."""
    rules = rules_collection(ctx)
    summaries: list[RuleSummary] = []
    for rule_id in await rules.ids():
        try:
            rule = await rules.get(rule_id)
        except ValueError:  # a stored rule that no longer fits the model is still listed
            summaries.append(RuleSummary(id=rule_id, description="(unreadable: saved in an older format)"))
            continue
        if rule is not None:
            summaries.append(RuleSummary(id=rule.id, description=rule.description))
    return ListRulesResult(rules=summaries)


class RuleIdArgs(BaseModel):
    rule_id: str = Field(min_length=1, description="The id of a saved rule.")


class GetRuleResult(BaseModel):
    found: bool
    rule: dict[str, Any] | None = Field(description="The rule as JSON, or null when there is none.")


def _valid_id(rule_id: str) -> bool:
    return bool(ID_PATTERN.match(rule_id))


@command("get-rule", namespace="reef", timeout=30, description="Read one saved rule.")
async def get_rule(args: RuleIdArgs, ctx: Context) -> GetRuleResult:
    """One saved rule, as the JSON a person would write."""
    rule = await rules_collection(ctx).get(args.rule_id) if _valid_id(args.rule_id) else None
    return GetRuleResult(found=rule is not None, rule=as_json(rule) if rule else None)


class DeleteRuleResult(BaseModel):
    rule_id: str
    deleted: bool


@command("delete-rule", namespace="reef", timeout=30, description="Delete one saved rule.")
async def delete_rule(args: RuleIdArgs, ctx: Context) -> DeleteRuleResult:
    """Remove a saved rule. Reports whether it existed."""
    deleted = await rules_collection(ctx).delete(args.rule_id) if _valid_id(args.rule_id) else False
    return DeleteRuleResult(rule_id=args.rule_id, deleted=deleted)
