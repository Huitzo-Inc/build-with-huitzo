# Rule engine track, part 3: rule-engine-governed

> Read this in [Español](./README.es.md).

In [part 2 (09b)](../09b-rule-engine-documents) the compliance team at Nautilus Mutual got a rule engine they could live with: documents in a folder, saved rules, a catalogue, evidence per file. Then the regulator's questions start. Can a rule say "the names match, and either the address or the id agrees, and it is *not* the case that we flagged this customer"? Can the identity check be one rule that reuses the name check somebody already wrote? The names in the welcome letters are free text: can the engine read them without anyone trusting a model? And six months from now, when an auditor asks "why did customer 4412 pass in March?", what do we show?

This pack answers all four, and the lesson is one sentence: **an AI step is just another instruction in the set, and deterministic code still owns the verdict.**

- **Nested logic.** A verdict is an expression: a reference, or `all`, `any` and `not` over other expressions.
- **Rules built from rules.** A step can run another saved rule over the same documents.
- **One governed AI instruction**, `extract-entity`. The model proposes a value; deterministic code keeps it only if the document actually contains it.
- **Three outcomes**: `pass`, `fail` and `needs_review`. The model can never produce a `pass` on its own.
- **Versions and an audit record.** Every saved rule has a version and a content hash. Every run writes one record: which documents (by digest), which rule versions, every step, whether the model was called.

**You will learn:** how to put a model inside a governed system without letting it decide, how to verify model output with plain code, how a three-state result differs from a boolean, and how to make every run reproducible from a stored record.

**Time:** about ninety minutes.

## Prerequisites

- Python 3.11+
- You have done [part 1](../09a-rule-engine-basics) and [part 2](../09b-rule-engine-documents). This pack carries their engine forward and does not repeat the explanation: instructions, rules as data, saved rules, evidence.
- The [Huitzo CLI](https://github.com/Huitzo-Inc/huitzo-launcher) (optional, only to run the pack against a real Hub)

## Run it

```bash
cd pack
pip install -e ".[dev]"
pytest                  # offline tests for this pack (what CI runs)
```

You should see two hundred and twenty-two passing tests. They run with no network, no Hub and no model: `ctx.llm` is a mock, so every test controls exactly what the "model" answers, including answers that lie. Storage is the SDK's own in-memory storage (`huitzo_sdk.testing`), so saved rules and run records behave as they do on a Hub, including tenant scoping.

## What is inside

```
pack/
  huitzo.yaml                          manifest: llm + files permissions, two collections, 15 commands, Policy Card
  pyproject.toml                       dependencies and the command entry points
  rules/                               sample rules as JSON (name-match, letter-name-match, identity-check, ...)
  samples/                             sample documents used by the tests
  src/rule_engine_governed/
    commands/extract_entity.py         instruction: the AI step (one call per batch)
    commands/get_field.py, texts_equal.py, validate_shape.py, normalize_text.py   the other instructions
    commands/seed_documents.py, load_documents.py     documents in file storage (load adds a digest per file)
    commands/rules.py                  save-rule (versions), list-rules, get-rule, delete-rule (dependants)
    commands/run_ruleset.py            control unit: saved rules over a folder, evidence, audit record
    commands/runs.py                   get-run, list-runs
    commands/list_instructions.py      the catalogue
    verify.py                          the deterministic eval for model output
    outcome.py                         the three-state decision, in one place
    verdict.py, composition.py         nested verdict trees; rules built from rules (loops, depth)
    audit.py, runtime.py               build the run record; the clock and id source (replaceable in tests)
    registry.py, engine.py, references.py, evidence.py, store.py
  tests/                               222 offline tests
```

## What changed from part 2

Everything that worked in 09b still works. These behaviours changed, on purpose:

- Reports carry `outcome` (`pass`, `fail` or `needs_review`). `passed` is still there and is true only when the outcome is `pass`.
- A verdict can be nested. The flat `{"all": [...]}` form is still valid.
- Saved rules are stored with a version and a hash, so rules saved by 09b are not readable here: save them again.
- `save-rule` returns `version` and `hash`. `delete-rule` is refused while another saved rule runs the one you are deleting.
- `load-documents` also returns a `digests` list (one sha256 per file).
- `run-ruleset` writes an audit record and returns its `run_id`. It now needs the `llm:complete` permission and logs at the `detailed` audit level.
- Evidence now also appears for rules that need a person, not only for rules that failed.

## Nested verdicts

A verdict was a reference or a flat `all`/`any` list. Now it is an expression tree:

```json
"verdict": {"all": ["$structured.passed",
                    {"any": ["$letter.passed", "$same-id.equal"]},
                    {"not": "$letter.needs_review"}]}
```

`all` is true when every operand is, `any` when at least one is, `not` flips one operand. Operands are references or more expressions. All of it is checked before the rule is saved or run: every leaf must be a boolean reference to a real step output, no `all` or `any` may be empty (an empty `all` would be vacuously true, and a vacuous pass is exactly what a governed engine must not produce), and the tree may be at most five levels deep. A malformed node (two operators at once, `not` with a list) is refused when the rule is read.

## Rules built from rules

```json
{"id": "identity", "use": "rule", "rule": "name-match"}
```

A step with `use: "rule"` runs another **saved** rule over the same documents and exposes two booleans to references: `passed` and `needs_review`. This is not a dispatch of an orchestrator: the engine runs the sub-rule's own steps, and those dispatch as usual. A rule still cannot name `run-ruleset` or any other command that is not in the instruction set.

Rules that use rules need guard rails, and they are checked at **save time**:

- the referenced rule must exist;
- no loops: `a -> a`, `a -> b -> a`, `a -> b -> c -> a` are all refused, with the loop spelled out;
- nesting is at most three levels deep.

And they are checked again at **run time**, because a saved sub-rule can change or disappear after the parent was saved. A rule that cannot run reports why, and never crashes the run. `delete-rule` refuses to delete a rule other saved rules run, and lists them.

## An AI step is just another instruction

`extract-entity` takes a batch of free text (one per document) and the name of the thing to find, for example `"the full name of the account holder"`. It sits in the registry next to `get-field` and `texts-equal`, appears in the catalogue like they do, and is wired with the same `input` and `with`:

```json
{"id": "found", "use": "extract-entity",
 "with": {"entity": "the full name of the account holder"},
 "input": {"values": "$letters.values"}}
```

What makes it governed:

1. **One model call for the whole batch**, never one per document. `ctx.llm.complete(prompt=..., profile="default", schema=...)`: a profile (the Hub decides the model), and a Pydantic schema so the answer is a validated object. Text that is not a non-empty string is never sent to the model.
2. **The model only proposes.** Its answers go through a deterministic eval (`verify.py`) before anything else sees them. A value is kept only if it appears in **that document's own text**. The comparison trims the ends, collapses runs of whitespace, case-folds, and Unicode-normalises. **Accents stay significant**: "Jose" is not found in a text that says "José". Stripping them here would let the model quietly rewrite a name and still be "verified". Compare names fairly later, with `normalize-text`, where the rule shows it.
3. Anything else becomes `null`, and its index goes in `unverified`.
4. **It never raises.** A model error, the wrong number of answers, or an input that is not text: every affected index is `unverified`, and the rule keeps going.

The result is `{values, unverified, model_calls}`. `model_calls` is 0 or 1; it exists so the audit record can say whether the model was involved.

## Three outcomes

Every rule report has `outcome`: `pass`, `fail` or `needs_review`. The decision lives in one place (`outcome.py`) and is this:

1. If the run could not complete (a step failed, a sub-rule could not run): `fail`.
2. If any step **the verdict depends on** (directly, through other steps, or through sub-rules) has unverified values: `needs_review`. Whatever the boolean says. A false verdict caused only by a value nobody could verify is not a `fail`: we do not know.
3. Otherwise the deterministic boolean verdict decides: true is `pass`, false is `fail`.

Two consequences worth testing, and the tests do:

- A rule with no AI step can never be `needs_review`.
- An unverified value on a step the verdict does **not** read changes nothing.

The model can never produce a `pass` by itself. To pass, every value that matters must have been found in its own document and then compared by plain code. If the model invents a name, copies one name onto every document, or returns an instruction instead of a value, the worst it can do is send the rule to a person. `not` cannot launder this either: `{"not": "$letter.passed"}` over a sub-rule that needs review is still `needs_review`.

For a run, the overall outcome is the worst of its rules: any `fail` wins, then any `needs_review`, otherwise `pass`. A skipped file or an audit failure is never a pass. Evidence for an unverified document reads: `letter: could not verify the extracted value against the document: needs a person.`

## Versions and the audit record

`save-rule` stores the rule with a **version** and a **hash** (sha256 of its canonical JSON, so key order and formatting do not matter). Saving identical content keeps the version; any change bumps it. `get-rule` and `list-rules` show both.

`run-ruleset` writes **one record per run** into a second tenant collection, `runs`, and returns its `run_id`. `get-run` reads one back; `list-runs` summarises them, newest first. A record holds:

- the run id, the UTC time, and the folder prefix;
- every document: path and a sha256 digest of its content (canonical JSON, so reformatting a file does not change it, and editing it does);
- every rule used, including sub-rules, with its version and hash;
- every step: the instruction, its fixed parameters, its output, and how many model calls it made;
- whether the model was called at all, each rule's outcome, and the overall outcome.

That is enough to answer the auditor: this document content, under these exact rule versions, produced this answer, and the model was or was not involved.

The run id and the clock are replaceable (`runtime.py`), which is how the tests get deterministic records. If the record **cannot be written**, the run does not pass: you get `outcome: fail`, no `run_id`, and a problem that says so. An unaudited pass is the one thing this pack refuses to produce. A run that is refused before any rule executes (a bad prefix, an unknown rule id, an empty folder) writes no record.

## The manifest and the Policy Card

```yaml
permissions: [llm:complete, files:read, files:write]
services:
  llm:
    required: true
    requirements: {min_context: 8000, capabilities: [structured_output]}
policy:
  autonomy: suggest
  allowed_actions: [llm:complete, files:read, files:write]
  audit: {level: detailed}
```

The pack asks for a **capability** (`structured_output`), never a model name, and always uses `profile="default"`. `autonomy: suggest` means it reports and never changes a document. Both collections, `rules` and `runs`, are declared with `scope: tenant`, and each command lists what it reads and writes.

## What needs a Hub with a model

Honest limits:

- Everything except the real model call is tested offline. The model is a mock, which is the point: the eval and the outcome logic are written to hold for any answer a model could give. The tests cover answers that are wrong, made up, copied, missing and hostile.
- To run `extract-entity` for real you need a Hub whose `default` profile resolves to a model that supports structured output. Without one, a rule that uses it comes back `needs_review` (every index unverified), which is the safe answer, not a crash.
- The tests do not measure how often a real model extracts correctly. That is an accuracy question for your documents, and the answer only changes how often a person is asked, never what a pass means.
- The `unverified` check is exact text matching. A value the model reworded or translated is sent to a person, even if it was right. That is deliberate.

## What's next

This is the end of the track. The same engine now has nested logic, composition, a governed AI step, three outcomes and an audit trail. To go further, add instructions (each is one command file and one registry entry) and keep the rule that made this work: the model proposes, plain code verifies, and the verdict stays deterministic.

## Run it for real

> Re-scope it first: the example uses the `@reef` org, which you do not own. Change `namespace:` in `huitzo.yaml` to an org you own and run `huitzo pack sync` before publishing. The pack needs file storage and a model with structured output on your Hub. See [Run on your own Hub](../../README.md#run-on-your-own-hub).

```bash
huitzo login
huitzo run @your-org/rule-engine-governed/seed-documents --args '{}'
huitzo run @your-org/rule-engine-governed/save-rule --args '{
  "rule": {"id": "letter-name-match",
   "steps": [
    {"id": "letters", "use": "get-field", "with": {"path": "letter"}, "input": {"records": "$documents"}},
    {"id": "found", "use": "extract-entity", "with": {"entity": "the full name of the account holder"},
     "input": {"values": "$letters.values"}},
    {"id": "clean", "use": "normalize-text", "input": {"values": "$found.values"}},
    {"id": "same", "use": "texts-equal", "input": {"values": "$clean.values"}}],
   "verdict": "$same.equal"}
}'
huitzo run @your-org/rule-engine-governed/run-ruleset --args '{"rule_ids": ["letter-name-match"]}'
huitzo run @your-org/rule-engine-governed/list-runs --args '{}'
```
