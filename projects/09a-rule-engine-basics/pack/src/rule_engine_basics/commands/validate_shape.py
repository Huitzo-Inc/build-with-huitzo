"""
Module: rule_engine_basics.commands.validate_shape
Description: Instruction. Check that every record has the required keys with the right types.
"""

from __future__ import annotations

from typing import Any, Literal

from huitzo_sdk import Context, command
from pydantic import BaseModel, Field

TypeName = Literal["string", "number", "boolean", "object", "array"]


class ValidateShapeArgs(BaseModel):
    records: list[dict[str, Any]] = Field(description="The documents to check.")
    required: dict[str, TypeName] = Field(
        description="Top-level key to type name: string, number, boolean, object or array."
    )


class ShapeFailure(BaseModel):
    index: int
    key: str
    problem: str


class ValidateShapeResult(BaseModel):
    valid: bool
    failures: list[ShapeFailure]


def type_name(value: Any) -> str:
    """The JSON type name of a value. A bool is a boolean, never a number."""
    if isinstance(value, bool):
        return "boolean"
    if isinstance(value, (int, float)):
        return "number"
    if isinstance(value, str):
        return "string"
    if isinstance(value, dict):
        return "object"
    if isinstance(value, list):
        return "array"
    return "null"


def failing_indexes(result: ValidateShapeResult) -> list[int]:
    return [f.index for f in result.failures]


@command("validate-shape", namespace="reef", timeout=30)
async def validate_shape(args: ValidateShapeArgs, ctx: Context) -> ValidateShapeResult:
    """Check required keys and types on a batch of records."""
    failures: list[ShapeFailure] = []
    for index, record in enumerate(args.records):
        for key, expected in args.required.items():
            if key not in record:
                failures.append(ShapeFailure(index=index, key=key, problem="missing"))
            elif (actual := type_name(record[key])) != expected:
                failures.append(ShapeFailure(index=index, key=key, problem=f"expected {expected}, got {actual}"))
    return ValidateShapeResult(valid=not failures, failures=failures)
