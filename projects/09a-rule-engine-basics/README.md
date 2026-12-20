# Rule engine track, part 1: rule-engine-basics

> Read this in [Español](./README.es.md).

Nautilus Mutual onboards a customer with three or four documents: a passport, a utility bill, a bank statement. Before a person looks at the file, a handful of checks run. Is the holder name the same on every document? Does every document carry the fields we need? Next quarter compliance will want ten more checks, and the quarter after that, twenty.

You could write each check as a command. You would also be writing the twenty-first command forever. This pack builds the other thing: a small **rule engine** where a new check is a new piece of data, not new code.

The model that makes it click is a processor:

- **The instruction set** is a few small, parametrized commands: `get-field`, `texts-equal`, `validate-shape`. Each does one thing and knows nothing about any rule.
- **A rule is a program**, written as data: which instructions to run, in what order, wired to what, and which boolean field is the answer.
- **The control unit** is one orchestrator command, `run-rule` (with a pipeline-backed twin, `run-rule-pipeline`). It reads a rule, runs its steps, and reports. It never changes.

Adding a check means writing a rule. Adding a capability means writing one new instruction. The orchestrator stays exactly as it is.

**You will learn:** how to dispatch sibling commands by name with `ctx.commands.execute`, how to compile the same program onto a runtime `ctx.pipeline`, how to validate a program before running any of it, and why every instruction takes a batch.

**Time:** about forty-five minutes.

## Prerequisites

- Python 3.11+
- You have done [Tier 3](../03-claims-pipeline). There the pipeline was declared in `huitzo.yaml`; here it is built at runtime from data.
- The [Huitzo CLI](https://github.com/Huitzo-Inc/huitzo-launcher) (optional, only to run the pack against a real Hub)

## Run it

```bash
cd pack
pip install -e ".[dev]"
pytest                  # offline tests for this pack (what CI runs)
```

You should see eighty-one passing tests. They run with no network, no Hub and no model: this pack calls no model at all, so every answer is reproducible. The SDK has no mock for `ctx.commands` or `ctx.pipeline`, so `tests/conftest.py` builds two small fakes that route to this pack's real commands.

## What is inside

```
pack/
  huitzo.yaml                          the manifest: three instructions, two orchestrators
  pyproject.toml                       dependencies and the five command entry points
  rules/
    name-match.json                    linear: runs on both orchestrators
    shape-check.json                   linear: runs on both orchestrators
    name-match-with-ids.json           valid, but not linear: runs on run-rule only
  samples/
    documents-match.json               three documents that agree
    documents-mismatch.json            one wrong name, one missing id, one wrong type
  src/rule_engine_basics/
    commands/get_field.py              instruction: read a dotted path from every document
    commands/texts_equal.py            instruction: compare text, name the outliers
    commands/validate_shape.py         instruction: required keys and types
    commands/run_rule.py               control unit: dispatch each step by name
    commands/run_rule_pipeline.py      control unit: compile onto a runtime pipeline
    registry.py                        the allow-list of instructions
    models.py                          Rule, Step and the report both orchestrators return
    references.py                      the '$step.field' grammar and a small type check
    engine.py                          validate a rule, resolve references, run the steps
    pipeline_compile.py                the linearity check and the stage compiler
  tests/                               81 offline tests
```

The commands are thin. Everything that decides something (validation, reference resolution, compilation) is plain Python with no `ctx`, so it is tested directly.

## A rule is a program written as data

```json
{
  "id": "name-match",
  "description": "The holder name is the same on every document",
  "steps": [
    {"id": "names", "use": "get-field", "with": {"path": "holder.name"}, "input": {"records": "$documents"}},
    {"id": "same", "use": "texts-equal", "input": {"values": "$names.values"}}
  ],
  "verdict": "$same.equal"
}
```

| Key | Meaning |
|-----|---------|
| `id` | A name for the rule (lower-case letters, digits, `-`, `_`). |
| `steps[].id` | A name for the step. Later steps and the verdict refer to it. |
| `steps[].use` | The instruction to run. Must be in the registry. |
| `steps[].with` | Fixed parameters, the same on every run. |
| `steps[].input` | Parameters that come from somewhere: argument name to reference. |
| `verdict` | A reference to one boolean field. That is the rule's answer. |

A **reference** is either `$documents` (the documents the run was given) or `$<step-id>.<field>` (a field of an earlier step's output). Every instruction returns a small typed result, so `$names.values` is checked against what `get-field` really returns.

## The engine checks the program before it runs a line

`run-rule` validates the whole rule first. If anything is wrong it runs nothing and says why:

- an unknown instruction (a rule can only name what is in `registry.py`, so it can never dispatch the orchestrators or an arbitrary command);
- a duplicate step id;
- a reference to a step that does not exist, or one that comes later;
- a reference to a field the instruction does not return, with the list of fields it does;
- `with` or `input` that name a parameter the instruction does not have, miss a required one, or set the same key in both;
- a batch input (`records`, `values`) set through `with`: those must come from `$documents` or an earlier step through `input`, so every value, and every index in `failing_documents`, traces back to a document;
- a fixed `with` value that breaks the instruction's argument model, constraints included (an empty `path` for `get-field` is refused before anything runs);
- an `input` wired to a value of the wrong type, element types included (a list of strings cannot feed a parameter that wants a list of objects);
- a verdict that is not a boolean field;
- an empty `documents` list: a rule over nothing proves nothing, so nothing runs.

What cannot be checked up front is the content of the documents and the values a step produces at run time. Those are validated by the instruction's own argument model when it runs, and a failure shows up as a failed step in the report, not as an exception.

A mistake in a rule is not an exception. You get a normal report with `passed: false`, no steps and readable `problems`:

```json
{"rule_id": "name-match", "passed": false, "engine": "commands", "steps": [],
 "failing_documents": [],
 "problems": ["Step 'same': input 'values': '$nobody' is not a step in this rule."]}
```

(A rule that is not even the right shape, a missing `steps` key for example, is rejected by the platform before the command starts, like any bad argument.)

## Run a rule

Pass a rule and some documents to `run-rule`. In a test it looks like this:

```python
report = await run_rule(RunRuleArgs.model_validate({"rule": rule, "documents": documents}), ctx)
report.passed             # False
report.failing_documents  # [2]  <- the third document spells the name differently
report.steps[1].output    # {"equal": False, "values": [...], "outliers": [2]}
```

The report is the same shape from both orchestrators:

| Field | Meaning |
|-------|---------|
| `passed` | The verdict was `true` and nothing went wrong. |
| `engine` | `commands` or `pipeline`. |
| `steps` | One record per step: `id`, `use`, `ok`, `output`, `duration_ms`. |
| `failing_documents` | Indexes any step flagged: a missing field, an outlier, a shape failure. `run-rule-pipeline` reports only the last stage's flags, because a pipeline returns only its last output. |
| `problems` | Why a rule was refused or a step failed. Empty on a clean run. |

Nested calls do not show up as steps on the Hub run page, so the orchestrator returns the full per-step trace itself. That trace is the audit record.

## Add a rule without touching code

Say compliance wants "every document carries the same holder id". That is a file:

```json
{
  "id": "id-match",
  "steps": [
    {"id": "ids", "use": "get-field", "with": {"path": "holder.id"}, "input": {"records": "$documents"}},
    {"id": "same", "use": "texts-equal", "with": {"case_sensitive": true}, "input": {"values": "$ids.values"}}
  ],
  "verdict": "$same.equal"
}
```

Hand it to `run-rule`. No new command, no deploy, no change to the orchestrator. `test_a_brand_new_rule_given_only_as_data_runs_with_no_code_change` does exactly this.

## Add an instruction in one file

A new capability is one new command. Write it as a batch in, batch out command, for example `commands/amounts_below.py` with `AmountsBelowArgs`, `AmountsBelowResult` and a `failing_indexes` helper, then:

1. Add one line to `INSTRUCTIONS` in `registry.py`.
2. Declare the command in `huitzo.yaml` and the entry point in `pyproject.toml` (the same declarations every command in a pack needs).

Every rule can use it from that moment. `test_manifest.py` fails if an instruction is registered but not declared in `huitzo.yaml`, if a declared command has no matching entry point in `pyproject.toml`, or the other way round.

## Two orchestrators, one rule format

| | `run-rule` | `run-rule-pipeline` |
|---|---|---|
| How it runs | Calls `ctx.commands.execute(step.use, args)` for each step, in order. | Compiles the rule into a `ctx.pipeline` and runs it. |
| Which rules | Any wiring: a step may read `$documents` or any earlier step. | Linear rules only. |
| What you get back | Every step's full output and flags. | A recorded stage per step, but only the last stage's output and flags. |
| Use it when | You want the flexible default. | Your rule is a straight line and you want the platform to record each stage. |

A pipeline is strictly linear and wires stages by key name: a stage receives `{**config, **previous_output}`. So a rule compiles only when step one reads `$documents`, every later step reads only the step directly before it through a field with the same name as the argument, and the verdict reads the last step. `name-match` does, and compiles to exactly this:

```
stage "names"  rule-engine-basics:get-field    config {"path": "holder.name"}
stage "same"   rule-engine-basics:texts-equal  config {}
```

`name-match-with-ids` is valid but reads `$documents` twice, so the pipeline orchestrator refuses it with a clear problem and tells you to use `run-rule`. Both orchestrators give the same verdict on the linear rules; a test proves it.

## Why every instruction takes a batch

A dispatch through `ctx.commands.execute` is not free: on a hosted Hub each one costs about a second (measured, not an exact figure). An instruction that checked one document at a time would turn a rule over fifty documents into hundreds of dispatches. So every instruction takes a list and returns a list (`get-field` reads a field from all the documents at once; `texts-equal` compares the whole batch and names the outliers; `texts-equal` compares strings and numbers as trimmed, case-insensitive text by default; a missing value, or any boolean, object or array, is never equal to anything, so a document without the field cannot pass by omission; when no value is shared by more than one document, or two groups tie, every document is flagged, and with a clear majority only the minority is). The cost of a rule grows with the number of steps in it, never with the number of documents. `test_dispatches_equal_steps_whatever_the_number_of_documents` checks it with 1, 3 and 300 documents.

## What's next

This rung runs a rule you hand it. Two follow-ups:

- **[09b](../09b-rule-engine-documents):** documents and saved rules, so rules live on the platform and you run them by name.
- **[09c](../09c-rule-engine-governed):** nested logic (groups inside groups, and `not`), rules built from rules, and a governed AI instruction, so a model can be one step in a rule without owning the verdict.

## Run it for real

> Re-scope it first: the example uses the `@reef` org, which you do not own. Change `namespace:` in `huitzo.yaml` to an org you own and run `huitzo pack sync` before publishing. See [Run on your own Hub](../../README.md#run-on-your-own-hub).

```bash
huitzo login
huitzo run @your-org/rule-engine-basics/run-rule --args '{
  "rule": {"id": "name-match", "steps": [
    {"id": "names", "use": "get-field", "with": {"path": "holder.name"}, "input": {"records": "$documents"}},
    {"id": "same", "use": "texts-equal", "input": {"values": "$names.values"}}],
   "verdict": "$same.equal"},
  "documents": [{"holder": {"name": "Ana Ruiz"}}, {"holder": {"name": "Ana Ruis"}}]
}'
```
