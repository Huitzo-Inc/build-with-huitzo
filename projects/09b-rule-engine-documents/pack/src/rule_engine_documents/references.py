"""
Module: rule_engine_documents.references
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
MAX_ID_LENGTH = 64
ID_PATTERN = re.compile(r"[a-z0-9][a-z0-9_-]{0,63}")

_REF_PATTERN = re.compile(r"\$([a-z0-9][a-z0-9_-]{0,63})(?:\.([A-Za-z_][A-Za-z0-9_]*))?")


@dataclass(frozen=True)
class Reference:
    step: str  # a step id, or "documents"
    field: str | None  # None only for $documents

    @property
    def is_documents(self) -> bool:
        return self.step == DOCUMENTS and self.field is None


def valid_id(text: str) -> bool:
    """A rule or step id: lower-case letters, digits, '-' or '_', at most 64 characters, whole string."""
    return ID_PATTERN.fullmatch(text) is not None


def parse_reference(text: str) -> Reference | None:
    """Parse a reference, or None when the text is not one."""
    match = _REF_PATTERN.fullmatch(text)
    if match is None:
        return None
    step, field = match.group(1), match.group(2)
    if step == DOCUMENTS:
        return Reference(DOCUMENTS, None) if field is None else None
    return Reference(step, field) if field is not None else None


def describe(annotation: Any) -> str:
    """A readable type name for messages, for example list[dict[str, Any]]."""
    return (
        str(annotation).replace("typing.", "")
        if get_origin(annotation)
        else getattr(annotation, "__name__", str(annotation)).replace("typing.", "")
    )


def assignable(source: Any, target: Any) -> bool:
    """Can a value of type `source` be wired into a parameter of type `target`?

    Compares the whole type, element types included. Any matches anything; anything this
    function does not understand is given the benefit of the doubt, so it never rejects a
    wiring that could work.
    """
    if source is Any or target is Any:
        return True
    s_origin, t_origin = get_origin(source), get_origin(target)
    if t_origin in (Union, types.UnionType):
        return any(assignable(source, arm) for arm in get_args(target))
    if s_origin in (Union, types.UnionType):
        return all(assignable(arm, target) for arm in get_args(source))
    if t_origin in (list, dict) or s_origin in (list, dict):
        if (s_origin or source) is not (t_origin or target):
            return False
        s_args, t_args = get_args(source), get_args(target)
        if not s_args or not t_args:
            return True
        return len(s_args) == len(t_args) and all(assignable(a, b) for a, b in zip(s_args, t_args, strict=True))
    if t_origin is not None or s_origin is not None:
        return True  # Literal and friends: not statically comparable
    if source is bool or target is bool:
        return source is target
    if source is int and target is float:
        return True
    return source is target


def field_type(model: type[BaseModel], field: str) -> Any:
    annotation = model.model_fields[field].annotation
    return Any if annotation is None else annotation
