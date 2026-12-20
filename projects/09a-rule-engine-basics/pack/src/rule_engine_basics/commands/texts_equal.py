"""
Module: rule_engine_basics.commands.texts_equal
Description: Instruction. Compare a batch of values as normalised text. A null never matches.
"""

from __future__ import annotations

from collections import Counter
from typing import Any

from huitzo_sdk import Context, command
from pydantic import BaseModel, Field


class TextsEqualArgs(BaseModel):
    values: list[Any] = Field(description="The values to compare. A null is never equal to anything.")
    case_sensitive: bool = Field(default=False, description="Keep case when comparing.")


class TextsEqualResult(BaseModel):
    equal: bool = Field(description="True when no value is null and every value is the same after normalising.")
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
    # A null (a missing field) is never equal to anything: it is always an outlier.
    present = [i for i, v in enumerate(args.values) if v is not None]
    outliers = [i for i, v in enumerate(args.values) if v is None]
    if present:
        majority = Counter(normalised[i] for i in present).most_common(1)[0][0]
        outliers += [i for i in present if normalised[i] != majority]
    outliers.sort()
    return TextsEqualResult(equal=not outliers, values=normalised, outliers=outliers)
