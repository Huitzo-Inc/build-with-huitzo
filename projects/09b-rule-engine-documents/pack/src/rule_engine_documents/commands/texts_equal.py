"""
Module: rule_engine_documents.commands.texts_equal
Description: Instruction. Compare a batch of values as normalised text. A null never matches.
"""

from __future__ import annotations

from collections import Counter
from typing import Any

from huitzo_sdk import Context, command
from pydantic import BaseModel, Field


class TextsEqualArgs(BaseModel):
    values: list[Any] = Field(
        description="The values to compare. Only strings and numbers are compared; anything else is never equal."
    )
    case_sensitive: bool = Field(default=False, description="Keep case when comparing.")


class TextsEqualResult(BaseModel):
    equal: bool = Field(
        description="True when every value is text or a number and every value is the same after normalising."
    )
    values: list[str] = Field(description="The normalised values, in input order.")
    outliers: list[int] = Field(description="Indexes that differ from the most common value.")


def comparable(value: Any) -> bool:
    """Only strings and numbers can be compared as text. Null, booleans, objects and arrays cannot."""
    return isinstance(value, (str, int, float)) and not isinstance(value, bool)


def normalise(value: Any, case_sensitive: bool) -> str:
    if not comparable(value):
        return ""
    text = str(value).strip()
    return text if case_sensitive else text.lower()


def failing_indexes(result: TextsEqualResult) -> list[int]:
    return result.outliers


def explain(result: TextsEqualResult, subject: str) -> list[tuple[int, str]]:
    return [(i, f"{subject} differs from the other documents") for i in result.outliers]


@command(
    "texts-equal",
    namespace="reef",
    timeout=30,
    description="Instruction: compare a batch of values as text and name the outliers.",
)
async def texts_equal(args: TextsEqualArgs, ctx: Context) -> TextsEqualResult:
    """Compare a batch of values as text and name the ones that disagree."""
    normalised = [normalise(v, args.case_sensitive) for v in args.values]
    # A value that is not text or a number (a missing field included) is never equal to
    # anything: it is always an outlier.
    present = [i for i, v in enumerate(args.values) if comparable(v)]
    outliers = [i for i, v in enumerate(args.values) if not comparable(v)]
    if present:
        majority = Counter(normalised[i] for i in present).most_common(1)[0][0]
        outliers += [i for i in present if normalised[i] != majority]
    outliers.sort()
    return TextsEqualResult(equal=not outliers, values=normalised, outliers=outliers)
