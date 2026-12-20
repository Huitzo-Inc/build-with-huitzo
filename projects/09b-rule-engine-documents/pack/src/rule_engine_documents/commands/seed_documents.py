"""
Module: rule_engine_documents.commands.seed_documents
Description: Write the sample onboarding documents into the tenant's file storage, so the
            example runs on a fresh Hub. Safe to run twice: it overwrites the same files.
"""

from __future__ import annotations

import json

from huitzo_sdk import Context, command
from pydantic import BaseModel, Field

from rule_engine_documents.samples import DEFAULT_PREFIX, SAMPLE_DOCUMENTS, prefix_problem, with_prefix


class SeedDocumentsArgs(BaseModel):
    prefix: str = Field(default=DEFAULT_PREFIX, description="The folder to write into.")


class SeedDocumentsResult(BaseModel):
    prefix: str
    paths: list[str] = Field(description="The files that were written.")
    problems: list[str] = Field(default_factory=list, description="Why nothing was written, if it was refused.")


@command("seed-documents", namespace="reef", timeout=60, description="Write the sample documents into file storage.")
async def seed_documents(args: SeedDocumentsArgs, ctx: Context) -> SeedDocumentsResult:
    """Write the sample onboarding documents under a folder prefix."""
    prefix = with_prefix(args.prefix)
    if (problem := prefix_problem(prefix)) is not None:
        return SeedDocumentsResult(prefix=prefix, paths=[], problems=[problem])
    paths: list[str] = []
    for name, document in SAMPLE_DOCUMENTS.items():
        path = f"{prefix}{name}"
        await ctx.files.write(path, json.dumps(document, ensure_ascii=False))
        paths.append(path)
    return SeedDocumentsResult(prefix=prefix, paths=paths)
