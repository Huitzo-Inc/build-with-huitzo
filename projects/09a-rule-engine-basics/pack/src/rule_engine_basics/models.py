"""
Module: rule_engine_basics.models
Description: The rule format and the report both orchestrators return.
            A rule is data: it names instructions, wires their inputs, and points
            at one boolean field as its verdict.
"""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field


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


class Rule(BaseModel):
    """A program written as data."""

    model_config = ConfigDict(extra="forbid")

    id: str
    description: str = ""
    steps: list[Step]
    verdict: str = Field(description="Reference to a boolean field, for example '$same.equal'.")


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


class RunRuleArgs(BaseModel):
    rule: Rule
    documents: list[dict[str, Any]]
