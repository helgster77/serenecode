# Verification levels — setup and semantics

Use `serenecode_check_function` or `serenecode_check_file` while editing.
Run `serenecode check` on the full requested tree in CI and before release.
Use `serenecode doctor` to inspect the interpreter and available packages.
The [quick start](../README.md#quick-start) demonstrates a failing contract
and a saved regression.

| Entry point | Default depth |
|---|---|
| CLI `check` and `report` | Configured preset. Minimal L2, Default L4, Strict L6. An absent configuration uses Default. |
| CLI `status` and `check --structural` | L1 |
| MCP `serenecode_check`, `serenecode_check_file` and `serenecode_check_function` | L1 unless `level` is supplied |
| Python `serenecode.check()` | L6, which requires `allow_code_execution=True` |

For Levels 3–6, pass `--allow-code-execution` on the CLI or at MCP server
startup only for projects you trust. See the [trust model](SECURITY.md).

The achieved level is the highest contiguous completed level in the requested
run. A later successful stage cannot erase an earlier failure, skip, or lack
of execution evidence. L3 records pytest's outcome as well as coverage: failing
tests block verification even when every line was exercised. Coverage report
paths are interpreted relative to the project where pytest ran.

Scoped checks resolve requirements against the project's implementation context.
MCP function checks accept qualified names such as `Calculator.total`; ambiguous
or missing names fail explicitly. Responses retain blockers that prevented the
requested verification, and `serenecode_verify_fixed` confirms a fix only after
a passing check. Test files receive applicable test-quality checks without
production contract requirements or requests for tests of test files.

## Scope, verdicts, and configuration

Normal CLI checks start at L1. `--verify` starts at L3 and stops at the
selected depth, with a minimum of L3. For example, `--verify --level 4`
requests only L3 and L4. `--structural` takes precedence and requests L1
alone. Direct `run_pipeline` callers can select another `start_level`. Reaching L6 from L4 establishes only
L4–L6 completion in that run. For nonempty source scopes, L3, L4, and L5 each
require at least one passing record and no failed or skipped records. Exclusively
exempt results do not establish execution. Empty source scopes can pass without
execution and should not be treated as verification evidence.

`summary.total_functions` counts result records, including repeated symbols at
different levels and module/spec records. It is not a unique-function count.
Advisories have `exempt` status; `advisory_count` is included in `exempt`.
MCP summaries count ordinary exemptions, but its `findings` list omits them and
passing records. CLI JSON `results` retains those records and their details.

Function-scoped MCP requests execute the file pipeline and filter its results.
L3 can run the whole project's tests; coverage caching is per request, not across
edits. Module/type/spec blockers can therefore remain in a function response.
A scoped function range begins at its first decorator. Supply the original
`rule_id` and `level` to `serenecode_verify_fixed` along with the message
substring. When present, the ID takes precedence over the text. The `finding_substring` argument is required even with an ID. The status
is `remaining` if the rule still appears, `fixed` after a successful recheck
without it, or `indeterminate` if the check cannot establish the fix. A rule
ID groups findings by level, tool and finding type. A different violation in
the same group can keep the status at `remaining`.

For property and symbolic failures include the original `contract_fingerprint`.
The running server remembers up to 256 failing target and rule combinations.
After a restart, pass the fingerprint explicitly. A matching recheck with
changed expectations returns `contract_changed` and `fixed=false`. A deep
rule without a comparable fingerprint remains `indeterminate`.

MCP resolves relative paths and the default tree against its configured
project root. Absolute paths still select their own targets. Check responses
report the root, tools with evidence, and per-target `evidence` at L3 and above.
A successful test-quality check can produce no positive L1 record. A focused
request for such a test may return `not_exercised`. Use the file check for
structural findings and a test run to establish execution.

### Incremental checking

The built-in static checker keys file-local structural findings by source,
module path, display path and configuration. Separate bounded in-memory caches
reuse immutable docstrings, tags, import targets, health measurements and
dead-code facts. The keys include exact source content and the path when
relevant. Files over 196,608 characters bypass those caches. Discovery and
project checks run again, including when timestamps are unchanged. No result
from a prior pytest, mypy, property or symbolic run supplies a passing record.

For explicit selection use `--changed FILE` once per edit or `changed_paths`
in `serenecode_check`. Supply the full list of edits yourself. Selection
follows transitive importers, including relative and function-local imports,
within the requested tree. The planner also scans the project's `tests/`
directory to identify related tests and tags. Related tests outside the
requested tree are listed for context. Only `selected_files` are checked
directly. Changes to tests, package initializers, configuration, specs or
missing files widen selection to the full requested path. Recognized dynamic
imports, wildcards or syntax errors in source, ambiguous module identities
and L6 do the same. When the uncertainty is confined to `tests/`, the
planner seeds the reverse import graph with every test. This also includes
source files importing tests and their transitive callers. For dead-code
analysis, both full and changed-file runs compute name usage and overrides
across the requested tree. Changed-file runs then filter these warnings to
the selected files.
Arbitrary runtime dispatch and plugins can hide relationships. Use a full
run for CI and review `scope.mode` and `scope.reason` after a selective run.

`SERENECODE.md` selects a preset and supported prose overrides. Changing a
verification level does not select a different preset. Strict has no preset path
exemptions, but backend eligibility, test-specific rules, and explicit suppressions
still apply. Module-health numeric overrides are not parsed from Markdown tables;
use `SerenecodeConfig` in the Python API for explicit thresholds.

## Level 1 (structure and contracts)

`serenecode tidy-tags PATH` prints a diff for standalone module headings
whose IDs are all repeated with the same tag kind on symbols in that file.
`--apply` renames the headings to `Implementation index` or `Test index`.
The command preserves the IDs and leaves partial references, extra prose,
unusual literal forms, symlinks and hard-linked files for review. No project
module is imported. Run Level 1 again to check the resulting traceability.

- **What counts as a contract.** A decorator carrying a literal `enabled=False`
  is reported as a disabled contract. A literal `False` in the fourth
  positional slot is also recognized when no preceding argument is starred. A
  lambda condition that cannot be false is reported as a tautology: a truthy
  constant, `not False`, an `or` with a constant-true operand, a comparison of
  two literals, `x is x`, `isinstance(x, object)`. `x == x` is accepted — it is
  false for NaN. The condition is read from the first positional argument or
  from `condition=`.
- **Type-only postconditions.** Default and Strict flag the simple positional
  form `@icontract.ensure(lambda result: isinstance(result, int))` on a
  public function returning `int`. This separate quality check excludes
  private helpers and predicates beginning with `is_` or `has_`. Minimal
  disables it. Level 4 can still warn about result-only checks.
- **Snapshots.** Level 1 allows `OLD` in a postcondition. It can miss an
  absent snapshot. Exercise the function and check that the required
  `@icontract.snapshot` is present.
- **Which definitions are checked.** Module-level functions and classes, their
  methods, and definitions inside a module-level `if`, `try` or `with` block
  (including `if TYPE_CHECKING:` and both branches of a version check).
  Closures inside function bodies are not checked.
- **Test files** are recognised by their path *inside the project*: a `tests`
  directory segment, a `test_*.py` name, or `conftest.py`. A project that
  happens to be checked out below a directory called `tests` is still checked
  as production code.
- **Directories skipped during discovery:** hidden directories, `__pycache__`,
  `node_modules`, any directory containing `pyvenv.cfg` or `conda-meta`, and
  `build` / `dist` only when they sit beside a `pyproject.toml`, `setup.py` or
  `setup.cfg`. A package that is itself named `build`, `dist`, `env` or `venv`
  is checked.
- **Test-file presence** is checked only when the project has at least one
  `tests/test_*.py` file. A project with no tests at all gets no
  `No test file found` findings from Level 1; Level 3 is where missing tests
  block.
- An empty `SPEC.md` is reported as a spec with no requirements.

## Level 2 (types)

mypy runs with `--strict` and absolute input paths from the resolved project root. The same root controls the configuration preflight. A fatal mypy error or a timeout has
no source line and is reported as a failed `<mypy>` record at line 1. When the
project's mypy configuration sets `plugins` or `python_executable`, Level 2
refuses to start mypy without `--allow-code-execution`
(see [SECURITY.md](SECURITY.md)).

## Level 3 (test execution and coverage)

SereneCode starts pytest in the project root without a positional test directory,
preserving configured `testpaths`. Test modules take part through pytest. The
L3–L5 target inventory contains production modules. The default threshold is
80% for both per-function line and branch coverage. A method-level override
takes precedence over the coverage adapter's configured threshold.
Guarded functions are included. In a measured module, a conditional definition
whose definition line is missing and whose body has no executed line is
reported as `inactive_definition` without passing credit.
Pytest collection errors and test failures block L3 independently of coverage.
A `typing.Protocol` method whose body is exactly `...` (with or without a
docstring) is not a coverage target at all: that body never executes, so its
figure would record whether the module was imported — 0% when nothing imports
it, 100% when something does — and never whether an implementation was
exercised. A Protocol method with a real body, and a `...` body in a class
that is not a Protocol, both still count.
A function with no measured body line — the body is under
`# pragma: no cover`, is a bare stub, or sits on the `def` line — is reported
as `exempt` with type `no_measurable_lines`. The `def` line runs at import, so
it alone used to read as 100% coverage; it is now no evidence either way.

## Level 4 (Hypothesis / property tests)

SereneCode discovers contracted public module functions, static methods and
instance methods defined directly on public frozen dataclasses. The property
runner constructs a receiver, checks the complete precondition including
`self` and can try integer field values as boundaries for integer parameters.
Other instance receivers, class methods, properties and unsupported parameter
types receive explicit exclusions. A method appears as `Class.method`.
The terminal, HTML, CLI JSON and MCP evidence include the reason for exclusion.

### Checking expected results

A Level 4 pass says the generated calls met the checks that ran. A condition
such as `lambda result: result >= 0` can accept many wrong answers. When a
target returns at least two distinct scalar values and every postcondition
takes only `result`, SereneCode adds a `weak_postcondition` advisory to the
passing record. This uses observed integers, floats, booleans, strings and
bytes. Constant outputs, complex results and conditions that accept inputs
but ignore them can escape this heuristic. A legitimate range check can
also trigger it. Use `--fail-on-advisory` to return exit code 11 when any
advisory remains on an otherwise successful check.

For [an independent calculation](../README.md#catching-a-wrong-answer-on-the-first-run),
set `__serenecode_oracles__` in the defining module. Map the qualified name
of an eligible target to a separate named synchronous Python function.
Use a private name for the reference if it is only a helper. It receives
deep copies of the target's positional and keyword arguments, including
`self` for supported instance methods. Keep the reference deterministic and
free of side effects. It shares the interpreter and module state. Level 4
awaits an asynchronous target before comparing its answer.

The reference must return a bounded built-in literal value. Level 4 checks
the top-level type and Python equality. A mismatch fails with
`reference_mismatch`, even without a previous run. Investigate both
calculations. An invalid registration can produce `generation_error`.
Copy failures, reference exceptions and unsupported expected values produce
`reference_error`. These skipped checks supply no passing evidence.
A successful comparison replaces the need for the result-only warning.
The symbolic solver does not use the reference.

### Supplying strategies

For constrained domains, declare a dictionary in the module that defines
the target. The outer key is the function or qualified method name. Each
inner key names a parameter, and its value is a Hypothesis strategy.

```python
from hypothesis import strategies as st

__serenecode_strategies__ = {
    "number": {"ticket": st.from_regex(r"[A-Z]{2}-[0-9]{6}", fullmatch=True)},
}
```

Overrides replace derived strategies for those parameters. The normal
contract checks still apply. Receiver parameters are reserved. A malformed
entry or error while drawing inputs produces a skipped `generation_error`.
A failed call has its own failure record. A pytest property test continues
to supply Level 3 evidence independently.

Selected SereneCode result types have built-in strategies. The bundled example
opts its two model classes into specialized strategies via the class attribute
`__serenecode_example_strategy__ = True`. A class name or import path alone
does not activate those generators.

### Input domains

Numeric literals can bound a strategy directly. Both orientations (`x > 0`
and `0 < x`), chained comparisons and strict float endpoints are supported.
Literal membership tests, equalities and disjoint numeric intervals can be
combined with `or`. When every alternative can be derived, the generator
includes each one. Sampling can still miss an alternative. Unrecognized
disjunctions and negations retain the base strategy and filtering.

Level 4 can also infer the following inputs from inspectable lambdas.

- A dataclass invariant such as `lambda self: 8000 < self.code <= LIMIT`
  can bind a constructor field to numeric literals or numeric module
  constants. Multiple bounds are combined. `self.name != ""` and
  `len(self.name) > 0` can produce nonempty strings. A successful draw
  reuses the constructed object. Construction still runs the invariants,
  including relationships between fields. Narrow relationships may still
  need a supplied strategy for the entire object.
- Positive calls such as `re.fullmatch(r"[A-Z]{2}-[0-9]{6}", ticket)`,
  including the form ending in `is not None`, supply matching strings.
  This recognizes literal patterns up to 128 characters long with simple
  characters, classes, `\d`, `\w`, `\s` and fixed one- or two-digit
  repetition counts. Flags, negation, variable patterns and unbounded
  repetitions fall back to ordinary generation and filtering.

The default budget is `max_examples=100` per eligible
function. `examples_completed` records calls that returned successfully,
including repeats during shrinking. Zero-argument functions run once. Basic strategies sample
integers from −1000 to 1000, finite floats from −1,000,000 to 1,000,000, and strings
or bytes of length 0–100. Other type-specific strategies can use different domains.
NaN, infinity, extreme integers, and arbitrary-length strings are therefore not
covered by these basic strategies. Hypothesis uses `deadline=None`.
Declared coroutines run in a separate interpreter with a 30-second limit
per target, including generation and shrinking. A timeout produces a skipped
finding. Synchronous targets run in-process without a general wall-clock limit.
Generator bodies are excluded.

Enabled runtime contracts stay active during Level 4, including those
on functions the target calls. Avoid optimized Python execution and
disabled decorators when collecting evidence. A violation of a *callee's*
precondition is therefore reported against the target: it means the target's
own preconditions admit an input its implementation cannot handle. A target
that calls `sys.exit` (or raises another non-`Exception` exit) is reported as a
`crash` finding; a module that exits while being imported is reported as an
import failure. Neither ends the run.

## Level 5 (bounded symbolic search)

The CrossHair CLI searches eligible contracted top-level functions and records unsupported methods as exemptions. The CLI defaults are
30 seconds per condition, 10 seconds per path, and 300 seconds per module. Backend
heuristics exclude some modules and signatures even under Strict. Exempt targets
were not solver-checked; a pass on another target does not cover them. A successful
search reports that no counterexample was found within the configured analysis
bounds, not a proof over all Python values or paths.

CrossHair runs with `--report_all`. A bounded search that returns “Not
confirmed” supplies only the bounded result described above. A solver
that reports it could not meet a precondition produces an inconclusive
record. A lost or unrecognized target report cannot pass.

### Replaying a counterexample

CLI JSON details and MCP findings may include `regression_test`. Use
`--write-regressions DIR` on a trusted L4 or deeper check to save these as
new pytest files. SereneCode captures generated arguments before the target
can mutate them. The solver path parses literal arguments for the named
function and renders them afresh. Both paths require an importable top-level
target and bounded built-in values. User-defined objects, nonfinite numbers,
cycles and oversized calls can prevent generation.

Run the test in the same import environment with runtime contracts enabled.
The live contract supplies the expected behavior. A property replay with
a reference also compares the answer with the saved expected value.
When source is available, the replay checks a SHA-256 digest of normalized
decorator syntax on the function and its directly named contracted helpers.
The digest includes the module name and function syntax of registered
references. Removing or editing one can trigger `contract_changed` when
verifying a repair. The test imports
SereneCode to compare the digest. Comments, spacing and an ordinary body
edit preserve the fingerprint. Changing decorators or direct contracted
dependencies can require review even for a valid repair. A digest cannot
classify a change as stronger or weaker. It cannot detect every change
inside a separate predicate, global value or dynamically resolved dependency.
Review the original counterexample and add an independent expected value
before accepting a change in requirements.

## Level 6 (compositional)

### Declared calls

Use `Kind: call` on an integration in `SPEC.md`, with a `Source` symbol,
a `Target` and `Supports` references to requirements.

- **What “call” means:** The checker looks at the **body** of the tagged function or class (the symbol that carries `Implements: INT-xxx`). It looks for:
  - a **call** matching the declared target after resolving direct imports and aliases, or
  - an **`isinstance(..., Type)`** where the type expression matches that same target (including `pkg.sub.Type` and tuple-of-types forms).
- **Comma-separated targets:** If `Target` contains commas, **every** listed target must appear (logical **AND**). Prefer one integration per boundary if that keeps the spec easier to read.
- **Markdown in fields:** `Source`, `Target`, and related INT lines may use backticks; the parser strips them so `` `module.Type` `` matches `module.Type`.

A simple target such as `units` accepts a matching final component. A
qualified target such as `rates.units` accepts `from rates import units as u`
followed by `u(x)` and rejects `legacy.units(x)`. A call must belong to the
specified source symbol. Calls in function decorators, default arguments and
uncalled nested definitions do not count as evidence in that function.
For a target such as `jobs.Engine.run`, the checker recognizes both
`Engine().run()` and `engine = Engine()` followed by `engine.run()` when
`Engine` was imported from `jobs`. Direct assignments in a function are
read in order. This is lexical evidence. Factories, runtime dispatch,
re-exports and conditional rebinding may require review.

### Architecture and interfaces

Use `Kind: implements` for a declared implementation relationship. Review the
explicit inheritance and method signatures as well as the tags.

The dependency-direction rule reads every import in a core or ports module,
wherever the statement is written: top level, inside a function, a `try`, or an
`if` (including `if TYPE_CHECKING:`). `from package import name` counts as an
import of `package.name` too, and a string literal passed to
`importlib.import_module` or `__import__` counts as an import of that module.
A module name computed at runtime cannot be seen. Cycle detection uses
top-level imports only. Contract presence at this level follows Level 1: a
`# no-precondition: <reason>` waiver is honoured, class invariants are
required only when the configuration requires them, and test files are not
asked for contracts.

L6 checks recognized AST structure, explicit Protocol inheritance/signature
compatibility, dependency direction, and contract presence. It does not establish
logical compatibility of preconditions and postconditions across a call chain.
Integration tags and a syntactically matching call are not proof of correct
runtime ordering, data flow, or requirement behavior.

## Specification and traceability

A tag supplies a reference. Production code can contain a `Verifies:` tag
and satisfy a reference check even when no test ran. Keep verification tags
on the actual tests and inspect pytest results independently.

- **Where tags are read:** `Implements:` and `Verifies:` are recognised on function and class docstrings. One tag may list several identifiers, comma-separated, mixing `REQ-` and `INT-`. A tag in a *module* docstring is not read; it is reported as a misplaced tag rather than silently ignored, because the only other symptom is the item being reported as having no implementation and no test.
- **Narrative vs traceability:** PRDs, `README` sections, and `*_SPEC.md` files are inputs. REQ/INT traceability and `serenecode check --spec` use project-root **SPEC.md** by default; `--spec PATH` explicitly selects a structured spec elsewhere. A structured spec must include a `**Source:** …` line (see the Spec Traceability section in your project's `SERENECODE.md` from `serenecode init`, or the embedded templates in `src/serenecode/templates/content.py`). Run `serenecode doctor` to see whether SPEC.md and narrative-looking files were detected at the project root.
- Use **one primary target per comma segment**; avoid stuffing unrelated names into a single `Target` line unless you intend AND semantics.
- Use a qualified target when the identity of the providing module matters.

## Related reading

- [SECURITY.md](SECURITY.md) — trust model for `--allow-code-execution` (required for Levels 3–6 as implemented today).
- Your project's `SERENECODE.md` (from `serenecode init`) — conventions the structural checker enforces; source templates live in `src/serenecode/templates/content.py`.
