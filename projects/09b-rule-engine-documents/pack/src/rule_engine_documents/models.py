"""
Module: rule_engine_documents.models
Description: The rule format and the report both orchestrators return.
            A rule is data: it names instructions, wires their inputs, and points
            at one boolean field as its verdict.
"""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator


class Step(BaseModel):
    """One instruction call inside a rule."""

    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    id: str = Field(description="Unique within the rule. Later steps and the verdict refer to it.")
    use: str = Field(description="The instruction command to run, for example 'get-field'.")
    # `with` is a Python keyword, so the field is `with_` and the JSON key is "with".
    with_: dict[str, Any] = Field(
        default_factory=dict, alias="with", description="Fixed parameters for the instruction."
    )
    input: dict[str, str] = Field(
        default_factory=dict,
        description="Argument name to reference: '$documents' or '$<step-id>.<field>'.",
    )


class VerdictGroup(BaseModel):
    """A flat combination of boolean references: every one (`all`) or at least one (`any`)."""

    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    # `all` and `any` shadow Python built-ins, so the fields carry a trailing underscore.
    all_: list[str] | None = Field(default=None, alias="all")
    any_: list[str] | None = Field(default=None, alias="any")

    @model_validator(mode="after")
    def _exactly_one(self) -> VerdictGroup:
        if (self.all_ is None) == (self.any_ is None):
            raise ValueError("A verdict group needs exactly one of 'all' or 'any'.")
        return self

    @property
    def operator(self) -> Literal["all", "any"]:
        return "all" if self.all_ is not None else "any"

    @property
    def references(self) -> list[str]:
        return (self.all_ if self.all_ is not None else self.any_) or []


class Rule(BaseModel):
    """A program written as data."""

    model_config = ConfigDict(extra="forbid")

    id: str
    description: str = ""
    steps: list[Step]
    verdict: str | VerdictGroup = Field(
        description="A reference to a boolean field ('$same.equal'), or {'all': [refs]} or {'any': [refs]}."
    )

    @property
    def verdict_references(self) -> list[str]:
        return [self.verdict] if isinstance(self.verdict, str) else self.verdict.references


Engine = Literal["commands", "pipeline"]


class StepRecord(BaseModel):
    id: str
    use: str
    ok: bool
    output: dict[str, Any] = Field(default_factory=dict)
    duration_ms: float = 0.0


class RuleReport(BaseModel):
    """What both orchestrators return."""

    rule_id: str
    passed: bool
    engine: Engine
    steps: list[StepRecord]
    failing_documents: list[int] = Field(
        description="Indexes of documents flagged by any step (missing, outlier or shape failure)."
    )
    problems: list[str] = Field(description="Why the rule was refused or a step failed. Empty on a clean run.")


class Evidence(BaseModel):
    """One reason a document failed one rule, tied to the file it came from."""

    path: str
    rule_id: str
    step_id: str
    problem: str


class RulesetReport(BaseModel):
    prefix: str
    documents: list[str] = Field(description="The files that were checked, in order.")
    passed: bool = Field(description="Every rule passed, every file was readable, and nothing went wrong.")
    rules: list[RuleReport]
    evidence: list[Evidence]
    problems: list[str] = Field(description="Why the run was refused, a rule could not run, or a file was skipped.")
