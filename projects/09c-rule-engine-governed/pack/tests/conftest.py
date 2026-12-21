"""Pytest configuration for rule-engine-governed.

The SDK ships no mock for ``ctx.commands`` or ``ctx.files``, so this file builds two small
fakes. Storage is different: ``huitzo_sdk.testing.Harness`` gives a REAL ``ctx.storage``
over an in-memory backend, with the same tenant scoping and fully qualified keys the Hub has.

* ``FakeCommands.execute(name, args)`` behaves like the Hub's dispatch: unknown names raise
  ``CommandNotFoundError``, args are validated, the result is a plain dict. It records every
  call, which is how the tests count dispatches.
* ``FakeFiles`` is a dict of path to text with the four ``ctx.files`` calls the pack uses.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, MagicMock
from uuid import uuid4

import pytest
from huitzo_sdk.errors import CommandNotFoundError, ValidationError
from huitzo_sdk.testing import Harness

PACK_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PACK_DIR / "src"))

from rule_engine_governed.commands import (
    extract_entity,
    get_field,
    list_instructions,
    load_documents,
    normalize_text,
    run_ruleset,
    runs,
    seed_documents,
    texts_equal,
    validate_shape,
)
from rule_engine_governed.commands import rules as rule_commands

# Every command in the pack, by the short name the Hub dispatches on.
PACK_COMMANDS = {
    "get-field": get_field.get_field,
    "texts-equal": texts_equal.texts_equal,
    "validate-shape": validate_shape.validate_shape,
    "normalize-text": normalize_text.normalize_text,
    "seed-documents": seed_documents.seed_documents,
    "load-documents": load_documents.load_documents,
    "save-rule": rule_commands.save_rule,
    "list-rules": rule_commands.list_rules,
    "get-rule": rule_commands.get_rule,
    "delete-rule": rule_commands.delete_rule,
    "list-instructions": list_instructions.list_instructions,
    "run-ruleset": run_ruleset.run_ruleset,
    "extract-entity": extract_entity.extract_entity,
    "get-run": runs.get_run,
    "list-runs": runs.list_runs,
}


class FakeCommands:
    def __init__(self, ctx: Any) -> None:
        self._ctx = ctx
        self.calls: list[tuple[str, dict[str, Any]]] = []

    async def execute(self, name: str, args: dict[str, Any]) -> dict[str, Any]:
        self.calls.append((name, args))
        fn = PACK_COMMANDS.get(name)
        if fn is None:
            raise CommandNotFoundError(command=name, namespace="reef")
        result = await fn(args, self._ctx)
        return result.model_dump()  # type: ignore[no-any-return]

    def names(self) -> list[str]:
        return [name for name, _ in self.calls]


def _validate_path(path: str) -> None:
    """The real FileClient's rule (huitzo_sdk.integrations.files), so a bad path cannot hide here."""
    if "\x00" in path:
        raise ValidationError(field="path", value=path, message="Path contains null bytes")
    if path.startswith("/"):
        raise ValidationError(field="path", value=path, message="Absolute paths not allowed")
    if ".." in path.replace("\\", "/").split("/"):
        raise ValidationError(field="path", value=path, message="Path traversal not allowed")


class FakeFiles:
    """The ctx.files calls the pack uses, over a dict, with the real client's path checks."""

    def __init__(self) -> None:
        self.store: dict[str, str] = {}

    async def write(self, path: str, content: str) -> None:
        _validate_path(path)
        self.store[path] = content

    async def list(self, prefix: str = "") -> list[dict[str, Any]]:
        _validate_path(prefix)
        return [{"path": p} for p in sorted(self.store) if p.startswith(prefix)]

    async def read_json(self, path: str) -> Any:
        _validate_path(path)
        return json.loads(self.store[path])

    async def delete(self, path: str) -> None:
        self.store.pop(path, None)


class World:
    """One Hub in memory: shared storage and files, and a context per (tenant, user)."""

    def __init__(self) -> None:
        self.harness = Harness(pack_id="rule-engine-governed", namespace="reef")
        self.files = FakeFiles()
        self.llm = AsyncMock()  # tests set llm.complete.return_value / side_effect
        self.tenant = uuid4()
        self.user = uuid4()

    def ctx(self, *, tenant: Any = None, user: Any = None) -> Any:
        c = MagicMock()
        c.log = MagicMock()
        c.llm = self.llm
        c.namespace = "reef"
        c.storage = self.harness.storage_client(user_id=user or self.user, tenant_id=tenant or self.tenant)
        c.files = self.files
        c.commands = FakeCommands(c)
        return c


@pytest.fixture()
def world() -> World:
    return World()


@pytest.fixture()
def ctx(world: World) -> Any:
    return world.ctx()


def load_json(*parts: str) -> Any:
    return json.loads(PACK_DIR.joinpath(*parts).read_text(encoding="utf-8"))


@pytest.fixture()
def rules() -> SimpleNamespace:
    return SimpleNamespace(
        name_match=load_json("rules", "name-match.json"),
        shape_check=load_json("rules", "shape-check.json"),
        either=load_json("rules", "either-check.json"),
        both=load_json("rules", "both-checks.json"),
    )


@pytest.fixture()
def docs() -> SimpleNamespace:
    return SimpleNamespace(
        match=load_json("samples", "documents-match.json"),
        mismatch=load_json("samples", "documents-mismatch.json"),
    )
