"""list-instructions: the contract a rule builder reads."""

from __future__ import annotations

from rule_engine_documents.commands.list_instructions import ListInstructionsArgs, list_instructions
from rule_engine_documents.registry import INSTRUCTIONS


async def test_the_catalogue_lists_exactly_the_registry_never_an_orchestrator(ctx):
    result = await list_instructions(ListInstructionsArgs(), ctx)
    names = [i.name for i in result.instructions]
    assert names == sorted(INSTRUCTIONS)
    for orchestrator in ("run-ruleset", "list-instructions", "save-rule", "load-documents", "seed-documents"):
        assert orchestrator not in names


async def test_each_entry_carries_both_schemas_and_a_description(ctx):
    for info in (await list_instructions(ListInstructionsArgs(), ctx)).instructions:
        instruction = INSTRUCTIONS[info.name]
        assert info.description.startswith("Instruction:")
        assert info.args_schema["properties"].keys() == instruction.args_model.model_fields.keys()
        assert info.returns_schema["properties"].keys() == instruction.result_model.model_fields.keys()
        assert info.outputs == list(instruction.result_model.model_fields)


async def test_inputs_and_parameters_split_the_arguments_without_overlap(ctx):
    by_name = {i.name: i for i in (await list_instructions(ListInstructionsArgs(), ctx)).instructions}
    assert (by_name["get-field"].inputs, by_name["get-field"].parameters) == (["records"], ["path"])
    assert by_name["texts-equal"].parameters == ["case_sensitive"]
    assert by_name["normalize-text"].parameters == ["strip_accents", "collapse_spaces", "lower"]
    for info in by_name.values():
        assert set(info.inputs).isdisjoint(info.parameters)
        assert set(info.inputs) | set(info.parameters) == set(info.args_schema["properties"])


def test_every_registered_input_is_a_real_argument():
    for instruction in INSTRUCTIONS.values():
        assert set(instruction.inputs) <= set(instruction.args_model.model_fields)
