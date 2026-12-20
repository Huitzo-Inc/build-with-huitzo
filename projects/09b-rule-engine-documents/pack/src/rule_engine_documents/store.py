"""
Module: rule_engine_documents.store
Description: Saved rules live in one declared state collection, per tenant. The collection
            accessor owns the keys, so the fully qualified keys the platform returns never
            reach this code.
"""

from __future__ import annotations

from typing import Any

from huitzo_sdk import Context
from huitzo_sdk.storage.collection import Collection

from rule_engine_documents.models import Rule

COLLECTION = "rules"
KEY_PREFIX = "rules"


def rules_collection(ctx: Context) -> Collection[Rule]:
    """The tenant's saved rules. Repeats the `state.collections` entry in huitzo.yaml."""
    return ctx.storage.collection(COLLECTION, Rule, scope="tenant", key_prefix=KEY_PREFIX)


def as_json(rule: Rule) -> dict[str, Any]:
    """The rule in the same shape a person writes it ('with', not 'with_')."""
    return rule.model_dump(mode="json", by_alias=True, exclude_defaults=True)
