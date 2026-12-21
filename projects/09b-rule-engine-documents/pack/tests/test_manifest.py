"""The manifest, the code and the instruction registry must agree."""

from __future__ import annotations

import importlib
import tomllib
from pathlib import Path

from huitzo_sdk.manifest import load_manifest

from rule_engine_documents.models import Rule
from rule_engine_documents.registry import INSTRUCTIONS
from rule_engine_documents.store import COLLECTION, KEY_PREFIX

MANIFEST_PATH = Path(__file__).resolve().parent.parent / "huitzo.yaml"
PACK_COMMAND_NAMES = {
    "seed-documents",
    "load-documents",
    "save-rule",
    "list-rules",
    "get-rule",
    "delete-rule",
    "list-instructions",
    "run-ruleset",
}


def _declared() -> dict[str, str]:
    manifest = load_manifest(MANIFEST_PATH)
    return {c.name: c.entry_point for c in manifest.commands}


def test_every_instruction_and_every_pack_command_is_a_declared_command():
    declared = _declared()
    assert set(declared) == set(INSTRUCTIONS) | PACK_COMMAND_NAMES, "declared and registered commands disagree"


def test_no_orchestrator_is_in_the_registry():
    assert not PACK_COMMAND_NAMES & set(INSTRUCTIONS)


def test_every_entry_point_resolves_to_a_command_with_the_declared_name():
    for name, entry_point in _declared().items():
        module_name, _, attr = entry_point.partition(":")
        fn = getattr(importlib.import_module(module_name), attr)
        assert fn._huitzo_command.name == name
        assert fn._huitzo_command.namespace == "reef"


def test_registry_models_match_what_each_command_declares():
    declared = _declared()
    for name, instruction in INSTRUCTIONS.items():
        module_name, _, attr = declared[name].partition(":")
        fn = getattr(importlib.import_module(module_name), attr)
        assert fn._huitzo_args_type is instruction.args_model
        assert fn._huitzo_returns_type is instruction.result_model


def test_the_policy_card_matches_what_the_pack_does():
    manifest = load_manifest(MANIFEST_PATH)
    assert manifest.policy.autonomy == "suggest"
    assert manifest.policy.data_scope.scope == "tenant"
    assert {p.value for p in manifest.permissions} == {"files:read", "files:write"}
    assert {p.value for p in manifest.policy.allowed_actions} == {"files:read", "files:write"}
    assert manifest.services.files is not None


def test_saved_rules_are_one_declared_tenant_collection_that_the_code_uses():
    manifest = load_manifest(MANIFEST_PATH)
    [collection] = manifest.state.collections
    assert (collection.name, collection.scope, collection.key_prefix) == (COLLECTION, "tenant", KEY_PREFIX)
    module_name, _, attr = collection.model.partition(":")
    assert getattr(importlib.import_module(module_name), attr) is Rule


def test_commands_declare_the_collection_they_read_or_write():
    commands = {c.name: c for c in load_manifest(MANIFEST_PATH).commands}
    assert commands["save-rule"].writes == ["rules"] and commands["delete-rule"].writes == ["rules"]
    for name in ("list-rules", "get-rule", "run-ruleset"):
        assert commands[name].reads == ["rules"]


def test_every_command_has_an_importable_entry_point_in_pyproject():
    pyproject = tomllib.loads((MANIFEST_PATH.parent / "pyproject.toml").read_text(encoding="utf-8"))
    entry_points = pyproject["project"]["entry-points"]["huitzo.commands"]
    by_command = {key.rsplit("/", 1)[1]: target for key, target in entry_points.items()}
    declared = _declared()
    assert by_command == {name: ep for name, ep in declared.items()}, "pyproject and huitzo.yaml disagree"
    for key in entry_points:
        assert key.startswith("@reef/rule-engine-documents/")
    for target in by_command.values():
        module_name, _, attr = target.partition(":")
        assert callable(getattr(importlib.import_module(module_name), attr))
