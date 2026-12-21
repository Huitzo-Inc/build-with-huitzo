"""
Module: rule_engine_documents.commands.normalize_text
Description: Instruction. Clean up a batch of text values so they can be compared fairly:
            strip accents, collapse runs of spaces, lower-case. Anything that is not text
            or a number passes through as null.
"""

from __future__ import annotations

import re
import unicodedata
from typing import Any

from huitzo_sdk import Context, command
from pydantic import BaseModel, Field

_SPACES = re.compile(r"\s+")


class NormalizeTextArgs(BaseModel):
    values: list[Any] = Field(description="The values to clean. Only strings and numbers are kept.")
    strip_accents: bool = Field(default=True, description="Turn 'José' into 'Jose'.")
    collapse_spaces: bool = Field(default=True, description="Turn runs of whitespace into one space.")
    lower: bool = Field(default=True, description="Lower-case the text.")


class NormalizeTextResult(BaseModel):
    values: list[Any] = Field(description="The cleaned values, in input order. Null where the input was not text.")


def clean(value: Any, args: NormalizeTextArgs) -> str | None:
    if isinstance(value, bool) or not isinstance(value, (str, int, float)):
        return None
    text = str(value).strip()
    if args.strip_accents:
        text = "".join(c for c in unicodedata.normalize("NFKD", text) if not unicodedata.combining(c))
    if args.collapse_spaces:
        text = _SPACES.sub(" ", text)
    return text.lower() if args.lower else text


def failing_indexes(result: NormalizeTextResult) -> list[int]:
    return []  # cleaning flags nothing; a null here is reported by the step that compares it


def explain(result: NormalizeTextResult, subject: str) -> list[tuple[int, str]]:
    return []


@command(
    "normalize-text",
    namespace="reef",
    timeout=30,
    description="Instruction: strip accents, collapse spaces and lower-case a batch of text values.",
)
async def normalize_text(args: NormalizeTextArgs, ctx: Context) -> NormalizeTextResult:
    """Clean a batch of text values so they can be compared fairly."""
    return NormalizeTextResult(values=[clean(v, args) for v in args.values])
