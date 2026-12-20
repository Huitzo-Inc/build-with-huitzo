"""The manifest, the code and the instruction registry must agree."""

from __future__ import annotations

import importlib
import tomllib
from pathlib import Path

from huitzo_sdk.manifest import load_manifest

from rule_engine_basics.registry import INSTRUCTIONS

MANIFEST_PATH = Path(__file__).resolve().parent.parent / "huitzo.yaml"
ORCHESTRATORS = {"run-rule", "run-rule-pipeline"}


def _declared() -> dict[str, str]:
    manifest = load_manifest(MANIFEST_PATH)
    return {c.name: c.entry_point for c in manifest.commands}


def test_every_instruction_and_both_orchestrators_are_declared_commands():
    declared = _declared()
    assert set(INSTRUCTIONS) | ORCHESTRATORS <= set(declared)
    assert set(declared) == set(INSTRUCTIONS) | ORCHESTRATORS, "a declared command nobody registered"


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


def test_the_policy_card_is_read_only_and_tenant_scoped():
    manifest = load_manifest(MANIFEST_PATH)
    assert manifest.policy.autonomy == "read_only"
    assert manifest.policy.data_scope.scope == "tenant"


def test_every_command_has_an_importable_entry_point_in_pyproject():
    pyproject = tomllib.loads((MANIFEST_PATH.parent / "pyproject.toml").read_text(encoding="utf-8"))
    entry_points = pyproject["project"]["entry-points"]["huitzo.commands"]
    by_command = {key.rsplit("/", 1)[1]: target for key, target in entry_points.items()}
    declared = _declared()
    assert by_command == {name: ep for name, ep in declared.items()}, "pyproject and huitzo.yaml disagree"
    for key in entry_points:
        assert key.startswith("@reef/rule-engine-basics/")
    for target in by_command.values():
        module_name, _, attr = target.partition(":")
        assert callable(getattr(importlib.import_module(module_name), attr))
