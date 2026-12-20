"""
Module: rule_engine_documents.commands.load_documents
Description: Read every JSON document under a folder prefix in the tenant's file storage.
            A file that is not a JSON object is reported, never a crash.
"""

from __future__ import annotations

from typing import Any

from huitzo_sdk import Context, command
from pydantic import BaseModel, Field

from rule_engine_documents.samples import with_prefix


class LoadDocumentsArgs(BaseModel):
    prefix: str = Field(description="The folder to read, for example 'rule-engine/onboarding/'.")


class SkippedFile(BaseModel):
    path: str
    problem: str


class LoadDocumentsResult(BaseModel):
    records: list[dict[str, Any]] = Field(description="The documents, in path order.")
    paths: list[str] = Field(description="The file behind each record, same order.")
    skipped: list[SkippedFile] = Field(description="Files that could not be used, and why.")


def listed_path(entry: Any) -> str | None:
    """ctx.files.list returns dicts like {'path': '...'}; accept a bare string too."""
    if isinstance(entry, dict):
        path = entry.get("path")
        return path if isinstance(path, str) else None
    return entry if isinstance(entry, str) else None


@command(
    "load-documents",
    namespace="reef",
    timeout=60,
    description="Read every JSON document under a folder prefix in file storage.",
)
async def load_documents(args: LoadDocumentsArgs, ctx: Context) -> LoadDocumentsResult:
    """Read the JSON documents under a prefix, reporting files that are not usable."""
    records: list[dict[str, Any]] = []
    paths: list[str] = []
    skipped: list[SkippedFile] = []
    listed = [p for p in (listed_path(e) for e in await ctx.files.list(with_prefix(args.prefix))) if p]
    for path in sorted(listed):
        try:
            content = await ctx.files.read_json(path)
        except Exception as exc:  # noqa: BLE001 - a bad file is a report line, not a crash
            skipped.append(SkippedFile(path=path, problem=f"not readable as JSON ({type(exc).__name__})"))
            continue
        if not isinstance(content, dict):
            skipped.append(SkippedFile(path=path, problem="not a JSON object"))
            continue
        records.append(content)
        paths.append(path)
    return LoadDocumentsResult(records=records, paths=paths, skipped=skipped)
