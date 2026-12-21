"""
Module: rule_engine_documents.commands.get_field
Description: Instruction. Read one dotted-path field from every record in a batch.
"""

from __future__ import annotations

from typing import Any

from huitzo_sdk import Context, command
from pydantic import BaseModel, Field


class GetFieldArgs(BaseModel):
    records: list[dict[str, Any]] = Field(description="The documents to read from.")
    path: str = Field(min_length=1, description="Dotted path, for example 'holder.name'.")


class GetFieldResult(BaseModel):
    values: list[Any] = Field(description="One value per record, null where the field is missing.")
    missing: list[int] = Field(description="Indexes of records that lack the field.")


def lookup(record: dict[str, Any], path: str) -> tuple[bool, Any]:
    """Walk a dotted path. Returns (found, value)."""
    current: Any = record
    for part in path.split("."):
        if not isinstance(current, dict) or part not in current:
            return False, None
        current = current[part]
    return True, current


def failing_indexes(result: GetFieldResult) -> list[int]:
    return result.missing


def explain(result: GetFieldResult, subject: str) -> list[tuple[int, str]]:
    return [(i, f"missing field {subject}") for i in result.missing]


@command(
    "get-field",
    namespace="reef",
    timeout=30,
    description="Instruction: read one dotted-path field from every document in a batch.",
)
async def get_field(args: GetFieldArgs, ctx: Context) -> GetFieldResult:
    """Read one dotted-path field from a batch of records."""
    values: list[Any] = []
    missing: list[int] = []
    for index, record in enumerate(args.records):
        found, value = lookup(record, args.path)
        values.append(value)
        if not found:
            missing.append(index)
    return GetFieldResult(values=values, missing=missing)
