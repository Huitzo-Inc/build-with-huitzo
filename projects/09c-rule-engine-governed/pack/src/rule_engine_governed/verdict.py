"""
Module: rule_engine_governed.verdict
Description: Verdict expressions: a boolean reference, or all / any / not over other expressions.
            Pure helpers to walk, measure and evaluate the tree.
"""

from __future__ import annotations

from collections.abc import Callable

from rule_engine_governed.models import Expr, VerdictNode

MAX_VERDICT_DEPTH = 5


def references(expr: Expr) -> list[str]:
    """Every leaf reference, left to right."""
    if isinstance(expr, str):
        return [expr]
    found: list[str] = []
    for child in _children(expr):
        found.extend(references(child))
    return found


def depth(expr: Expr) -> int:
    """Levels of operators: a bare reference is 0, {'not': ref} is 1."""
    if isinstance(expr, str):
        return 0
    return 1 + max((depth(c) for c in _children(expr)), default=0)


def empty_operators(expr: Expr) -> int:
    """How many all/any operators have no operands (they would be vacuously true or false)."""
    if isinstance(expr, str):
        return 0
    own = 1 if (expr.all_ is not None and not expr.all_) or (expr.any_ is not None and not expr.any_) else 0
    return own + sum(empty_operators(c) for c in _children(expr))


def evaluate(expr: Expr, leaf: Callable[[str], bool | None]) -> bool | None:
    """Three-valued (Kleene) evaluation: True, False, or None for unknown.

    all: false if any false, else unknown if any unknown, else true.
    any: true if any true, else unknown if any unknown, else false.
    not: swaps true and false; unknown stays unknown.
    """
    if isinstance(expr, str):
        return leaf(expr)
    if expr.all_ is not None:
        results = [evaluate(c, leaf) for c in expr.all_]
        if False in results:
            return False
        return None if None in results else True
    if expr.any_ is not None:
        results = [evaluate(c, leaf) for c in expr.any_]
        if True in results:
            return True
        return None if None in results else False
    assert expr.not_ is not None
    inner = evaluate(expr.not_, leaf)
    return None if inner is None else not inner


def _children(node: object) -> list[Expr]:
    assert isinstance(node, VerdictNode)
    if node.all_ is not None:
        return list(node.all_)
    if node.any_ is not None:
        return list(node.any_)
    return [node.not_] if node.not_ is not None else []
