"""
Module: rule_engine_governed.engine
Description: The control unit's pure logic: validate a rule before anything runs, resolve
            references, and run the steps through an injected `execute` callable.
            Nothing here touches ctx, so all of it is unit-testable.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable, Mapping
from time import perf_counter
from typing import Annotated, Any

from pydantic import BaseModel, TypeAdapter, ValidationError

from rule_engine_governed.composition import (
    MAX_RULE_DEPTH,
    RULE_STEP,
    RULE_STEP_FIELDS,
    composition_problems,
)
from rule_engine_governed.models import Outcome, Rule, RuleReport, Step, StepRecord
from rule_engine_governed.outcome import ai_tainted_steps, decide_outcome, verdict_dependencies
from rule_engine_governed.references import (
    DOCUMENTS,
    MAX_ID_LENGTH,
    Reference,
    assignable,
    describe,
    field_type,
    parse_reference,
    valid_id,
)
from rule_engine_governed.registry import INSTRUCTIONS
from rule_engine_governed.verdict import MAX_VERDICT_DEPTH, depth, empty_operators, evaluate, references

Execute = Callable[[str, dict[str, Any]], Awaitable[Any]]


# --------------------------------------------------------------------------- #
# Validation: everything we can know before running a single instruction.
# --------------------------------------------------------------------------- #
def _shown(text: str, limit: int = 40) -> str:
    """An id for a message: one line, and cut short if it is very long."""
    text = text.replace("\n", "\\n")
    return text if len(text) <= limit else text[:limit] + "..."


def validate_rule(rule: Rule, known: Mapping[str, Rule] | None = None) -> list[str]:
    """Return human-readable problems. An empty list means the rule is safe to run.

    `known` holds the saved rules this rule may run as steps. Pass the closure of saved rules
    reachable from the rule; with none, a 'rule' step is reported as pointing at nothing.
    """
    known = known or {}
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
        if step.use == RULE_STEP:
            problems.extend(_check_rule_step(step, known))
            seen[step.id] = RULE_STEP
            continue
        instruction = INSTRUCTIONS.get(step.use)
        if instruction is None:
            available = ", ".join(sorted(INSTRUCTIONS))
            problems.append(
                f"{where}: unknown instruction '{step.use}'. Available: {available}, or 'rule' to run a saved rule."
            )
        else:
            problems.extend(_check_step(step, instruction.args_model, instruction.inputs, seen, all_ids))
        seen.setdefault(step.id, step.use if instruction else "")

    problems.extend(_check_verdict(rule, seen))
    problems.extend(composition_problems(rule, known))
    return problems


def _check_rule_step(step: Step, known: Mapping[str, Rule]) -> list[str]:
    """A step that runs another saved rule: it takes no parameters and no inputs."""
    where = f"Step '{step.id}'"
    if not step.rule:
        return [f"{where}: a 'rule' step needs 'rule', the id of a saved rule."]
    problems: list[str] = []
    if step.with_ or step.input:
        problems.append(
            f"{where}: a 'rule' step takes no 'with' or 'input'; the rule it runs reads the same documents."
        )
    if not valid_id(step.rule):
        problems.append(f"{where}: '{_shown(step.rule)}' is not a valid rule id.")
    elif step.rule not in known:
        problems.append(
            f"{where}: no saved rule '{step.rule}' (it is missing, unreadable, or failed its integrity check)."
        )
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
    assert ref.field is not None
    if seen[ref.step] == RULE_STEP:
        if ref.field not in RULE_STEP_FIELDS:
            return f"'{ref.step}' (a rule) has no output '{ref.field}' (outputs: {', '.join(RULE_STEP_FIELDS)}).", Any
        return None, bool
    instruction = INSTRUCTIONS.get(seen[ref.step])
    if instruction is None:
        return None, Any  # that step already reported its own problem
    if ref.field not in instruction.result_model.model_fields:
        have = ", ".join(instruction.result_model.model_fields)
        return f"'{ref.step}' ({seen[ref.step]}) has no output '{ref.field}' (outputs: {have}).", Any
    return None, field_type(instruction.result_model, ref.field)


def _check_verdict(rule: Rule, seen: dict[str, str]) -> list[str]:
    problems: list[str] = []
    if empty_operators(rule.verdict):
        problems.append("The verdict has an 'all' or 'any' with no references in it.")
    if depth(rule.verdict) > MAX_VERDICT_DEPTH:
        problems.append(f"The verdict is nested {depth(rule.verdict)} deep; the limit is {MAX_VERDICT_DEPTH}.")
    for text in references(rule.verdict):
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


def preflight(rule: Rule, documents: list[dict[str, Any]], known: Mapping[str, Rule] | None = None) -> list[str]:
    """Everything both orchestrators check before dispatching anything."""
    problems = validate_rule(rule, known)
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


def flagged_documents(rule: Rule, records: list[StepRecord]) -> tuple[list[int], list[int]]:
    """Document indexes flagged by the steps that ran: (failing, suggested).

    `failing` comes only from steps that never touch AI-derived data, so model output cannot change it.
    `suggested` holds what AI-tainted steps flagged (outliers and unverified values): a note for the reviewer.
    """
    steps = {s.id: s for s in rule.steps}
    tainted = ai_tainted_steps(rule)
    failing: set[int] = set()
    suggested: set[int] = set()
    for record in records:
        if not record.ok:
            continue
        if record.sub_report is not None:
            failing.update(record.sub_report.failing_documents)
            suggested.update(record.sub_report.suggested_documents)
        elif steps[record.id].use in INSTRUCTIONS:
            instruction = INSTRUCTIONS[steps[record.id].use]
            flagged = instruction.failing(instruction.result_model.model_validate(record.output))
            (suggested if record.id in tainted else failing).update(flagged)
    return sorted(failing), sorted(suggested - failing)


def refused(rule_id: str, problems: list[str]) -> RuleReport:
    """The report for a rule that was not run. Never a pass."""
    return RuleReport(rule_id=rule_id, outcome="fail", passed=False, steps=[], failing_documents=[], problems=problems)


def _plain_leaf(outputs: dict[str, dict[str, Any]]) -> Callable[[str], bool | None]:
    def read(text: str) -> bool | None:
        ref = parse_reference(text)
        assert ref is not None and ref.field is not None
        return outputs[ref.step][ref.field] is True

    return read


def verdict_of(rule: Rule, outputs: dict[str, dict[str, Any]]) -> bool:
    """The plain two-valued verdict over step outputs, as if every AI answer were right."""
    return evaluate(rule.verdict, _plain_leaf(outputs)) is True


def _tri_leaf(
    rule: Rule, outputs: dict[str, dict[str, Any]], tainted: set[str], sub_outcomes: dict[str, Outcome]
) -> Callable[[str], bool | None]:
    """A leaf in three-valued logic: unknown when it reads an AI-tainted step or an unsure sub-rule."""
    kinds = {s.id: s.use for s in rule.steps}

    def read(text: str) -> bool | None:
        ref = parse_reference(text)
        assert ref is not None and ref.field is not None
        if kinds[ref.step] == RULE_STEP:
            outcome = sub_outcomes[ref.step]
            if ref.field == "needs_review":
                return outcome == "needs_review"
            return None if outcome == "needs_review" else outcome == "pass"
        if ref.step in tainted:
            return None
        return outputs[ref.step][ref.field] is True

    return read


Meta = Mapping[str, tuple[int, str]]


async def run_steps(
    rule: Rule,
    documents: list[dict[str, Any]],
    execute: Execute,
    known: Mapping[str, Rule] | None = None,
    meta: Meta | None = None,
    cache: dict[str, RuleReport] | None = None,
) -> RuleReport:
    """Run a validated rule one step at a time. One dispatch per instruction step, whatever the batch size.

    A 'rule' step runs the saved rule it names over the same documents, with its own steps
    dispatched as usual. `known` is the snapshot of saved rules the run uses; `meta` maps a rule id
    to its (version, hash) so reports can carry them. `cache` holds the reports already computed in this
    run, by rule id: a rule used in two places runs once, so the model cannot answer twice differently.
    """
    known = known or {}
    cache = cache if cache is not None else {}
    if rule.id in cache:
        return cache[rule.id]
    outputs: dict[str, dict[str, Any]] = {}
    records: list[StepRecord] = []
    problems: list[str] = []
    carriers: set[str] = set()  # steps whose result holds values that could not be verified
    unverified: set[int] = set()
    by_step_unverified: dict[str, list[int]] = {}
    sub_outcomes: dict[str, Outcome] = {}
    plain_outputs: dict[str, dict[str, Any]] = {}
    for step in rule.steps:
        started = perf_counter()
        sub_report: RuleReport | None = None
        try:
            if step.use == RULE_STEP:
                assert step.rule is not None
                sub_report = await _run_sub_rule(step.rule, documents, execute, known, meta, cache)
                if sub_report.problems:
                    raise _SubRuleFailed(step.rule, sub_report.problems)
                output = {"passed": sub_report.passed, "needs_review": sub_report.outcome == "needs_review"}
                step_unverified = sub_report.unverified_documents
                sub_outcomes[step.id] = sub_report.outcome
                believed = sub_report.suggested if sub_report.outcome == "needs_review" else sub_report.passed
                plain = {"passed": believed is True, "needs_review": output["needs_review"]}
                calls = 0
            else:
                instruction = INSTRUCTIONS[step.use]
                raw = await execute(step.use, build_args(step, documents, outputs))
                # The Hub hands back a plain dict, so re-validate it into the result model.
                result = instruction.result_model.model_validate(raw)
                output = result.model_dump()
                step_unverified = instruction.unverified(result)
                plain = output
                calls = int(output.get("model_calls", 0))
        except Exception as exc:  # noqa: BLE001 - any failure becomes a report line
            records.append(
                StepRecord(
                    id=step.id,
                    use=step.use,
                    ok=False,
                    output={"error": f"{type(exc).__name__}: {exc}"},
                    duration_ms=round((perf_counter() - started) * 1000, 2),
                    sub_report=sub_report,
                )
            )
            problems.append(f"Step '{step.id}' ({step.rule or step.use}) failed: {type(exc).__name__}: {exc}")
            break
        outputs[step.id] = output
        plain_outputs[step.id] = plain
        by_step_unverified[step.id] = list(step_unverified)
        if step_unverified:
            carriers.add(step.id)
        records.append(
            StepRecord(
                id=step.id,
                use=step.use,
                ok=True,
                output=output,
                duration_ms=round((perf_counter() - started) * 1000, 2),
                model_calls=calls,
                sub_report=sub_report,
            )
        )
    complete = not problems
    needed = verdict_dependencies(rule)
    for step_id in carriers & needed if complete else set():
        unverified.update(by_step_unverified[step_id])
    verdict = (
        evaluate(rule.verdict, _tri_leaf(rule, outputs, ai_tainted_steps(rule), sub_outcomes)) if complete else False
    )
    outcome = decide_outcome(complete=complete, verdict=verdict)
    failing, suggested_docs = flagged_documents(rule, records)
    suggested = evaluate(rule.verdict, _plain_leaf(plain_outputs)) is True if outcome == "needs_review" else None
    version, digest = (meta or {}).get(rule.id, (None, None))
    report = RuleReport(
        rule_id=rule.id,
        outcome=outcome,
        passed=outcome == "pass",
        suggested=suggested,
        steps=records,
        failing_documents=failing,
        suggested_documents=suggested_docs,
        unverified_documents=sorted(unverified),
        problems=problems,
        version=version,
        hash=digest,
    )
    cache[rule.id] = report
    return report


class _SubRuleFailed(Exception):
    def __init__(self, rule_id: str, problems: list[str]) -> None:
        super().__init__(f"rule '{rule_id}' could not run: " + "; ".join(problems))


async def _run_sub_rule(
    rule_id: str,
    documents: list[dict[str, Any]],
    execute: Execute,
    known: Mapping[str, Rule],
    meta: Meta | None,
    cache: dict[str, RuleReport],
) -> RuleReport:
    """Run a saved rule as a step. Re-checks it first: it may have changed since the parent was saved."""
    sub = known.get(rule_id)
    if sub is None:
        return refused(rule_id, [f"no saved rule '{rule_id}'."])
    problems = validate_rule(sub, known)
    if problems:
        return refused(rule_id, [f"Saved rule is no longer valid: {p}" for p in problems])
    return await run_steps(sub, documents, execute, known, meta, cache)


__all__ = ["MAX_RULE_DEPTH", "Execute", "build_args", "preflight", "refused", "run_steps", "validate_rule"]
