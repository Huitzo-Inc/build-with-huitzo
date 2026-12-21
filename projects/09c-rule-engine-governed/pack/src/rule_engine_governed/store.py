"""
Module: rule_engine_governed.store
Description: Saved rules and run records live in two declared state collections, per tenant.
            The collection accessor owns the keys, so the fully qualified keys the platform
            returns never reach this code.
"""

from __future__ import annotations

import hashlib
import json
from typing import Any

from huitzo_sdk import Context
from huitzo_sdk.storage.collection import Collection
from pydantic import ValidationError

from rule_engine_governed.composition import used_rule_ids
from rule_engine_governed.models import Rule, RunRecord, StoredRule
from rule_engine_governed.references import valid_id

COLLECTION = "rules"
KEY_PREFIX = "rules"
RUNS_COLLECTION = "runs"
RUNS_KEY_PREFIX = "runs"


def rules_collection(ctx: Context) -> Collection[StoredRule]:
    """The tenant's saved rules. Repeats the `state.collections` entry in huitzo.yaml."""
    return ctx.storage.collection(COLLECTION, StoredRule, scope="tenant", key_prefix=KEY_PREFIX)


def runs_collection(ctx: Context) -> Collection[RunRecord]:
    """The tenant's audit records, one per run. Repeats the `state.collections` entry in huitzo.yaml."""
    return ctx.storage.collection(RUNS_COLLECTION, RunRecord, scope="tenant", key_prefix=RUNS_KEY_PREFIX)


def as_json(rule: Rule) -> dict[str, Any]:
    """The rule in the same shape a person writes it ('with', not 'with_')."""
    return rule.model_dump(mode="json", by_alias=True, exclude_defaults=True)


def content_hash(rule: Rule) -> str:
    """sha256 of the rule's canonical JSON: same content, same hash, whatever the key order."""
    canonical = json.dumps(as_json(rule), sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


class Closure:
    """The saved rules reachable from some roots, read once so a whole run uses one snapshot."""

    def __init__(self) -> None:
        self.rules: dict[str, Rule] = {}
        self.meta: dict[str, tuple[int, str]] = {}  # rule id -> (version, hash)
        self.unreadable: set[str] = set()  # stored in a format this pack cannot read
        self.tampered: set[str] = set()  # content does not match the recorded hash: changed outside save-rule


async def load_closure(ctx: Context, root_ids: list[str], overrides: dict[str, Rule] | None = None) -> Closure:
    """Read the rules named by root_ids and every rule they run, however deep. Missing ones are absent.

    `overrides` are rules not saved yet (the one being saved): used instead of the stored copy.
    """
    closure = Closure()
    collection = rules_collection(ctx)
    pending = list(root_ids)
    while pending:
        rule_id = pending.pop()
        if rule_id in closure.rules or rule_id in closure.unreadable or not valid_id(rule_id):
            continue
        if overrides and rule_id in overrides:
            closure.rules[rule_id] = overrides[rule_id]
        else:
            try:
                stored = await collection.get(rule_id)
            except ValidationError:
                closure.unreadable.add(rule_id)
                continue
            if stored is None:
                continue
            if content_hash(stored.rule) != stored.hash:
                closure.tampered.add(rule_id)
                continue
            closure.rules[rule_id] = stored.rule
            closure.meta[rule_id] = (stored.version, stored.hash)
        pending.extend(used_rule_ids(closure.rules[rule_id]))
    return closure


async def dependants_of(ctx: Context, rule_id: str) -> tuple[list[str], list[str]]:
    """Ids of saved rules that run `rule_id` as a step, and ids of saved rules that could not be read."""
    collection = rules_collection(ctx)
    found: list[str] = []
    unreadable: list[str] = []
    for other in sorted(await collection.ids()):
        if other == rule_id:
            continue
        try:
            stored = await collection.get(other)
        except ValidationError:
            unreadable.append(other)
            continue
        if stored is not None and rule_id in used_rule_ids(stored.rule):
            found.append(other)
    return found, unreadable
