"""
Module: rule_engine_governed.models
Description: The rule format, the report, and the audit record.
            A rule is data: it names instructions (or other saved rules), wires their
            inputs, and points at a boolean expression as its verdict.
"""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

Outcome = Literal["pass", "fail", "needs_review"]


class Step(BaseModel):
    """One instruction call inside a rule, or one saved rule run over the same documents."""

    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    id: str = Field(description="Unique within the rule. Later steps and the verdict refer to it.")
    use: str = Field(description="The instruction to run (for example 'get-field'), or 'rule' to run a saved rule.")
    rule: str | None = Field(default=None, description="With use 'rule': the id of the saved rule to run.")
    # `with` is a Python keyword, so the field is `with_` and the JSON key is "with".
    with_: dict[str, Any] = Field(
        default_factory=dict, alias="with", description="Fixed parameters for the instruction."
    )
    input: dict[str, str] = Field(
        default_factory=dict,
        description="Argument name to reference: '$documents' or '$<step-id>.<field>'.",
    )


class VerdictNode(BaseModel):
    """One operator of a verdict expression: `all`, `any` (lists) or `not` (one expression)."""

    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    # `all`, `any` and `not` are Python words, so the fields carry a trailing underscore.
    all_: list[Expr] | None = Field(default=None, alias="all")
    any_: list[Expr] | None = Field(default=None, alias="any")
    not_: Expr | None = Field(default=None, alias="not")

    @model_validator(mode="after")
    def _exactly_one(self) -> VerdictNode:
        if sum(v is not None for v in (self.all_, self.any_, self.not_)) != 1:
            raise ValueError("A verdict operator needs exactly one of 'all', 'any' or 'not'.")
        return self


Expr = str | VerdictNode
VerdictNode.model_rebuild()


class Rule(BaseModel):
    """A program written as data."""

    model_config = ConfigDict(extra="forbid")

    id: str
    description: str = ""
    steps: list[Step]
    verdict: Expr = Field(
        description=(
            "A reference to a boolean field ('$same.equal'), or an expression: "
            "{'all': [...]}, {'any': [...]}, {'not': ...}, nested up to 5 deep."
        )
    )


class StoredRule(BaseModel):
    """A rule as saved: the rule, a version counter and a content hash."""

    rule: Rule
    version: int = Field(ge=1)
    hash: str = Field(description="sha256 of the rule's canonical JSON.")


Engine = Literal["commands"]


class StepRecord(BaseModel):
    id: str
    use: str
    ok: bool
    output: dict[str, Any] = Field(default_factory=dict)
    duration_ms: float = 0.0
    model_calls: int = 0
    # For a 'rule' step: the full report of the rule it ran.
    sub_report: RuleReport | None = None


class RuleReport(BaseModel):
    """The result of one rule over one set of documents."""

    rule_id: str
    outcome: Outcome
    passed: bool = Field(description="True only when the outcome is 'pass'.")
    engine: Engine = "commands"
    steps: list[StepRecord]
    failing_documents: list[int] = Field(
        description=(
            "Indexes flagged by steps that never touch AI-derived data (missing, outlier, shape failure). "
            "Model output cannot change this list."
        )
    )
    suggested_documents: list[int] = Field(
        default_factory=list,
        description="Indexes flagged by AI-derived steps (outliers, unverified values): a note for the reviewer.",
    )
    suggested: bool | None = Field(
        default=None,
        description=(
            "Only when the outcome is needs_review: the plain true/false verdict if the AI step is believed. "
            "A suggestion for the reviewer, never a result."
        ),
    )
    unverified_documents: list[int] = Field(
        default_factory=list, description="Indexes whose AI-extracted value could not be checked against the text."
    )
    problems: list[str] = Field(description="Why the rule was refused or a step failed. Empty on a clean run.")
    version: int | None = None
    hash: str | None = None


StepRecord.model_rebuild()


class Evidence(BaseModel):
    """One reason a document failed (or needs a person for) one rule, tied to the file it came from."""

    path: str
    rule_id: str
    step_id: str
    problem: str
    via: str | None = Field(
        default=None, description="Set when the finding comes from a rule run as a step of this one."
    )


class RulesetReport(BaseModel):
    run_id: str | None = Field(default=None, description="The audit record of this run, when one was written.")
    prefix: str
    documents: list[str] = Field(description="The files that were checked, in order.")
    outcome: Outcome
    passed: bool = Field(description="True only when the overall outcome is 'pass'.")
    rules: list[RuleReport]
    evidence: list[Evidence]
    problems: list[str] = Field(description="Why the run was refused, a rule could not run, or a file was skipped.")


# --- the audit record -------------------------------------------------------


class AuditDocument(BaseModel):
    path: str
    sha256: str


class AuditRuleUse(BaseModel):
    rule_id: str
    version: int | None
    hash: str | None


class AuditAI(BaseModel):
    """What an AI step asked and what came back, as digests. Never the text or the values."""

    entity: str
    profile: str
    prompt_sha256: str | None
    proposals: int
    proposal_digests: list[str | None]
    verified_indexes: list[int]
    model_error: str | None = Field(
        default=None, description="Exception type name if the model call raised. No message."
    )
    capped: list[str] = Field(default_factory=list, description="Lists cut to the record's list cap.")


class AuditStep(BaseModel):
    rule_id: str
    step_id: str
    use: str
    fixed_parameters: dict[str, Any]
    ok: bool = True
    output: dict[str, Any] = Field(description="Verdict-relevant fields as they are; values and records as digests.")
    capped: list[str] = Field(default_factory=list, description="Output lists cut to the record's list cap.")
    model_calls: int
    ai: AuditAI | None = None


class AuditRule(BaseModel):
    rule_id: str
    version: int | None
    hash: str | None
    outcome: Outcome
    used_rules: list[AuditRuleUse] = Field(description="Every rule this one ran as a step, however deep.")
    problems: list[str]


class RunRecord(BaseModel):
    run_id: str
    started_at: str = Field(description="UTC, ISO 8601.")
    prefix: str
    documents: list[AuditDocument]
    rules: list[AuditRule]
    steps: list[AuditStep]
    model_called: bool
    model_calls: int
    outcome: Outcome
    problems: list[str]
