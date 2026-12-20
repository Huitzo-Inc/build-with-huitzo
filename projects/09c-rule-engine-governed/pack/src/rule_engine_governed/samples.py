"""
Module: rule_engine_governed.samples
Description: The sample onboarding documents `seed-documents` writes, so the example runs on a
            fresh Hub. One file per document. Two of them are wrong on purpose, so a run has
            something to find.
"""

from __future__ import annotations

from typing import Any

DEFAULT_PREFIX = "rule-engine/onboarding/"

SAMPLE_DOCUMENTS: dict[str, dict[str, Any]] = {
    "passport.json": {
        "type": "passport",
        "holder": {"name": "José Ruiz", "id": "A-1"},
        "address": "Calle Reforma 10, Mexico City",
        "amount": 0,
        "letter": "Welcome letter. I, José Ruiz, confirm that I live at Calle Reforma 10 and want to open an account.",
    },
    "utility-bill.json": {
        "type": "utility-bill",
        "holder": {"name": "  jose  RUIZ ", "id": "A-1"},
        "address": 4412,
        "amount": 80,
        "letter": "Cover note: the account holder is jose  ruiz, billing contact for service 4412.",
    },
    "bank-statement.json": {
        "type": "bank-statement",
        "holder": {"name": "Jose Ruis", "id": "A-1"},
        "address": "Calle Reforma 10, Mexico City",
        "amount": 300.5,
        "letter": "Statement note prepared for Jose Ruis, thank you for banking with Nautilus.",
    },
}


def with_prefix(prefix: str) -> str:
    """A folder prefix that always ends in a slash (and is never empty)."""
    prefix = prefix.strip() or DEFAULT_PREFIX
    return prefix if prefix.endswith("/") else prefix + "/"


def prefix_problem(prefix: str) -> str | None:
    """Why a folder prefix is refused, mirroring the file client: relative, no traversal, no null bytes."""
    if "\x00" in prefix:
        return "The folder prefix contains a null byte."
    if prefix.startswith("/"):
        return "The folder prefix must be relative (no leading slash)."
    if ".." in prefix.replace("\\", "/").split("/"):
        return "The folder prefix must not contain '..'."
    return None
