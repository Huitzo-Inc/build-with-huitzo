"""
Module: rule_engine_basics.commands.texts_equal
Description: Instruction. Compare a batch of values as normalised text.
"""

from __future__ import annotations

from collections import Counter
from typing import Any

from huitzo_sdk import Context, command
from pydantic import BaseModel, Field


class TextsEqualArgs(BaseModel):
    values: list[Any] = Field(description="The values to compare. Null counts as empty text.")
    case_sensitive: bool = Field(default=False, description="Keep case when comparing.")


class TextsEqualResult(BaseModel):
    equal: bool = Field(description="True when every value is the same after normalising.")
    values: list[str] = Field(description="The normalised values, in input order.")
    outliers: list[int] = Field(description="Indexes that differ from the most common value.")


def normalise(value: Any, case_sensitive: bool) -> str:
    text = "" if value is None else str(value).strip()
    return text if case_sensitive else text.lower()


def failing_indexes(result: TextsEqualResult) -> list[int]:
    return result.outliers


@command("texts-equal", namespace="reef", timeout=30)
async def texts_equal(args: TextsEqualArgs, ctx: Context) -> TextsEqualResult:
    """Compare a batch of values as text and name the ones that disagree."""
    normalised = [normalise(v, args.case_sensitive) for v in args.values]
    outliers: list[int] = []
    if normalised:
        majority = Counter(normalised).most_common(1)[0][0]
        outliers = [i for i, text in enumerate(normalised) if text != majority]
    return TextsEqualResult(equal=not outliers, values=normalised, outliers=outliers)
