"""Pytest configuration for rule-engine-basics.

The SDK ships no mock for ``ctx.commands`` or ``ctx.pipeline``, so this file builds two
small fakes. Both route to the pack's REAL command functions, so a test exercises the
same code the Hub runs:

* ``FakeCommands.execute(name, args)`` behaves like the Hub's dispatch: unknown names
  raise ``CommandNotFoundError``, args are validated, and the result is a plain dict.
  It records every call, which is how the tests prove "nothing was dispatched".
* ``FakePipelineClient`` implements the documented stage wiring: the first stage gets
  ``{**config, **initial_args}`` and every later one ``{**config, **previous_output}``.
"""

from __future__ import annotations

import json
import sys
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import MagicMock

import pytest
from huitzo_sdk.errors import CommandNotFoundError, PipelineError
from huitzo_sdk.pipeline.types import PipeChunk, PipelineResult, PipelineStatus, StageResult

PACK_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PACK_DIR / "src"))

from rule_engine_basics.commands.get_field import get_field
from rule_engine_basics.commands.run_rule import run_rule
from rule_engine_basics.commands.run_rule_pipeline import run_rule_pipeline
from rule_engine_basics.commands.texts_equal import texts_equal
from rule_engine_basics.commands.validate_shape import validate_shape

# Every command in the pack, by the short name the Hub dispatches on.
PACK_COMMANDS = {
    "get-field": get_field,
    "texts-equal": texts_equal,
    "validate-shape": validate_shape,
    "run-rule": run_rule,
    "run-rule-pipeline": run_rule_pipeline,
}


class FakeCommands:
    def __init__(self, ctx: Any) -> None:
        self._ctx = ctx
        self.calls: list[tuple[str, dict[str, Any]]] = []

    async def execute(self, name: str, args: dict[str, Any]) -> dict[str, Any]:
        self.calls.append((name, args))
        fn = PACK_COMMANDS.get(name)
        if fn is None:
            raise CommandNotFoundError(command=name, namespace="reef")
        result = await fn(args, self._ctx)
        return result.model_dump()  # type: ignore[no-any-return]


class FakePipelineBuilder:
    def __init__(self, ctx: Any, name: str, timeout: int) -> None:
        self._ctx = ctx
        self.name = name
        self.timeout = timeout
        self.stages: list[dict[str, Any]] = []
        self.initial_args: dict[str, Any] | None = None

    def add_stage(
        self, command: str, *, config: dict[str, Any] | None = None, name: str | None = None, **_: Any
    ) -> FakePipelineBuilder:
        self.stages.append(
            {"name": name or f"stage_{len(self.stages)}", "command": command, "config": dict(config or {})}
        )
        return self

    async def execute(self, initial_args: dict[str, Any], **_: Any) -> PipelineResult:
        self.initial_args = initial_args
        now = datetime.now(UTC)
        data: dict[str, Any] = dict(initial_args)
        results: list[StageResult] = []
        for index, stage in enumerate(self.stages):
            payload = {**stage["config"], **data}  # the previous output wins on a clash
            short = stage["command"].split(":")[-1]
            try:
                out = (await PACK_COMMANDS[short](payload, self._ctx)).model_dump()
            except Exception as exc:
                # Like the backend: a failed stage raises, carrying the stages so far.
                results.append(
                    StageResult(
                        stage_index=index,
                        stage_name=stage["name"],
                        status="failed",
                        chunks_emitted=0,
                        duration_ms=1.0,
                        error={"message": f"{type(exc).__name__}: {exc}"},
                    )
                )
                raise PipelineError(
                    f"Stage '{stage['name']}' failed",
                    failed_stage_index=index,
                    failed_stage_name=stage["name"],
                    partial_results=results,
                    original_error=exc,
                ) from exc
            data = out
            results.append(
                StageResult(
                    stage_index=index, stage_name=stage["name"], status="success", chunks_emitted=1, duration_ms=1.5
                )
            )
        return PipelineResult(
            id="p",
            correlation_id="c",
            status=PipelineStatus.SUCCESS,
            stage_results=results,
            final_output=[PipeChunk(data=data, index=0, is_last=True)],
            started_at=now,
        )


class FakePipelineClient:
    def __init__(self, ctx: Any) -> None:
        self._ctx = ctx
        self.builders: list[FakePipelineBuilder] = []

    def create(self, name: str, *, timeout: int = 300) -> FakePipelineBuilder:
        builder = FakePipelineBuilder(self._ctx, name, timeout)
        self.builders.append(builder)
        return builder


@pytest.fixture()
def ctx() -> MagicMock:
    c = MagicMock()
    c.log = MagicMock()
    c.namespace = "reef"
    c.commands = FakeCommands(c)
    c.pipeline = FakePipelineClient(c)
    return c  # type: ignore[no-any-return]


def load_json(*parts: str) -> Any:
    return json.loads(PACK_DIR.joinpath(*parts).read_text(encoding="utf-8"))


@pytest.fixture()
def rules() -> SimpleNamespace:
    return SimpleNamespace(
        name_match=load_json("rules", "name-match.json"),
        shape_check=load_json("rules", "shape-check.json"),
        with_ids=load_json("rules", "name-match-with-ids.json"),
    )


@pytest.fixture()
def docs() -> SimpleNamespace:
    return SimpleNamespace(
        match=load_json("samples", "documents-match.json"),
        mismatch=load_json("samples", "documents-mismatch.json"),
    )
