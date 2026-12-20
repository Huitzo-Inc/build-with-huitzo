"""
Module: rule_engine_basics.references
Description: The reference grammar and the small type check that goes with it.
            A reference is '$documents' or '$<step-id>.<field>'.
"""

from __future__ import annotations

import re
import types
from dataclasses import dataclass
from typing import Any, Union, get_args, get_origin

from pydantic import BaseModel

DOCUMENTS = "documents"
ID_PATTERN = re.compile(r"^[a-z0-9][a-z0-9_-]*$")
_REF_PATTERN = re.compile(r"^\$([a-z0-9][a-z0-9_-]*)(?:\.([A-Za-z_][A-Za-z0-9_]*))?$")


@dataclass(frozen=True)
class Reference:
    step: str  # a step id, or "documents"
    field: str | None  # None only for $documents

    @property
    def is_documents(self) -> bool:
        return self.step == DOCUMENTS and self.field is None


def parse_reference(text: str) -> Reference | None:
    """Parse a reference, or None when the text is not one."""
    match = _REF_PATTERN.match(text)
    if match is None:
        return None
    step, field = match.group(1), match.group(2)
    if step == DOCUMENTS:
        return Reference(DOCUMENTS, None) if field is None else None
    return Reference(step, field) if field is not None else None


def kind_of(annotation: Any) -> str:
    """A coarse type for a field: list, dict, bool, number, string, or any."""
    origin = get_origin(annotation)
    if origin in (Union, types.UnionType):
        kinds = {kind_of(a) for a in get_args(annotation) if a is not type(None)}
        return kinds.pop() if len(kinds) == 1 else "any"
    if origin is not None:
        annotation = origin
    if annotation is list:
        return "list"
    if annotation is dict:
        return "dict"
    if annotation is bool:
        return "bool"
    if annotation in (int, float):
        return "number"
    if annotation is str:
        return "string"
    return "any"


def field_kind(model: type[BaseModel], field: str) -> str:
    return kind_of(model.model_fields[field].annotation)


def compatible(source: str, target: str) -> bool:
    return "any" in (source, target) or source == target
