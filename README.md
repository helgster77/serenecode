<p align="center">
  <img src="https://raw.githubusercontent.com/helgster77/serenecode/main/serenecode.jpg" alt="SereneCode" width="320">
</p>

# SereneCode

**Use SereneCode when getting the code right matters.**

A coding agent can misunderstand a requirement and write both the code
and the tests around the same mistake. Every test can pass while the
software gives the wrong answer.

SereneCode is a verification framework for Python. You define the expected
behavior in an executable contract or a separate reference calculation.
SereneCode runs your tests, generates new inputs and looks for a case
where the code breaks your rule. You can run the same checks in your
editor and in CI.

## What 100% line coverage can miss

In the [parcel pricing example](#try-a-failing-example), the rule is
*charge one unit for each kilogram or part of one*. The test checks a
1,000-gram parcel. It passes with **100% line coverage**.

SereneCode tries **one gram**. The code calculates **zero units**.
The contract catches the rounding error.

- **Give your agent a reproducible bug.** [Connect your editor](#connect-an-editor)
  to send the agent the failing input and the rule it broke. You can
  [save this case as a pytest test](#check-an-edit-and-replay-a-failure).
- **Catch changes to the rule during a fix.** When the agent rechecks
  a failure, SereneCode can flag edits to the contract or reference
  calculation for your review.
- **See where you still need tests.** Before you merge, check which
  requirements lack test references, which functions ran on generated
  inputs and which checks were skipped or excluded.

In [35 local trials on seven example projects](https://github.com/helgster77/serenecode/blob/main/docs/VERIFICATION_STATUS.md#first-run-checks-and-automatic-inputs),
SereneCode caught six deliberately planted bugs that passed the regular
tests, including a dropped ticket digit and a missing carton in a print
order. In the same trials, a rule that merely required a nonnegative
charge let the parcel bug through. [See how to check the actual answer](#catching-a-wrong-answer-on-the-first-run).

**Python 3.10 or newer** · [Quick start](#quick-start) · [Existing projects](#start-with-an-existing-project) · [Verification levels](#what-the-checks-establish) · [CLI reference](#cli-reference) · [Upgrading](https://github.com/helgster77/serenecode/blob/main/CHANGELOG.md)

## Quick start

The examples use **SereneCode 0.8.0**, including `--write-regressions`.
To follow along from this checkout, run these commands from the repository
root in an active virtual environment.

```bash
python -m pip install -e '.[mcp]'
serenecode doctor
```

For the published package, use `python -m pip install 'serenecode[mcp]'`
in your project's environment. Check `python -m pip show serenecode` and
use the README from the matching Git tag if your version differs. Omit
`[mcp]` for CLI use alone.

With uv, run `uv sync --locked --extra mcp` in the checkout and activate
its virtual environment before switching directories. The interpreter
printed by `serenecode doctor` must be able to import the project and its
test dependencies. Doctor checks package availability.

### Try a failing example

Switch to a new, empty directory outside the checkout. Keep the same
virtual environment active.

```bash
serenecode init --level default --spec generate --no-mcp
mkdir src tests
```

Replace the generated `SPEC.md` with the following requirement.

```markdown
# Parcel pricing

**Source:** none — this SPEC.md is authoritative

### REQ-001: Charge per started kilogram
A parcel weighing 1 to 30,000 grams costs one unit per started kilogram.
```

Create `src/rates.py` with a deliberate rounding error. `Implements:`
links the function to the written requirement. The `@icontract.ensure`
condition makes the rule executable. The billed weight must cover the
parcel, and one fewer unit would fall short.

```python
"""Parcel pricing."""

import icontract


@icontract.require(lambda grams: 1 <= grams <= 30000, "Accept parcels up to 30 kg")
@icontract.ensure(lambda grams, result: (result - 1) * 1000 < grams <= result * 1000,
                  "Charge for each started kilogram")
def billable_units(grams: int) -> int:
    """Implements: REQ-001"""
    return (grams + 998) // 1000
```

Create `tests/test_rates.py`.

```python
from rates import billable_units


def test_one_kilogram() -> None:
    """Verifies: REQ-001"""
    assert billable_units(1000) == 1
```

Run the following commands in this trusted example. Levels 3 through 6
execute project code with your user permissions. Read the [trust model](https://github.com/helgster77/serenecode/blob/main/docs/SECURITY.md)
before enabling them on another project.

```bash
serenecode spec SPEC.md
serenecode check src --structural
serenecode check src --level 4 --allow-code-execution --write-regressions tests/regressions
```

The first two checks pass. The last command runs the original test at
Level 3, then finds a counterexample at Level 4. Expect exit code 4 and a
new pytest file in `tests/regressions/`. Here is the failing input from
the example run.

```text
counterexample: {'grams': '1', 'result': '0'}
```

If you rerun the check now, the new test catches the bug at Level 3
(exit code 3), before SereneCode generates any more inputs.

Change `998` to `999` in `billable_units`. Keep the contract and the
generated test, then run the check again.

```bash
serenecode check src --level 4 --allow-code-execution
```

Both tests should pass and Level 4 should find no violation. An
unused-function advisory can remain because this example has no
production callers.

### Start with an existing project

For a first look, run `serenecode check src --structural` from your
project root, replacing `src` with your source directory. This checks
conventions and contract definitions without running your test suite.

To adopt the workflow, run `serenecode init` interactively from the same directory.
It creates `SERENECODE.md`, adds a missing SereneCode section to `CLAUDE.md`
and creates missing `SPEC.md` and `SPEC.source.md` placeholders. Review
existing files before using `--yes`. That option accepts replacement of
`SERENECODE.md`. It preserves existing specs and an existing SereneCode
section in `CLAUDE.md`. Compare generated guidance before updating customized
projects.

## Recommended workflow

1. Initialize the project once. Choose a [preset](#choosing-a-preset) and review the generated conventions.
2. Write a structured `SPEC.md`, with requirements (`REQ-xxx`) and optional integration points (`INT-xxx`). Validate it with `serenecode spec SPEC.md`.
3. Implement and test the requirements, adding `Implements:` and `Verifies:` references. Use executable contracts to express input constraints and expected behavior.
4. During editing, use the [MCP file and function tools](#mcp-tools-and-resources) for focused findings. Choose L1–L2 for static feedback.
5. Before merging and in CI, run `serenecode check` on the full source tree at your chosen depth. Review failures, incomplete checks, exemptions and advisories.

An MCP function check runs the pipeline on the file and returns findings
for the requested symbol plus relevant blockers. L3 can run the **whole
project's test suite**. Coverage is cached only for that request.

## What the checks establish

| Level | Checks | Backend |
|---|---|---|
| **L1** | Structural conventions, common contract mistakes, spec references, test-file matching, code quality, module health and likely dead code | AST analysis and vulture |
| **L2** | Static type checking | mypy with `--strict` |
| **L3** | Test outcome and per-function line/branch coverage | pytest, pytest-cov, coverage.py |
| **L4** | Contracts and optional reference calculations on generated inputs | Hypothesis |
| **L5** | Contract counterexamples within configured analysis budgets | CrossHair / Z3 |
| **L6** | Architectural and interface structure across modules | AST compositional analysis |

Normal runs start at L1. `--structural` selects L1 alone. `--verify`
starts at L3 and runs through the chosen depth, with a minimum of L3.
For a nonempty source tree, each requested stage from L3 through L5 needs
at least one passing record and no failures or skips. A later success
cannot fill a gap at an earlier stage.

- **L1** links requirements to code and tests through tags in function
  and class docstrings. You still need to review what the tests assert.
  Test-file matching starts only when SereneCode finds a `test_*.py` file under `tests/`.
- **L2** checks types across the requested files. A pricing function
  that returns a string despite its `-> int` annotation fails here.
- **L3** fails if pytest fails, even at 100% coverage. Each measured
  function must meet both line and branch thresholds (80% by default).
  Reports suggest tests for uncovered paths.
- **L4** uses a default Hypothesis budget of 100 examples per eligible
  function. A precondition such as `0.0 < x < 1.0` can guide generation.
  If the generator cannot satisfy the preconditions, the check is skipped.
- **L5** searches for a counterexample within time limits. The defaults
  are 30 seconds per condition, 10 seconds per path and 300 seconds per
  module. A clean search leaves open the possibility of a bug outside those bounds.
- **L6** checks dependency direction, cycles, explicit Protocol inheritance,
  signature compatibility, contract presence and declared integrations.
  You still need to check whether a caller satisfies a callee's preconditions.

See [verification semantics](https://github.com/helgster77/serenecode/blob/main/docs/VERIFICATION_LEVELS.md)
for coverage exclusions, input domains and which functions each level can check.

### Reading the evidence

For an individual method, look for its qualified name in the terminal report,
the CLI JSON `results` or the MCP `evidence` list. Level 4 can exercise public
static methods and methods with a constructible frozen dataclass receiver.
The CrossHair CLI adapter reports methods as unsupported. A complete project
run can include these exclusions. For Level 4, `examples_completed` counts
successful calls, which can include repeated inputs.

Level 4 derives inputs from simple numeric and nonempty text invariants on
dataclass fields. It also recognizes fixed formats such as
`re.fullmatch(r"[A-Z]{2}-[0-9]{6}", ticket) is not None`. For a narrower
domain, supply a Hypothesis strategy in the function's module. Explicit
strategies take priority. The original preconditions still apply.

```python
from hypothesis import strategies as st

__serenecode_strategies__ = {
    "number": {"ticket": st.sampled_from(["AB-000001", "CD-999999"])},
}
```

For method parameters use a qualified name such as `"SeatBlock.free_after"`.
See [input generation and limits](https://github.com/helgster77/serenecode/blob/main/docs/VERIFICATION_LEVELS.md#level-4-hypothesis--property-tests).

### Catching a wrong answer on the first run

A check like `result >= 0` accepts a zero charge for a one-gram parcel.
In a [variant of the parcel example](https://github.com/helgster77/serenecode/blob/main/docs/VERIFICATION_STATUS.md#first-run-checks-and-automatic-inputs),
the broken code passed that check. Level 4 warned that the rule was weak.
It reports `weak_postcondition` when it sees different scalar answers,
every postcondition takes only `result` and there is no reference calculation.
Use `--fail-on-advisory` to make advisories block a build.

The quick start relates the answer to the input in a postcondition.
Another option is to give Level 4 an independent calculation. In the
variant with the weaker condition, we added this to `src/rates.py`.

```python
def _expected_units(grams: int) -> int:
    """Count each started kilogram."""
    whole, remainder = divmod(grams, 1000)
    return whole + int(remainder != 0)


__serenecode_oracles__ = {"billable_units": _expected_units}
```

We also tested the reference against a known example. This matters for L3
coverage and because a reference can itself be wrong. Level 4 then failed
with `reference_mismatch` on the first run.

```text
Reference mismatch for billable_units(grams=1). Expected 1, got 0.
```

A [supported replay](https://github.com/helgster77/serenecode/blob/main/docs/VERIFICATION_LEVELS.md#replaying-a-counterexample)
keeps the expected answer. See [reference requirements](https://github.com/helgster77/serenecode/blob/main/docs/VERIFICATION_LEVELS.md#checking-expected-results)
for the supported values and failure modes.

## Conventions and code quality

Default and Strict flag stubs, mutable defaults, silent exception handling,
unfinished-work markers, recognized dangerous calls, `print()` in core,
bare `assert` outside tests and tests without recognized assertions.
They also flag simple postconditions that repeat a public function's
return type, with exceptions for `is_` and `has_` predicates. These checks
use syntax and can miss equivalent patterns. Minimal disables them by default.

L1 checks parameter names in `@icontract.require` and `@icontract.ensure`
lambdas. It flags required names that are missing from the function
signature or refer to its `*args` or `**kwargs`. It skips parameters with
defaults and recognizes special names such as `result` in postconditions.
On a function annotated `-> None`, `result > 0` fails this check while
`result is None` is allowed. Named predicates are outside this binding check.

When every value in a parameter's domain is valid, use a
`# no-precondition: <reason>` comment above the `def` or topmost decorator
to waive the precondition requirement. A bare marker waives nothing.

Under every preset, L1 flags a literal `enabled=False` on checked contracts
(including a fourth positional `False`) and common tautologies such as `lambda result: True`,
`x is x`, or `isinstance(x, object)`. Definitions inside a module-level `if`,
`try`, or `with` block are checked like top-level definitions.

The dead-code scan recognizes decorators such as `@app.get` and
`@router.post` and suppresses warnings for overrides it can resolve.
Use `@override` for methods that override a base outside the scanned sources.

L1 checks module health against the thresholds documented in `SERENECODE.md`.
Exceeding a warning threshold produces an advisory. Exceeding an error
threshold fails the check. Use `--skip-module-health` to disable these checks.

Test files get test-quality checks. They are exempt from module health
checks and production contract, annotation and docstring requirements.

### Choosing a preset

`serenecode init --level` chooses the project conventions and default
depth. `serenecode check --level` changes the depth for one run.

| | Minimal | Default | Strict |
|---|---|---|---|
| Default depth | L2 | L4 | L6 |
| Function contracts | Public functions | Public functions, with descriptions | Public and private functions, with descriptions |
| Architecture rules | Relaxed | Core/ports/adapters separation | Same separation, plus domain exceptions and loop/recursion comments |
| Path exemptions | Configured exemptions | Configured exemptions | None by default |
| Module health | Relaxed thresholds | Standard thresholds | Tighter thresholds |

Strict removes preset path exemptions. Backend eligibility, test-specific
rules, stateless and Protocol exceptions, and explicit suppressions still
apply. SereneCode checks for the presence of loop invariant comments only.

SereneCode reads supported patterns in `SERENECODE.md` over preset defaults.
Editing the module health tables has no effect on thresholds. For explicit
overrides, pass a `SerenecodeConfig` to `run_pipeline` in Python.
There is no `[tool.serenecode]` TOML policy loader.

## Example: hypothetical dosage calculator

The two examples illustrate contracts and verification on the same small problem. **They are demonstrations, not clinical software.** Their numeric limits and adjustment factors are invented example inputs, not medical guidance. They have no clinical validation or regulatory approval.

Both versions implement dose calculation, renal adjustment, a daily-total comparison, and one-directional contraindication lookup. Their tests passed in the [dated verification record](https://github.com/helgster77/serenecode/blob/main/docs/VERIFICATION_STATUS.md). This side-by-side example does not measure a general improvement in AI-generated code quality.

| Property | Plain example | SereneCode example |
|---|---|---|
| Dose maximum | Unit-test expectations | Postcondition, unit tests, and property tests; `calculate_dose` is exempt from L5 |
| Renal adjustment | Unit tests | Runtime bounds and normal-tier postconditions; L5 found no counterexample to the written contracts within its bounds |
| Tier boundaries, such as CrCl 30 | Explicit unit tests | Explicit unit tests; the contracts do not specify every tier multiplier |
| Daily-result consistency | No consistency contract | `check_daily_safety` postconditions check consistency while contracts are enabled; direct `SafetyResult` construction does not enforce the full relationship |
| Immutability | Frozen dataclass fields with mutable containers | Also shallowly frozen: field assignment is blocked, but contained lists and sets remain mutable; invariants do not prevent in-place mutation |
| Executable specification | No icontract decorators | 42 decorators: 10 preconditions, 13 postconditions, 19 class invariants |

The bundled example explicitly opts into bounded Level 4 generators. These exclude some extreme positive values allowed by the model invariants, including very small inputs that can round down to zero in a calculation. Only `adjust_for_renal_function` was exercised at L5 in the example's full run. The other three functions were exempt because of their signatures. A complete L6 verdict can include these exemptions. Arithmetic uses Python floats and retains their rounding and range limitations; it does not supply exact decimal dosing arithmetic.

Read [the plain version](https://github.com/helgster77/serenecode/tree/main/examples/dosage-regular/) and [the SereneCode version](https://github.com/helgster77/serenecode/tree/main/examples/dosage-serenecode/) side by side.

## Connect an editor

Register `serenecode mcp` as a Model Context Protocol (MCP) server over
stdio using the project's Python environment. For Claude Code, choose
one of these registrations.

```bash
# Static checks
claude mcp add serenecode -- serenecode mcp
# Trusted projects where the editor may also run tests and project code
claude mcp add serenecode -- serenecode mcp --allow-code-execution
```

If the editor starts elsewhere, supply `--project-root DIR` to the server.
MCP check tools default to Level 1. Pass `level` explicitly for deeper checks.

To try the second registration, stop at the [parcel example](#try-a-failing-example)
after creating the source and test files, before generating a regression.
Ask your agent to do the following.

> Check `billable_units` in `src/rates.py` at Level 4. Show me the failing
> input and explain the rule it breaks. Fix only the implementation, then
> recheck the original finding with `serenecode_verify_fixed`. Tell me
> whether the contract changed.

In a local run, leaving the bug in place returned `remaining`. Weakening
the contract to accept zero returned `contract_changed`. Restoring the
contract and fixing the rounding returned `fixed`.

## Check an edit and replay a failure

For an edit to a helper, pass the changed file relative to the project root.
Repeat `--changed` for additional edits. Omit the option for the usual full check.

```bash
serenecode check src --level 1 --changed src/rates.py --format json
```

Inspect `scope.selected_files`, `scope.affected_tests` and `scope.references`.
The checker follows imports back to callers within the requested path.
A **selected** pass covers only the listed files. Unknown changes, unresolved
source imports and Level 6 widen the run to the full requested path. If only
a file under `tests/` has unresolved imports, the planner includes every test
and their importers. Pytest retains control of test discovery at Level 3.

The MCP equivalent is `serenecode_check(path="src", level=1, changed_paths=["src/rates.py"])`.
A running server also reuses file-local structural results, docstrings, reference
tags and health measurements. It rereads sources and reevaluates project policy
on every request. Separate CLI invocations start with empty in-memory caches.

To preview renaming duplicate module indexes, run `serenecode tidy-tags .`.
Review the diff, then use `serenecode tidy-tags . --apply` to write it.
The command leaves incomplete headings and symbol-level tags alone.

For a trusted project, save supported counterexamples from Hypothesis or
CrossHair as focused tests. The second command adds `src` to pytest's
import path for the layout used in the quick start. Omit `-o pythonpath=src`
if your project already configures imports.

```bash
serenecode check src --level 4 --allow-code-execution --write-regressions tests/regressions
python -m pytest -q -o pythonpath=src tests/regressions
```

The check still exits with the failing level. Run the generated test before
and after fixing the implementation. Keep the test with the suite once it
passes. With `--level 5`, the same option also captures literal solver calls.
Without the flag, read `regression_test` in a failing CLI JSON detail or MCP
finding. SereneCode never overwrites a test. Review generated arguments before
sharing them. Replays need an importable top-level function and supported
literal arguments. For example, a custom object can prevent test generation.
When the source is available, the replay uses the installed SereneCode
package to detect changes to captured decorators and reference code.
Review any changed expectation against the original requirement before replacing a replay.

## MCP tools and resources

| Tool | Purpose |
|---|---|
| `serenecode_check` | Check the requested tree or select importers of `changed_paths` |
| `serenecode_check_file` | Check a source file with project context |
| `serenecode_check_function` | Resolve a symbol, check its file, return scoped findings and blockers |
| `serenecode_verify_fixed` | Recheck a finding by `rule_id` and level or match its message, requiring a passing scoped check |
| `serenecode_suggest_contracts` | Suggest signature-derived contract scaffolding for review |
| `serenecode_uncovered` | Report L3 uncovered paths and mock suggestions for a function |
| `serenecode_suggest_test` | Suggest a test scaffold for a function |
| `serenecode_validate_spec` | Validate a structured spec's format |
| `serenecode_list_reqs` | List requirement IDs |
| `serenecode_list_integrations` | List integration IDs |
| `serenecode_req_status` | Report one requirement's implementation/test references |
| `serenecode_integration_status` | Report one integration's references |
| `serenecode_orphans` | List requirements missing implementation or test references |
| `serenecode_dead_code` | Report likely dead code for review |
| `serenecode_module_health` | Return AST metrics and split suggestions for a file |

Function checks accept qualified names such as `Calculator.total`. Missing or ambiguous symbols return an error. A file-level failure can block a symbol check, and a target with no applicable execution evidence cannot borrow another function's passing result.

When calling `serenecode_verify_fixed`, supply `path`, `function`, a nonempty
`finding_substring`, the original `level`, `rule_id` and any `contract_fingerprint`.
The rule ID takes precedence over the substring. Accept a repair only after
a `fixed` response. Review `contract_changed` against the requirement.
An `indeterminate` result means the check could not establish a fix.

The server exposes `serenecode://config`, `serenecode://findings/last-run`, `serenecode://exempt-modules`, `serenecode://reqs`, and `serenecode://integrations`. These resources provide session/configuration context; they are not a persistent cache of verified source revisions.

## Agent skill

[`skills/serenecode/SKILL.md`](https://github.com/helgster77/serenecode/blob/main/skills/serenecode/SKILL.md) packages the workflow
as a SKILL.md skill: checking that the tool is installed, writing the spec first,
writing enforceable contracts, verifying at each level, and reporting the verdict.
It is meant for projects that have not yet run `serenecode init`, and for agents
that load skills rather than `CLAUDE.md`. To install it for Claude Code, copy the
`skills/serenecode/` folder into `~/.claude/skills/` or the project's
`.claude/skills/`.

Use the skill from the Git tag matching your installed package. The
package runs the checks. Once `SERENECODE.md` exists, its conventions
take precedence over the skill.

## Python API and results

```python
import serenecode

result = serenecode.check(path="src/", level=5, allow_code_execution=True)
print(f"{result.summary.verdict} (reached L{result.level_achieved} of L{result.level_requested})")
for record in result.results:
    if record.status.value not in {"failed", "skipped"}:
        continue
    print(f"{record.status.value} {record.function} @ {record.file}:{record.line}")
    for detail in record.details:
        print(detail.message)
        if detail.counterexample is not None:
            print(detail.counterexample)
        if detail.suggestion is not None:
            print(detail.suggestion)
```

The CLI, library API and MCP tools use the same pipeline. Python's
`check()` defaults to Level 6 and requires `allow_code_execution=True` at
Levels 3–6. The CLI uses the configured depth by default.

Read the verdict first. It can be `complete`, `failed` or `incomplete`.
Look for `summary.verdict` in the Python result and CLI JSON, or `verdict`
in an MCP check response. Compare `level_achieved` with `level_requested`.
The CLI JSON `results` list includes passing records and exemptions.
MCP `findings` omits passes and ordinary exemptions. Inspect `evidence`
for per-target outcomes at Level 3 and above.

**`summary.total_functions` counts result records.** A symbol can appear
at several levels. Module and spec records also count. The `exempt` count
includes `advisory_count`. A passing record applies only to its own stage.
Review scope, exemptions and skips alongside the verdict.

## CLI Reference

```text
serenecode init [<path>]                                                # interactive setup
                [--level minimal|default|strict]                        #   preset, skips the prompt
                [--spec existing|generate] [--mcp|--no-mcp]             #   remaining answers
                [-y|--yes]                                              #   use defaults, replace SERENECODE.md
serenecode tidy-tags [<path>] [--apply]                                # preview or rename duplicate module headings
serenecode doctor                                                       # backend availability, MCP setup, spec discovery
serenecode spec <SPEC.md>                                               # validate spec readiness
                [--format human|json]
serenecode check [<path>] [--level 1-6] [--allow-code-execution]        # run verification
                          [--spec SPEC.md]                              #   spec traceability
                          [--changed FILE]                              #   project-relative edit, repeatable
                          [--write-regressions DIR]                     #   save replayable L4/L5 failures
                          [--project-root DIR]                          #   root for imports, config + traceability
                          [--format human|json]                         #   output format
                          [--structural] [--verify]                     #   L1 only / start at L3
                          [--skip-module-health]                        #   skip file/function/param/class size checks
                          [--fail-on-advisory]                         #   exit 11 on advisories
                          [--per-condition-timeout N]                   #   L5 CrossHair budgets
                          [--per-path-timeout N] [--module-timeout N]   #   (defaults: 30/10/300s)
                          [--coverage-timeout N]                        #   L3 pytest/coverage subprocess (default 600s)
                          [--workers N]                                 #   L5 parallel workers (cap 32)
serenecode status [<path>] [--format human|json]                        # fresh L1 status check
serenecode report [<path>] [--format human|json|html]                   # report at preset depth
                           [--output FILE] [--allow-code-execution]     #   write to file
serenecode mcp [--allow-code-execution]                                 # boot the MCP server
               [--project-root DIR]                                     #   default root; stdio transport
```

**Environment (optional):** `SERENECODE_MAX_WORKERS` overrides `--workers`; `SERENECODE_COVERAGE_TIMEOUT` overrides `--coverage-timeout`. **`SERENECODE_DEBUG=1`** logs subprocess environment **key names** (not values) when tools spawn mypy, pytest, CrossHair, etc. Details: [docs/SECURITY.md](https://github.com/helgster77/serenecode/blob/main/docs/SECURITY.md).

### Check exit codes

| Code | Meaning |
|---|---|
| 0 | The requested check passed or no Python files were found. Inspect the scope and exemptions. |
| 1–6 | The lowest failing verification level. Invalid CLI usage can also return 2. |
| 10 | Incomplete verification, internal error or missing opt-in for deep checks. |
| 11 | Verification passed with advisories and `--fail-on-advisory` was set. |

Use `serenecode check` for CI. If the path contains no Python files,
the command prints `No Python files found.` even with `--format json`.
Require a report for the intended source files before accepting a pass.

The CLI can exit with 11 while JSON reports `passed: true`. Advisories
include likely dead code, module health warnings and weak postconditions.

## Security and limitations

Levels 3–6 require explicit `--allow-code-execution` because they run project code. The tool does not sandbox filesystem or network access. Hypothesis may execute in the server process; subprocess backends receive a filtered environment but retain your user privileges. L1–L2 omit the execution-based stages; when the project's mypy configuration sets `plugins` or `python_executable`, which make mypy run project-chosen code, Level 2 refuses to start mypy without the flag. See the [trust model](https://github.com/helgster77/serenecode/blob/main/docs/SECURITY.md).

Runtime icontract checks are enabled by default under normal Python execution. They can be disabled with a decorator's `enabled` argument (Level 1 reports a literal `enabled=False`) or, for decorators using the default, `python -O` / `PYTHONOPTIMIZE`. They check only the conditions written, at the points wrapped by icontract. Frozen dataclasses and invariants do not imply deep immutability or continuous monitoring of mutable fields.

A clean check does not establish that a spec is complete, that contracts capture intent, or that every input and dependency was checked. L4 strategies are restricted; L5 is bounded; L6 is structural. Suppressions and exemptions require review. Async property workers have a 30-second limit per target. Synchronous property tests still have no general wall-clock timeout. Wider benchmarks, persistent incremental verification, and baseline/diff gating remain opportunities documented in the [project review](https://github.com/helgster77/serenecode/blob/main/docs/PROJECT_REVIEW.md).

## Self-verification and architecture

The repository tests its own pipeline through unit, integration, and end-to-end tests. CI is configured for Python 3.10 and 3.13, strict mypy, a clean-wheel L3 smoke check, L2 self-checks, and a separate Python 3.13 full L6 job. This describes the workflow configuration, not an assertion that a remote CI run has passed.

The strict self-check integration test starts at **L4**. It exercises L4–L6 with `strict_config()` and does not establish compliance with strict L1 rules. The separate full CLI self-check uses the repository's **default** configuration and starts at L1. Recorded local evidence is in [VERIFICATION_STATUS.md](https://github.com/helgster77/serenecode/blob/main/docs/VERIFICATION_STATUS.md).

The CLI, library API, and MCP server compose a pipeline of checkers. Filesystem access and external tools sit behind ports/adapters; result models provide a shared representation for reporters. L6 checks supported architectural rules in this arrangement.

## Using an existing specification

If you use [Kiro](https://kiro.dev/docs/specs/) or [Spec Kit](https://github.com/github/spec-kit),
keep the design and planning documents as narrative inputs. Put the testable
behaviors in `SPEC.md`, link to those inputs in its `**Source:**` line and
use `serenecode spec SPEC.md` to validate the structure. SereneCode discovers
`SPEC.md` at the project root. Use `serenecode check --spec PATH` to
select a different structured spec. SereneCode checks
references to those IDs. Review the tests and contracts for whether they
capture the intended behavior.

## Disclaimer

SereneCode is provided as-is, without warranty. It cannot guarantee the absence of bugs and does not substitute for independent review, domain validation, or required certification. Users remain responsible for their systems' correctness, safety, and regulatory compliance.

## License

MIT
