"""
Module: rule_engine_governed.verify
Description: The deterministic eval for an AI-extracted value. Pure Python, no model.

            A value the model returns is kept only if it appears in the text of its own
            document. How the comparison works, stated once:

              - trim the ends, collapse every run of whitespace to one space, case-fold;
              - Unicode-normalise (NFC), so "é" typed as one character or as e + accent matches;
              - ACCENTS STAY SIGNIFICANT: "Jose" is not found in a text that says "José".
                Stripping them here would let the model silently change a person's name and
                still be "verified". Compare names fairly later with normalize-text.

            Anything else becomes null and its index goes in `unverified`.
"""

from __future__ import annotations

import re
import unicodedata
from typing import Any

_SPACES = re.compile(r"\s+")

UNVERIFIED_REASON = "could not verify the extracted value against the document: needs a person"


def fold(text: str) -> str:
    """The comparison form: NFC, trimmed, single spaces, case-folded. Accents are kept."""
    return _SPACES.sub(" ", unicodedata.normalize("NFC", text).strip()).casefold()


def is_text(value: Any) -> bool:
    """A source the model may be asked about: a string with something in it."""
    return isinstance(value, str) and bool(value.strip())


def appears_in(candidate: Any, source: str) -> bool:
    """True when the candidate, folded, is a non-empty piece of the folded source."""
    if not isinstance(candidate, str):
        return False
    needle = fold(candidate)
    return bool(needle) and needle in fold(source)


def verify_batch(sources: list[Any], candidates: list[Any] | None) -> tuple[list[str | None], list[int]]:
    """Check each candidate against the source at the same index.

    `candidates` is None when the model could not be used (error or wrong item count): every
    index is then unverified. A source that is not text is unverified whatever the candidate says.
    The kept value is the candidate as the model wrote it, so a person sees exactly what was matched.
    """
    values: list[str | None] = []
    unverified: list[int] = []
    for index, source in enumerate(sources):
        candidate = candidates[index] if candidates is not None else None
        if is_text(source) and appears_in(candidate, source):
            assert isinstance(candidate, str)
            values.append(candidate.strip())
        else:
            values.append(None)
            unverified.append(index)
    return values, unverified
