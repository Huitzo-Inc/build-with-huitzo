"""
Module: rule_engine_governed.commands.runs
Description: Read the audit records back: one run by id, or a summary of every run.
"""

from __future__ import annotations

from huitzo_sdk import Context, command
from pydantic import BaseModel, Field, ValidationError

from rule_engine_governed.models import Outcome, RunRecord
from rule_engine_governed.references import valid_id
from rule_engine_governed.store import runs_collection


class GetRunArgs(BaseModel):
    run_id: str = Field(min_length=1, description="The run id a report returned.")


class GetRunResult(BaseModel):
    found: bool
    run: RunRecord | None
    problems: list[str] = Field(default_factory=list)


@command("get-run", namespace="reef", timeout=30, description="Read the audit record of one run.")
async def get_run(args: GetRunArgs, ctx: Context) -> GetRunResult:
    """The full audit record of a run, or found=false."""
    if not valid_id(args.run_id):
        return GetRunResult(found=False, run=None, problems=[f"'{args.run_id[:40]}' is not a valid run id."])
    try:
        record = await runs_collection(ctx).get(args.run_id)
    except ValidationError:
        return GetRunResult(found=False, run=None, problems=["The stored record no longer fits the record format."])
    return GetRunResult(found=record is not None, run=record)


class ListRunsArgs(BaseModel):
    pass


class RunSummary(BaseModel):
    run_id: str
    started_at: str
    prefix: str
    outcome: Outcome
    documents: int
    model_calls: int


class ListRunsResult(BaseModel):
    runs: list[RunSummary] = Field(description="Newest first.")
    unreadable: list[str] = Field(default_factory=list, description="Run ids whose record could not be read.")


@command("list-runs", namespace="reef", timeout=30, description="List the audit records of past runs, newest first.")
async def list_runs(args: ListRunsArgs, ctx: Context) -> ListRunsResult:
    """A summary line per stored run."""
    collection = runs_collection(ctx)
    summaries: list[RunSummary] = []
    unreadable: list[str] = []
    for run_id in await collection.ids():
        try:
            record = await collection.get(run_id)
        except ValidationError:
            unreadable.append(run_id)
            continue
        if record is not None:
            summaries.append(
                RunSummary(
                    run_id=record.run_id,
                    started_at=record.started_at,
                    prefix=record.prefix,
                    outcome=record.outcome,
                    documents=len(record.documents),
                    model_calls=record.model_calls,
                )
            )
    summaries.sort(key=lambda s: (s.started_at, s.run_id), reverse=True)
    return ListRunsResult(runs=summaries, unreadable=sorted(unreadable))
