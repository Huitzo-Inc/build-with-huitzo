"""
Module: rule_engine_documents.engine
Description: The control unit's pure logic: validate a rule before anything runs, resolve
            references, and run the steps through an injected `execute` callable.
            Nothing here touches ctx, so all of it is unit-testable.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from time import perf_counter
from typing import Annotated, Any

from pydantic import BaseModel, TypeAdapter, ValidationError

from rule_engine_documents.models import Engine, Rule, RuleReport, Step, StepRecord, VerdictGroup
from rule_engine_documents.references import (
    DOCUMENTS,
    MAX_ID_LENGTH,
    Reference,
    assignable,
    describe,
    field_type,
    parse_reference,
    valid_id,
)
from rule_engine_documents.registry import INSTRUCTIONS

Execute = Callable[[str, dict[str, Any]], Awaitable[Any]]


# --------------------------------------------------------------------------- #
# Validation: everything we can know before running a single instruction.
# --------------------------------------------------------------------------- #
def _shown(text: str, limit: int = 40) -> str:
    """An id for a message: one line, and cut short if it is very long."""
    text = text.replace("\n", "\\n")
    return text if len(text) <= limit else text[:limit] + "..."


def validate_rule(rule: Rule) -> list[str]:
    """Return human-readable problems. An empty list means the rule is safe to run."""
    problems: list[str] = []
    if not valid_id(rule.id):
        problems.append(
            f"Rule id '{_shown(rule.id)}' must be 1 to {MAX_ID_LENGTH} characters: lower-case letters, digits, '-' or '_'."
        )
    if not rule.steps:
        problems.append("The rule has no steps.")

    seen: dict[str, str] = {}  # step id -> instruction name ("" when unknown)
    all_ids = [s.id for s in rule.steps]
    for step in rule.steps:
        where = f"Step '{step.id}'"
        if not valid_id(step.id) or step.id == DOCUMENTS:
            problems.append(f"{where}: the id must be lower-case letters, digits, '-' or '_', and not 'documents'.")
        if step.id in seen:
            # The root problem, reported once. Later references to this id are ambiguous,
            # so they are not checked (seen is blanked below, like an unknown instruction).
            problems.append(f"{where}: duplicate step id.")
            seen[step.id] = ""
            continue
        instruction = INSTRUCTIONS.get(step.use)
        if instruction is None:
            known = ", ".join(sorted(INSTRUCTIONS))
            problems.append(f"{where}: unknown instruction '{step.use}'. Available: {known}.")
        else:
            problems.extend(_check_step(step, instruction.args_model, instruction.inputs, seen, all_ids))
        seen.setdefault(step.id, step.use if instruction else "")

    problems.extend(_check_verdict(rule, seen))
    return problems


def _check_step(
    step: Step, args_model: type[BaseModel], inputs: tuple[str, ...], seen: dict[str, str], all_ids: list[str]
) -> list[str]:
    where = f"Step '{step.id}'"
    problems: list[str] = []
    fields = args_model.model_fields

    for key, value in step.with_.items():
        if key in inputs:
            problems.append(
                f"{where}: '{key}' is a batch input of '{step.use}'. Set it through 'input' from '$documents' "
                f"or an earlier step, not through 'with', so every value traces back to a document."
            )
            continue
        if key not in fields:
            problems.append(f"{where}: '{step.use}' has no parameter '{key}' (parameters: {', '.join(fields)}).")
            continue
        try:
            # The annotation plus the field's constraints (min_length and so on).
            annotation = field_type(args_model, key)
            metadata = fields[key].metadata
            adapter: TypeAdapter[Any] = TypeAdapter(Annotated[(annotation, *metadata)] if metadata else annotation)
            adapter.validate_python(value)
        except ValidationError as exc:
            problems.append(f"{where}: the fixed value for '{key}' is not valid: {exc.errors()[0]['msg']}.")

    for key, text in step.input.items():
        if key not in fields:
            problems.append(f"{where}: '{step.use}' has no input '{key}' (inputs: {', '.join(fields)}).")
            continue
        if key in step.with_:
            problems.append(f"{where}: '{key}' is set in both 'with' and 'input'.")
        problems.extend(_check_reference(where, key, text, field_type(args_model, key), seen, all_ids))

    supplied = set(step.with_) | set(step.input)
    for key, info in fields.items():
        if info.is_required() and key not in supplied:
            problems.append(f"{where}: '{step.use}' needs '{key}' in 'with' or 'input'.")
    return problems


def _check_reference(
    where: str, key: str, text: str, target: Any, seen: dict[str, str], all_ids: list[str]
) -> list[str]:
    ref = parse_reference(text)
    if ref is None:
        return [
            f"{where}: input '{key}' is '{text}', which is not a reference (use '$documents' or '$<step>.<field>')."
        ]
    if ref.is_documents:
        source: Any = list[dict[str, Any]]
    else:
        problem, source = _resolve_kind(ref, seen, all_ids)
        if problem:
            return [f"{where}: input '{key}': {problem}"]
    if not assignable(source, target):
        return [f"{where}: input '{key}' expects {describe(target)} but '{text}' is {describe(source)}."]
    return []


def _resolve_kind(ref: Reference, seen: dict[str, str], all_ids: list[str]) -> tuple[str | None, Any]:
    """Check that a step reference points at an earlier step's real result field."""
    if ref.step not in seen:
        if ref.step in all_ids:
            return f"'${ref.step}' is a later step. A step can only read earlier steps.", Any
        return f"'${ref.step}' is not a step in this rule.", Any
    instruction = INSTRUCTIONS.get(seen[ref.step])
    if instruction is None:
        return None, Any  # that step already reported its own problem
    assert ref.field is not None
    if ref.field not in instruction.result_model.model_fields:
        have = ", ".join(instruction.result_model.model_fields)
        return f"'{ref.step}' ({seen[ref.step]}) has no output '{ref.field}' (outputs: {have}).", Any
    return None, field_type(instruction.result_model, ref.field)


def _check_verdict(rule: Rule, seen: dict[str, str]) -> list[str]:
    refs = rule.verdict_references
    if not refs:
        return ["The verdict group has no references."]
    problems: list[str] = []
    for text in refs:
        ref = parse_reference(text)
        if ref is None or ref.is_documents:
            problems.append(f"The verdict '{text}' must be a reference like '$<step>.<field>'.")
            continue
        problem, found = _resolve_kind(ref, seen, [s.id for s in rule.steps])
        if problem:
            problems.append(f"The verdict: {problem}")
        elif found is not Any and found is not bool:
            problems.append(f"The verdict '{text}' must be a boolean field, but it is {describe(found)}.")
    return problems


def preflight(rule: Rule, documents: list[dict[str, Any]]) -> list[str]:
    """Everything both orchestrators check before dispatching anything."""
    problems = validate_rule(rule)
    if not documents:
        problems.append("No documents were given. A rule over nothing proves nothing, so it is not run.")
    return problems


# --------------------------------------------------------------------------- #
# Running
# --------------------------------------------------------------------------- #
def resolve(ref: Reference, documents: list[dict[str, Any]], outputs: dict[str, dict[str, Any]]) -> Any:
    if ref.is_documents:
        return documents
    assert ref.field is not None
    return outputs[ref.step][ref.field]


def build_args(step: Step, documents: list[dict[str, Any]], outputs: dict[str, dict[str, Any]]) -> dict[str, Any]:
    args = dict(step.with_)
    for key, text in step.input.items():
        ref = parse_reference(text)
        assert ref is not None  # validate_rule has already accepted this rule
        args[key] = resolve(ref, documents, outputs)
    return args


def failing_documents(outputs: dict[str, dict[str, Any]], rule: Rule) -> list[int]:
    """Union of the document indexes flagged by every step that produced output."""
    flagged: set[int] = set()
    for step in rule.steps:
        if step.id in outputs:
            instruction = INSTRUCTIONS[step.use]
            flagged.update(instruction.failing(instruction.result_model.model_validate(outputs[step.id])))
    return sorted(flagged)


def refused(rule: Rule, engine: Engine, problems: list[str]) -> RuleReport:
    """The report for a rule that was not run."""
    return RuleReport(rule_id=rule.id, passed=False, engine=engine, steps=[], failing_documents=[], problems=problems)


def verdict_of(rule: Rule, outputs: dict[str, dict[str, Any]]) -> bool:
    """Evaluate the verdict: one reference, or all / any of a flat list of them."""
    values = []
    for text in rule.verdict_references:
        ref = parse_reference(text)
        assert ref is not None and ref.field is not None
        values.append(outputs[ref.step][ref.field] is True)
    if isinstance(rule.verdict, VerdictGroup) and rule.verdict.operator == "any":
        return any(values)
    return all(values)


async def run_steps(rule: Rule, documents: list[dict[str, Any]], execute: Execute) -> RuleReport:
    """Run a validated rule one step at a time. One dispatch per step, whatever the batch size."""
    outputs: dict[str, dict[str, Any]] = {}
    records: list[StepRecord] = []
    problems: list[str] = []
    for step in rule.steps:
        instruction = INSTRUCTIONS[step.use]
        started = perf_counter()
        try:
            raw = await execute(step.use, build_args(step, documents, outputs))
            # The Hub hands back a plain dict, so re-validate it into the result model.
            result = instruction.result_model.model_validate(raw)
        except Exception as exc:  # noqa: BLE001 - any failure becomes a report line
            records.append(
                StepRecord(
                    id=step.id,
                    use=step.use,
                    ok=False,
                    output={"error": f"{type(exc).__name__}: {exc}"},
                    duration_ms=round((perf_counter() - started) * 1000, 2),
                )
            )
            problems.append(f"Step '{step.id}' ({step.use}) failed: {type(exc).__name__}: {exc}")
            break
        outputs[step.id] = result.model_dump()
        records.append(
            StepRecord(
                id=step.id,
                use=step.use,
                ok=True,
                output=outputs[step.id],
                duration_ms=round((perf_counter() - started) * 1000, 2),
            )
        )
    complete = not problems
    return RuleReport(
        rule_id=rule.id,
        passed=complete and verdict_of(rule, outputs),
        engine="commands",
        steps=records,
        failing_documents=failing_documents(outputs, rule),
        problems=problems,
    )
