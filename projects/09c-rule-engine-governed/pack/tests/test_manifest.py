"""The manifest, the code and the instruction registry must agree."""

from __future__ import annotations

import importlib
import tomllib
from pathlib import Path

from huitzo_sdk.manifest import load_manifest

from rule_engine_governed.models import RunRecord, StoredRule
from rule_engine_governed.registry import INSTRUCTIONS
from rule_engine_governed.store import COLLECTION, KEY_PREFIX, RUNS_COLLECTION, RUNS_KEY_PREFIX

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
    "get-run",
    "list-runs",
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
    assert manifest.policy.audit.level == "detailed"
    expected = {"llm:complete", "files:read", "files:write"}
    assert {p.value for p in manifest.permissions} == expected
    assert {p.value for p in manifest.policy.allowed_actions} == expected
    assert manifest.services.files is not None
    assert manifest.services.llm is not None and manifest.services.llm.required


def test_the_model_is_asked_for_a_capability_never_named():
    llm = load_manifest(MANIFEST_PATH).services.llm
    assert llm is not None and llm.requirements is not None
    assert "structured_output" in [str(c) for c in llm.requirements.capabilities]


def test_rules_and_runs_are_declared_tenant_collections_that_the_code_uses():
    manifest = load_manifest(MANIFEST_PATH)
    by_name = {c.name: c for c in manifest.state.collections}
    assert set(by_name) == {COLLECTION, RUNS_COLLECTION}
    expected = {COLLECTION: (KEY_PREFIX, StoredRule), RUNS_COLLECTION: (RUNS_KEY_PREFIX, RunRecord)}
    for name, (prefix, model) in expected.items():
        collection = by_name[name]
        assert (collection.scope, collection.key_prefix) == ("tenant", prefix)
        module_name, _, attr = collection.model.partition(":")
        assert getattr(importlib.import_module(module_name), attr) is model


def test_commands_declare_the_collection_they_read_or_write():
    commands = {c.name: c for c in load_manifest(MANIFEST_PATH).commands}
    assert commands["save-rule"].writes == ["rules"] and commands["delete-rule"].writes == ["rules"]
    for name in ("list-rules", "get-rule"):
        assert commands[name].reads == ["rules"]
    assert commands["run-ruleset"].reads == ["rules"] and commands["run-ruleset"].writes == ["runs"]
    for name in ("get-run", "list-runs"):
        assert commands[name].reads == ["runs"]


def test_every_command_has_an_importable_entry_point_in_pyproject():
    pyproject = tomllib.loads((MANIFEST_PATH.parent / "pyproject.toml").read_text(encoding="utf-8"))
    entry_points = pyproject["project"]["entry-points"]["huitzo.commands"]
    by_command = {key.rsplit("/", 1)[1]: target for key, target in entry_points.items()}
    declared = _declared()
    assert by_command == {name: ep for name, ep in declared.items()}, "pyproject and huitzo.yaml disagree"
    for key in entry_points:
        assert key.startswith("@reef/rule-engine-governed/")
    for target in by_command.values():
        module_name, _, attr = target.partition(":")
        assert callable(getattr(importlib.import_module(module_name), attr))
