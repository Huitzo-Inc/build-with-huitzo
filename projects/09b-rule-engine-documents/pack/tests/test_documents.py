"""seed-documents and load-documents over the fake file storage."""

from __future__ import annotations

import json

from rule_engine_documents.commands.load_documents import LoadDocumentsArgs, load_documents
from rule_engine_documents.commands.seed_documents import SeedDocumentsArgs, seed_documents
from rule_engine_documents.samples import DEFAULT_PREFIX, SAMPLE_DOCUMENTS


async def test_seed_writes_the_sample_documents_under_the_default_prefix(ctx, world):
    result = await seed_documents(SeedDocumentsArgs(), ctx)
    assert result.paths == [f"{DEFAULT_PREFIX}{name}" for name in SAMPLE_DOCUMENTS]
    assert sorted(world.files.store) == sorted(result.paths)
    assert json.loads(world.files.store[result.paths[0]])["holder"]["name"] == "José Ruiz"


async def test_seed_adds_the_trailing_slash_and_can_run_twice(ctx, world):
    first = await seed_documents(SeedDocumentsArgs(prefix="demo/inbox"), ctx)
    second = await seed_documents(SeedDocumentsArgs(prefix="demo/inbox"), ctx)
    assert first.paths == second.paths
    assert all(p.startswith("demo/inbox/") for p in first.paths)
    assert len(world.files.store) == len(SAMPLE_DOCUMENTS)


async def test_load_reads_every_object_under_the_prefix_in_path_order(ctx, world):
    await seed_documents(SeedDocumentsArgs(), ctx)
    world.files.store["elsewhere/other.json"] = json.dumps({"x": 1})
    result = await load_documents(LoadDocumentsArgs(prefix=DEFAULT_PREFIX), ctx)
    assert result.paths == sorted(result.paths)
    assert len(result.records) == len(result.paths) == len(SAMPLE_DOCUMENTS)
    assert not any(p.startswith("elsewhere") for p in result.paths)
    assert result.skipped == []
    assert result.records[result.paths.index(f"{DEFAULT_PREFIX}passport.json")]["type"] == "passport"


async def test_load_reports_a_file_that_is_not_a_json_object(ctx, world):
    await seed_documents(SeedDocumentsArgs(), ctx)
    world.files.store[f"{DEFAULT_PREFIX}notes.json"] = json.dumps([1, 2, 3])
    world.files.store[f"{DEFAULT_PREFIX}broken.json"] = "{not json"
    result = await load_documents(LoadDocumentsArgs(prefix=DEFAULT_PREFIX), ctx)
    assert len(result.records) == len(SAMPLE_DOCUMENTS)
    problems = {s.path: s.problem for s in result.skipped}
    assert problems[f"{DEFAULT_PREFIX}notes.json"] == "not a JSON object"
    assert "not readable as JSON" in problems[f"{DEFAULT_PREFIX}broken.json"]


async def test_load_on_an_empty_prefix_returns_nothing(ctx):
    result = await load_documents(LoadDocumentsArgs(prefix="nothing/here/"), ctx)
    assert result.records == [] and result.paths == [] and result.skipped == []


async def test_load_keeps_records_and_paths_aligned_when_a_file_is_skipped(ctx, world):
    world.files.store["d/a.json"] = json.dumps({"n": "a"})
    world.files.store["d/b.json"] = "[]"
    world.files.store["d/c.json"] = json.dumps({"n": "c"})
    result = await load_documents(LoadDocumentsArgs(prefix="d/"), ctx)
    assert result.paths == ["d/a.json", "d/c.json"]
    assert [r["n"] for r in result.records] == ["a", "c"]


async def test_an_empty_prefix_means_the_default_folder(ctx, world):
    from rule_engine_documents.samples import with_prefix

    assert with_prefix("") == with_prefix("   ") == DEFAULT_PREFIX
    result = await seed_documents(SeedDocumentsArgs(prefix=""), ctx)
    assert result.prefix == DEFAULT_PREFIX and all(p.startswith(DEFAULT_PREFIX) for p in world.files.store)


async def test_a_bad_prefix_is_a_problem_in_seed_and_load_not_an_exception(ctx, world):
    for bad in ("/abs", "../up", "a/../b", "x\x00y"):
        seeded = await seed_documents(SeedDocumentsArgs(prefix=bad), ctx)
        assert seeded.paths == [] and len(seeded.problems) == 1
        loaded = await load_documents(LoadDocumentsArgs(prefix=bad), ctx)
        assert loaded.records == [] and len(loaded.problems) == 1
    assert world.files.store == {}


async def test_load_reads_subfolders_under_the_prefix(ctx, world):
    world.files.store["top/a.json"] = json.dumps({"n": 1})
    world.files.store["top/deeper/b.json"] = json.dumps({"n": 2})
    result = await load_documents(LoadDocumentsArgs(prefix="top"), ctx)
    assert result.paths == ["top/a.json", "top/deeper/b.json"]
