"""
Module: rule_engine_basics.registry
Description: The instruction set. A rule can only name instructions listed here, so a
            rule can never dispatch the orchestrators themselves or an arbitrary command.
            Adding an instruction is one new command file plus one line below.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from pydantic import BaseModel

from rule_engine_basics.commands import get_field, texts_equal, validate_shape


@dataclass(frozen=True)
class Instruction:
    name: str
    args_model: type[BaseModel]
    result_model: type[BaseModel]
    # Which document indexes a result flags (missing, outliers, shape failures).
    failing: Callable[[Any], list[int]]
    # The batch carriers: arguments a rule wires from '$documents' or an earlier step. A rule may not
    # set them through 'with', so every value (and every flagged index) traces back to a document.
    inputs: tuple[str, ...]


def _entry(
    name: str,
    args: type[BaseModel],
    result: type[BaseModel],
    failing: Callable[..., list[int]],
    inputs: tuple[str, ...],
) -> Instruction:
    return Instruction(name=name, args_model=args, result_model=result, failing=failing, inputs=inputs)


INSTRUCTIONS: dict[str, Instruction] = {
    i.name: i
    for i in (
        _entry("get-field", get_field.GetFieldArgs, get_field.GetFieldResult, get_field.failing_indexes, ("records",)),
        _entry(
            "texts-equal",
            texts_equal.TextsEqualArgs,
            texts_equal.TextsEqualResult,
            texts_equal.failing_indexes,
            ("values",),
        ),
        _entry(
            "validate-shape",
            validate_shape.ValidateShapeArgs,
            validate_shape.ValidateShapeResult,
            validate_shape.failing_indexes,
            ("records",),
        ),
    )
}
