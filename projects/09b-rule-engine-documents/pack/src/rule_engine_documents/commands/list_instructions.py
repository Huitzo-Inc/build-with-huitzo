"""
Module: rule_engine_documents.commands.list_instructions
Description: The catalogue. Everything a rule may name, with the contract of each instruction
            as JSON Schema. This is what a rule builder (or a person) reads to write a rule.
            Orchestrators are never listed: a rule cannot use them.
"""

from __future__ import annotations

from typing import Any, cast

from huitzo_sdk import Context, command
from huitzo_sdk.command import args_schema, returns_schema
from pydantic import BaseModel, Field

from rule_engine_documents.registry import INSTRUCTIONS


class ListInstructionsArgs(BaseModel):
    pass


class InstructionInfo(BaseModel):
    name: str
    description: str
    inputs: list[str] = Field(description="Arguments a rule wires from '$documents' or an earlier step ('input').")
    parameters: list[str] = Field(description="Arguments a rule sets to a fixed value ('with').")
    outputs: list[str] = Field(description="Fields a later step or the verdict can reference.")
    args_schema: dict[str, Any]
    returns_schema: dict[str, Any]


class ListInstructionsResult(BaseModel):
    instructions: list[InstructionInfo]


@command(
    "list-instructions",
    namespace="reef",
    timeout=30,
    description="The catalogue of instructions a rule may use, with JSON Schema for each.",
)
async def list_instructions(args: ListInstructionsArgs, ctx: Context) -> ListInstructionsResult:
    """List every allow-listed instruction with its argument and result schema."""
    infos: list[InstructionInfo] = []
    for name in sorted(INSTRUCTIONS):
        instruction = INSTRUCTIONS[name]
        fields = instruction.args_model.model_fields
        infos.append(
            InstructionInfo(
                name=name,
                description=cast(Any, instruction.command)._huitzo_command.description or "",
                inputs=list(instruction.inputs),
                parameters=[f for f in fields if f not in instruction.inputs],
                outputs=list(instruction.result_model.model_fields),
                args_schema=args_schema(instruction.command) or {},
                returns_schema=returns_schema(instruction.command) or {},
            )
        )
    return ListInstructionsResult(instructions=infos)
