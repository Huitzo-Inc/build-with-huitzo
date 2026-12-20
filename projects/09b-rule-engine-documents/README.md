# Rule engine track, part 2: rule-engine-documents

> Read this in [Español](./README.es.md).

In [part 1 (09a)](../09a-rule-engine-basics) Nautilus Mutual could check a customer's documents with a rule, as long as someone handed the engine both the rule and the documents inline. Now the compliance team wants to use it. The documents sit in a folder in the tenant's file storage. The rules are theirs: they write them, save them, and expect them to be there tomorrow. And before they write a rule they want to see what the engine can do, without reading its source.

This pack closes those gaps without touching the engine's shape. The same processor model holds:

- **The instruction set** grows by one (`normalize-text`) and now publishes a **catalogue**, so anyone can see what a rule may use.
- **Rules** are saved per tenant, and refused at save time if they are invalid.
- **The control unit**, `run-ruleset`, reads the folder once, runs every saved rule over it, and answers with **evidence**: which file failed which rule, and why, in words.

**You will learn:** how to read documents with `ctx.files`, how to store records per tenant with a declared state collection, how to publish a JSON Schema catalogue from the commands themselves, and how to turn "document 2 failed" into "`utility-bill.json`: address: expected string, got number".

**Time:** about one hour.

## Prerequisites

- Python 3.11+
- You have done [part 1](../09a-rule-engine-basics). This pack carries its engine forward and does not repeat the explanation: instructions, rules as data, reference checks.
- The [Huitzo CLI](https://github.com/Huitzo-Inc/huitzo-launcher) (optional, only to run the pack against a real Hub)

## Run it

```bash
cd pack
pip install -e ".[dev]"
pytest                  # offline tests for this pack (what CI runs)
```

You should see one hundred and twenty-nine passing tests. They run with no network, no Hub and no model. Storage is the SDK's own in-memory storage (`huitzo_sdk.testing`), so saved rules behave exactly as they do on a Hub, including tenant scoping. The SDK has no mock for `ctx.files` or `ctx.commands`, so `tests/conftest.py` builds two small fakes.

## What is inside

```
pack/
  huitzo.yaml                          manifest: files permissions, the rules collection, 12 commands
  pyproject.toml                       dependencies and the command entry points
  rules/                               sample rules as JSON (name-match, shape-check, both-checks, either-check)
  samples/                             sample documents used by the tests
  src/rule_engine_documents/
    commands/get_field.py              instruction: read a dotted path from every document
    commands/texts_equal.py            instruction: compare text, name the outliers
    commands/validate_shape.py         instruction: required keys and types
    commands/normalize_text.py         instruction: strip accents, collapse spaces, lower-case
    commands/seed_documents.py         write the sample documents into file storage
    commands/load_documents.py         read a folder of JSON documents
    commands/rules.py                  save-rule, list-rules, get-rule, delete-rule
    commands/list_instructions.py      the catalogue
    commands/run_ruleset.py            control unit: saved rules over a folder, with evidence
    registry.py                        the allow-list of instructions
    engine.py, references.py           validate a rule, resolve references, run the steps
    evidence.py                        turn flagged indexes into files and reasons
    store.py                           the tenant's saved rules, as a declared collection
  tests/                               129 offline tests
```

Only one orchestrator style lives here, dispatching commands with `ctx.commands`. The pipeline-backed orchestrator is in [part 1](../09a-rule-engine-basics).

## Documents come from file storage

`seed-documents` writes three sample onboarding documents under a folder (default `rule-engine/onboarding/`), so the example runs on a fresh Hub. Two of them are wrong on purpose: the bank statement spells the holder's name differently, and the utility bill has a number where the address should be.

`load-documents` reads back everything under a prefix, subfolders included, with `ctx.files.list` and `ctx.files.read_json`. The prefix must be relative and must not contain `..` (the same rules as the file client); a bad one comes back as a readable problem, not an exception. A file that is not a JSON object is not a crash: it comes back in a `skipped` list with the reason, and the ruleset run reports it.

```json
{"records": [{...}, {...}], "paths": ["rule-engine/onboarding/bank-statement.json", "..."], "skipped": []}
```

`records[i]` always came from `paths[i]`. That alignment is what makes evidence possible later.

## Rules are saved per tenant, and checked first

`save-rule` runs the same static checks as part 1 (unknown instruction, bad reference, wrong type, non-boolean verdict, and so on) and **refuses to store an invalid rule**. You get `saved: false` and readable `problems`, and nothing is written. A valid rule is stored; saving the same id again replaces it and says so (`replaced: true`).

`list-rules`, `get-rule` and `delete-rule` do what they say. `get-rule` returns the rule as the JSON a person wrote.

Rules live in one declared state collection, `rules`, with `scope: tenant`:

```yaml
state:
  collections:
    - name: rules
      scope: tenant
      key_prefix: rules
      model: "rule_engine_documents.models:Rule"
```

Tenant scope means everyone in the tenant sees the same rules and no other tenant sees them. The code reads the collection through `ctx.storage.collection(...)`, which also hides the fully qualified keys the platform stores under, so `list-rules` returns plain ids. A test checks both: the Hub-style key is long, the id you get back is `name-match`.

## The catalogue: what can a rule use?

`list-instructions` returns, for every instruction in the registry, its name, description, and the contract as JSON Schema, taken straight from the command's own models:

```json
{
  "name": "get-field",
  "description": "Instruction: read one dotted-path field from every document in a batch.",
  "inputs": ["records"],
  "parameters": ["path"],
  "outputs": ["values", "missing"],
  "args_schema": {"properties": {"records": {...}, "path": {"minLength": 1, "type": "string", ...}}, "required": ["records", "path"]},
  "returns_schema": {"properties": {"values": {...}, "missing": {...}}}
}
```

`inputs` are the arguments a rule wires from `$documents` or an earlier step (`input`). `parameters` are the ones it sets to a fixed value (`with`). `outputs` are what a later step or the verdict can reference. A rule builder UI has everything it needs to offer the right fields, and a person writing JSON by hand can read the same answer. The catalogue lists exactly the registry: the orchestrator, `save-rule` and the rest are not instructions, so they are not listed and a rule cannot name them.

## Run a whole set of rules

```json
{"prefix": "rule-engine/onboarding/", "rule_ids": null}
```

`rule_ids: null` runs every saved rule. `run-ruleset` loads the documents **once**, then runs each rule over the same records. The cost is one dispatch to load plus one per step of every rule, so adding documents to the folder adds nothing. Over the seeded folder with `name-match` and `shape-check` saved:

```json
{
  "prefix": "rule-engine/onboarding/",
  "documents": ["rule-engine/onboarding/bank-statement.json",
                "rule-engine/onboarding/passport.json",
                "rule-engine/onboarding/utility-bill.json"],
  "passed": false,
  "evidence": [
    {"path": "rule-engine/onboarding/bank-statement.json", "rule_id": "name-match",
     "step_id": "same", "problem": "holder.name differs from the other documents"},
    {"path": "rule-engine/onboarding/utility-bill.json", "rule_id": "shape-check",
     "step_id": "shape", "problem": "address: expected string, got number"}
  ],
  "problems": []
}
```

Each rule's own report (steps, outputs, durations) is in `rules`. Evidence is the part a person reads: file, rule, step, reason. It appears only for rules that failed, and a file gets one line per rule, from the earliest step that flagged it (so a missing field reads "missing field holder.name" once, not again as "differs"). A document whose value is not text or a number reads "has no comparable value".

A folder with a single document can pass a sameness rule: with nothing to disagree with, it passes.

`passed` is true only when every rule passed and every file was readable. These cases do not crash the run; they are reported in `problems`:

- no saved rules, an unknown rule id, or an empty folder: the run is refused;
- a file in the folder that is not a JSON object: named in `problems`, and the run does not pass;
- a rule that was valid when saved but is not any more (say an instruction was removed): that rule gets a failed report with the reasons, and the other rules still run.

## One more instruction, and flat verdict logic

Two things the engine now refuses, because evidence would otherwise be wrong. A rule cannot set a batch input (`values`, `records`) through `with`: those come from `$documents` or an earlier step through `input`, so every value traces back to a document. And `texts-equal` blames every document when no value is shared by more than one of them (three different names) or when two groups tie, since nobody is the odd one out; with a clear majority it blames only the minority.

`normalize-text` cleans a batch of values so they can be compared fairly: it strips accents, collapses runs of spaces and lower-cases (each switchable). Anything that is not a string or a number comes out as null. The sample `name-match` uses it between `get-field` and `texts-equal`, so "José Ruiz" and "  jose  RUIZ " are the same person in the seeded folder, while "Jose Ruis" is not.

A verdict is either one reference or a flat combination of references:

```json
"verdict": {"all": ["$same-name.equal", "$same-id.equal"]}
"verdict": {"any": ["$same-name.equal", "$same-id.equal"]}
```

Every reference must be a boolean field, and all of them are checked before the rule is saved or run. Nesting and `not` are not here: they arrive in [09c](../09c-rule-engine-governed).

## What's next

**[09c](../09c-rule-engine-governed)** is next: nested logic (groups inside groups, and `not`), rules built from rules, and a governed AI instruction, so a model can be one step in a rule without owning the verdict.

## Run it for real

> Re-scope it first: the example uses the `@reef` org, which you do not own. Change `namespace:` in `huitzo.yaml` to an org you own and run `huitzo pack sync` before publishing. The pack needs file storage on your Hub. See [Run on your own Hub](../../README.md#run-on-your-own-hub).

```bash
huitzo login
huitzo run @your-org/rule-engine-documents/seed-documents --args '{}'
huitzo run @your-org/rule-engine-documents/list-instructions --args '{}'
huitzo run @your-org/rule-engine-documents/save-rule --args '{
  "rule": {"id": "shape-check", "steps": [
    {"id": "shape", "use": "validate-shape",
     "with": {"required": {"holder": "object", "address": "string", "amount": "number"}},
     "input": {"records": "$documents"}}],
   "verdict": "$shape.valid"}
}'
huitzo run @your-org/rule-engine-documents/run-ruleset --args '{"prefix": "rule-engine/onboarding/"}'
```
