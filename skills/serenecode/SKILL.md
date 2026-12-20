---
name: serenecode
description: Verify Python code against a structured spec (REQ/INT IDs), mypy types, and icontract contracts using SereneCode, then fix findings level by level. Use when the user asks to verify, contract-check, or trace Python code to requirements, mentions SereneCode, SERENECODE.md, or SPEC.md with REQ-xxx IDs, or wants AI-written Python checked before merging.
---

# SereneCode verification workflow

SereneCode is an open-source (MIT) Python verifier: https://github.com/helgster77/serenecode.
This skill only tells you how to drive it. The checks themselves come from the
`serenecode` package, which must be installed in the project's environment.
This copy accompanies SereneCode 0.8.0. Use the skill from the same release
tag as the installed package. For an unpublished checkout, use the local
installation and its matching skill.

## 1. Confirm the tool is available

Check the installed version with `python -m pip show serenecode`.
Run `serenecode doctor`. If the command is missing, **ask the user before installing
anything**. Then suggest installing it into the environment that holds the project's
dependencies:

```bash
# Published package
python -m pip install 'serenecode[mcp]'
# Alternatively, from a source checkout
python -m pip install -e '.[mcp]'
```

If the project has no `SERENECODE.md`, offer to run `serenecode init`. Don't run it
unprompted, because it writes `SERENECODE.md`, a section in `CLAUDE.md`, and
missing `SPEC.md` and `SPEC.source.md` placeholders. An existing SereneCode
section in `CLAUDE.md` stays in place.

Once `SERENECODE.md` exists, read it before you write or change code. It holds the
project's conventions (preset: minimal / default / strict) and they take precedence
over this skill.

## 2. Spec first

- Requirements live in a project-root `SPEC.md` as `REQ-xxx` entries, with optional
  `INT-xxx` integration points. Validate the spec with `serenecode spec SPEC.md`.
- Tag the implementing function or class with `Implements: REQ-001` and the test
  with `Verifies: REQ-001`. Put tags in **function or class docstrings only**. A tag
  in a module docstring is ignored and reported as misplaced.

## 3. Write enforceable contracts

- Public functions that take caller-supplied inputs need `@icontract.require`.
  Public functions need `@icontract.ensure`. Classes with state need
  `@icontract.invariant`.
- Write conditions that constrain behavior, for example
  `lambda items, result: min(items) <= result <= max(items)`. Never write
  tautologies such as `lambda result: True`, and never switch a contract off
  with `enabled=False`; Level 1 rejects both.
- A condition can only name parameters that the signature has. Don't write
  conditions over `*args`/`**kwargs`, and don't use `lambda result: ...` on a
  function annotated `-> None`.
- If a parameter's type already makes every value valid (a `bool`, a closed
  `Enum`), waive the precondition with `# no-precondition: <reason>` instead of
  writing a type-shaped tautology.
- Keep decorator stacks directly above their `def`.

## 4. Verify after every change

MCP checks default to Level 1. Set `level` explicitly for deeper checks.
Function requests check the file before filtering results. Level 3 can run
the entire test suite.

- `serenecode_check_function` / `serenecode_check_file`: scoped findings for the
  code you just changed.
- Give `serenecode_verify_fixed` the path, function, a nonempty
  `finding_substring`, the original `level`, `rule_id` and any
  `contract_fingerprint`. Only `fixed` confirms a repair. Review changes to
  the expectation if the status is `contract_changed`.
- `serenecode_orphans`, `serenecode_req_status`: traceability gaps.

To register the MCP server in Claude Code, use one of these. Choose the second only if
the user agrees to let L3–L6 run their tests and generated inputs:

```bash
claude mcp add serenecode -- serenecode mcp
claude mcp add serenecode -- serenecode mcp --allow-code-execution
```

The CLI equivalents, for batch or CI runs:

```bash
serenecode check src/ --structural                              # L1, seconds
serenecode check src/ --level 4 --allow-code-execution          # + coverage, Hypothesis
serenecode check src/ --level 6 --allow-code-execution          # + CrossHair, architecture
```

Use the depth that the project's preset specifies (minimal L2, default L4, strict L6).

For a selected check, repeat `--changed FILE` with every edited project-relative
path. Inspect `scope` before reporting results. Run a full check before merging.
For a misplaced module index, preview `serenecode tidy-tags .` and review the diff
before applying changes.

## 5. Fix findings by level

| Level | What failed | Fix |
|---|---|---|
| L1 structural | Missing or unenforceable contracts, annotations, misplaced tags | Add or correct the decorator, annotation, or tag. Never delete a contract to pass. |
| L2 types | mypy `--strict` error | Fix the annotation or expression, using the reported error code. |
| L3 coverage | Failing tests or per-function coverage below threshold | Fix the failing tests first, then add tests for the reported uncovered lines. |
| L4 properties | Hypothesis counterexample | Fix the implementation, or add a precondition if those inputs are genuinely invalid. |
| L5 symbolic | CrossHair counterexample | Same as L4. |
| L6 compositional | Dependency direction, cycles, interface mismatch | Fix the architecture or the module-boundary contracts. |

At Level 4, inspect `examples_completed` and exclusion reasons in `evidence`.
When automatic generation cannot satisfy the inputs, register a Hypothesis
strategy in `__serenecode_strategies__`. For `weak_postcondition`, relate the
result to its inputs or provide a separate reference in `__serenecode_oracles__`.
Review both calculations when `reference_mismatch` appears.

For a trusted project, save supported counterexamples and run the saved tests
before and after the repair.

```bash
serenecode check src/ --level 4 --allow-code-execution --write-regressions tests/regressions
python -m pytest -q tests/regressions
```

Review generated values before sharing. Report any remaining failures or
incomplete checks.

## 6. Report honestly

- Report the aggregate verdict (`complete` / `failed` / `incomplete`) and the level
  achieved. Don't report only the passing records.
- Investigate `skipped` checks. They may have started without enough evidence
  to finish. Review exclusions and advisories, both counted under `exempt`.
  With `--fail-on-advisory`, a passing check with advisories exits with 11.
- Passing L4 or L5 means no counterexample was found within the bounds. It does not
  prove correctness. Don't claim more than that.
