"""
Module: rule_engine_basics.pipeline_compile
Description: Compile a rule into runtime pipeline stages. Pure: no ctx, no I/O.
            A pipeline is strictly linear and its stages are wired by key name only:
            a stage receives {**config, **previous_output}. So only rules shaped like that
            compile: step 1 reads '$documents', every later step reads only the step right
            before it, through same-named fields, and the verdict reads the last step.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from rule_engine_basics import PACK_NAME
from rule_engine_basics.models import Rule
from rule_engine_basics.references import parse_reference
from rule_engine_basics.registry import INSTRUCTIONS

MAX_STAGES = 32
NOT_LINEAR = "This rule is valid but not linear, so run-rule-pipeline cannot run it. Use run-rule."


@dataclass(frozen=True)
class StageSpec:
    name: str
    command: str  # "<pack>:<command>"
    config: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class CompiledPipeline:
    stages: list[StageSpec]
    # Argument names of the first stage that receive the documents.
    document_args: list[str]

    def initial_args(self, documents: list[dict[str, Any]]) -> dict[str, Any]:
        return {name: documents for name in self.document_args}


def linear_problems(rule: Rule) -> list[str]:
    """Why a valid rule cannot run as a pipeline. Empty means it compiles."""
    problems: list[str] = []
    if len(rule.steps) > MAX_STAGES:
        problems.append(f"A pipeline holds at most {MAX_STAGES} stages; this rule has {len(rule.steps)}.")
    for index, step in enumerate(rule.steps):
        where = f"Step '{step.id}'"
        previous = rule.steps[index - 1] if index else None
        for key, text in step.input.items():
            ref = parse_reference(text)
            assert ref is not None
            if previous is None:
                if not ref.is_documents:
                    problems.append(f"{where}: the first step may only read '$documents'.")
            elif ref.is_documents:
                problems.append(f"{where}: reads '$documents' again, but a stage only sees the step before it.")
            elif ref.step != previous.id:
                problems.append(
                    f"{where}: input '{key}' reads '{text}', but a stage only sees the step directly "
                    f"before it ('{previous.id}')."
                )
            elif ref.field != key:
                problems.append(
                    f"{where}: input '{key}' reads '{text}'. Pipeline stages are wired by key name, "
                    f"so the field must also be called '{key}'."
                )
        if previous is not None:
            carried = set(INSTRUCTIONS[previous.use].result_model.model_fields)
            args = set(INSTRUCTIONS[step.use].args_model.model_fields)
            for key in sorted((carried & args) - set(step.input)):
                problems.append(
                    f"{where}: the pipeline would pass '{previous.id}.{key}' into '{key}' on its own; "
                    f"declare it in 'input' or this rule behaves differently under run-rule."
                )
            for key in sorted(set(step.with_) & carried):
                problems.append(
                    f"{where}: the fixed value for '{key}' would be overwritten by the previous stage's '{key}'."
                )
    last = rule.steps[-1]
    verdict = parse_reference(rule.verdict)
    if verdict is None or verdict.step != last.id:
        problems.append(
            f"The verdict must read the last step ('{last.id}'): a pipeline only returns the last stage's output."
        )
    if problems:
        problems.append(NOT_LINEAR)
    return problems


def compile_pipeline(rule: Rule) -> CompiledPipeline:
    """Turn a linear rule into stage specs. Call linear_problems first."""
    stages = [
        StageSpec(name=step.id, command=f"{PACK_NAME}:{step.use}", config=dict(step.with_)) for step in rule.steps
    ]
    first = rule.steps[0]
    return CompiledPipeline(stages=stages, document_args=sorted(first.input))
