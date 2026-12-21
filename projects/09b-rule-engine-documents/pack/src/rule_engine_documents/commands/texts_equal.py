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
    outliers: list[int] = Field(
        description="Indexes to blame: values that differ from the majority, or all of them when there is no majority."
    )
    uncomparable: list[int] = Field(
        description="Indexes whose value is not text or a number (null, boolean, object, array)."
    )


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
    bad = set(result.uncomparable)
    return [
        (
            i,
            f"{subject}: the document has no comparable value"
            if i in bad
            else f"{subject} differs from the other documents",
        )
        for i in result.outliers
    ]


@command(
    "texts-equal",
    namespace="reef",
    timeout=30,
    description="Instruction: compare a batch of values as text and name the outliers.",
)
async def texts_equal(args: TextsEqualArgs, ctx: Context) -> TextsEqualResult:
    """Compare a batch of values as text and name the ones that disagree."""
    normalised = [normalise(v, args.case_sensitive) for v in args.values]
    uncomparable = [i for i, v in enumerate(args.values) if not comparable(v)]
    present = [i for i, v in enumerate(args.values) if comparable(v)]
    outliers = list(uncomparable)  # never equal to anything
    counts = Counter(normalised[i] for i in present)
    if len(counts) >= 2:
        top = max(counts.values())
        winners = [value for value, count in counts.items() if count == top]
        if len(winners) > 1:
            # Several values share the top count (no value is shared at all, or groups tie): nobody is "the odd one out".
            outliers = list(range(len(args.values)))
        else:
            outliers += [i for i in present if normalised[i] != winners[0]]
    outliers.sort()
    return TextsEqualResult(equal=not outliers, values=normalised, outliers=outliers, uncomparable=uncomparable)
