"""
Module: rule_engine_governed.registry
Description: The instruction set. A rule can only name instructions listed here, so a rule can
            never dispatch an orchestrator or an arbitrary command. Adding an instruction is
            one new command file plus one entry below.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from pydantic import BaseModel

from rule_engine_governed.commands import extract_entity, get_field, normalize_text, texts_equal, validate_shape


@dataclass(frozen=True)
class Instruction:
    name: str
    command: Callable[..., Any]
    args_model: type[BaseModel]
    result_model: type[BaseModel]
    # The arguments a rule wires from '$documents' or an earlier step (the batch carriers).
    # Every other argument is a fixed parameter set in 'with'.
    inputs: tuple[str, ...]
    # Which document indexes a result flags (missing, outliers, shape failures).
    failing: Callable[[Any], list[int]]
    # Why each flagged document was flagged: (index, reason). `subject` names what is checked.
    explain: Callable[[Any, str], list[tuple[int, str]]]
    # Which document indexes hold a value that could not be verified (AI steps only; others have none).
    unverified: Callable[[Any], list[int]]
    # True for an instruction that asks a model. Everything derived from its output is "AI-tainted":
    # a verdict that rests on it can never be a pass or a fail by itself (see outcome.py).
    ai: bool = False


def _entry(
    name: str,
    module: Any,
    command: Callable[..., Any],
    args: type[BaseModel],
    result: type[BaseModel],
    inputs: tuple[str, ...],
    ai: bool = False,
) -> Instruction:
    unverified = getattr(module, "unverified_indexes", _none)
    return Instruction(name, command, args, result, inputs, module.failing_indexes, module.explain, unverified, ai)


def _none(result: Any) -> list[int]:
    return []


INSTRUCTIONS: dict[str, Instruction] = {
    i.name: i
    for i in (
        _entry(
            "get-field",
            get_field,
            get_field.get_field,
            get_field.GetFieldArgs,
            get_field.GetFieldResult,
            ("records",),
        ),
        _entry(
            "texts-equal",
            texts_equal,
            texts_equal.texts_equal,
            texts_equal.TextsEqualArgs,
            texts_equal.TextsEqualResult,
            ("values",),
        ),
        _entry(
            "validate-shape",
            validate_shape,
            validate_shape.validate_shape,
            validate_shape.ValidateShapeArgs,
            validate_shape.ValidateShapeResult,
            ("records",),
        ),
        _entry(
            "normalize-text",
            normalize_text,
            normalize_text.normalize_text,
            normalize_text.NormalizeTextArgs,
            normalize_text.NormalizeTextResult,
            ("values",),
        ),
        _entry(
            "extract-entity",
            extract_entity,
            extract_entity.extract_entity,
            extract_entity.ExtractEntityArgs,
            extract_entity.ExtractEntityResult,
            ("values",),
            ai=True,
        ),
    )
}
