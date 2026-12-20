## Serenecode

All code in this project MUST follow the same standards SereneCode ships to users: the embedded templates in `src/serenecode/templates/content.py` (default / strict / minimal) define the conventions the structural checker enforces. Read the relevant template before writing or modifying any code. Non-exempt public production functions with caller-supplied inputs must have icontract preconditions, and public production functions must have postconditions. Classes with state need meaningful invariants. Test functions follow test-quality rules without production contract, annotation, or docstring requirements. Follow the architectural patterns specified there.

Pre-existing `*_SPEC.md` or PRD files are narrative inputs; project-root `SPEC.md` with REQ/INT identifiers is auto-discovered for traceability; `--spec PATH` can select a structured spec elsewhere. `Implements:` and `Verifies:` tags are read from function and class docstrings only, and one tag may list several comma-separated identifiers; a tag in a module docstring is inert and is reported as misplaced.

### Verification (prefer MCP while editing)

After each work iteration (implementing a feature, fixing a bug, refactoring), run verification before considering the task complete.

**Preferred — MCP tools in the IDE (per-symbol, fast feedback):** use **`serenecode_check_function`** (or `serenecode_check_file`) on the code you just changed. Prefer this over shell `serenecode check` during active editing. Reserve **`serenecode_check`** for whole-tree / CI-style runs. If MCP wiring is unclear, run `serenecode doctor` for install and registration hints.

**CLI — batch / CI (when not using MCP for this step):**

Quick structural check (seconds):
```bash
serenecode check src/ --structural
```

Full verification with coverage and property testing (minutes):
```bash
serenecode check src/ --level 4 --allow-code-execution
```

Full verification including symbolic and compositional (minutes):
```bash
serenecode check src/ --level 6 --allow-code-execution --coverage-timeout 1200
```

### Reading Verification Output

Read the function, file, line and message. Use suggestions and counterexamples
when available. Check the aggregate verdict and the status of each record.

- **passed** — this record passed its own check stage, within that backend’s scope and bounds.
- **failed** — a violation was found. Read the message and suggestion to fix it.
- **skipped** — the check could not establish a result. Investigate missing dependencies, import errors, timeouts or insufficient generated inputs.
- **exempt** — excluded from this check stage or reported as a nonblocking advisory. Review the reason and whether deeper evidence is needed. `advisory_count` is included in the exempt count, and the human summary renders it that way — for example, `57 exempt (33 advisory)`.

`summary.total_functions` counts records, not unique functions. Read the aggregate verdict and achieved level as well as individual records. Function-scoped MCP requests run the file pipeline; L3 can run all project tests. Missing or ambiguous targets fail, and `serenecode_verify_fixed` requires a passing scoped check. Include `path`, `function`, a nonempty `finding_substring`, the original `level` and `rule_id`, and any `contract_fingerprint`. Review `contract_changed` or `indeterminate` before reporting a repair. See [verification semantics](docs/VERIFICATION_LEVELS.md) and the dated [verification record](docs/VERIFICATION_STATUS.md).

### Fixing Failures by Level

**Level 1 (structural)** — Missing contracts or annotations. The suggestion names the specific parameters or return type. Add the missing decorator. Level 1 also fails on:
  - A contract that cannot be enforced as written — a condition over `*args`/`**kwargs`, a condition naming a parameter the signature does not have, or `lambda result: ...` on a function annotated `-> None`. Fix the contract; do not delete it.
  - A precondition that is genuinely unnecessary because the parameter's annotated domain is already fully valid: waive it with `# no-precondition: <reason>`, never with a type-shaped tautology.
  - An `Implements:`/`Verifies:` tag in a module docstring, which nothing reads. Move it to the implementing or testing symbol.
  - A contract switched off with `enabled=False`, or a condition that cannot be false (`lambda x: True`, `not False`, `... or True`, `x is x`, `isinstance(x, object)`). Write a condition that constrains behavior.
  - A missing contract on a definition inside a module-level `if`, `try` or `with` block. The same rules apply to top-level definitions.

**Level 2 (types)** — mypy type errors. The suggestion includes the mypy error code and a fix direction. Fix the type annotation or the expression.

**Level 3 (coverage)** — Review pytest failures and collection errors first.
Check both line and branch coverage, including any uncovered edges. Treat
mock suggestions as guidance. pytest follows the project's test discovery.

**Level 4 (properties)** — Inspect the completed call count and any failing
inputs. For `weak_postcondition`, check how the result relates to the inputs.
For `reference_mismatch`, check both the implementation and the independent
reference against the requirement. For input generation problems, review
the domain and any registered `__serenecode_strategies__`. Avoid weakening
a requirement to silence a finding.

**Level 5 (symbolic)** — Review each solver counterexample and any excluded
targets. Use `--write-regressions DIR` with trusted L4 or deeper checks to
save supported failures. Run the generated tests before and after the repair.

**Level 6 (compositional)** — Cross-module architectural violations. Fix the dependency direction, add missing contracts at module boundaries, or correct interface mismatches.

### Writing Contracts

Write a postcondition that rules out a specific wrong answer. For instance,
check both membership and ordering when returning the smallest item.

```python
import icontract


@icontract.require(lambda items: len(items) > 0, "At least one item")
@icontract.ensure(lambda items, result: result in items, "Return an input value")
@icontract.ensure(lambda items, result: all(result <= x for x in items), "Return the smallest item")
def smallest(items: list[int]) -> int:
    """Find the minimum of a nonempty list."""
    return min(items)
```

A condition such as `lambda result: True` accepts any answer.

A condition can only name parameters the decorated signature supplies.
Level 1 rejects conditions over `*args` / `**kwargs` (use icontract's `_ARGS`
and `_KWARGS` placeholders instead), conditions naming a parameter that does
not exist, and `lambda result: ...` on a function annotated `-> None` — none
of these is enforceable as written.

Where a parameter's annotated domain is already entirely valid, waive the
precondition with `# no-precondition: <reason>` above the `def` or the topmost
decorator rather than writing a type-shaped tautology. The reason is mandatory.

Protocol classes and stateless adapters do not need `@icontract.invariant`. Add `# no-invariant: <reason>` above the class definition if the class has no state to constrain.

### Verification Scope

MCP check tools default to Level 1. For a selected CLI run, repeat
`--changed FILE` with each edited project-relative path. Check `scope`
before reporting what ran. Level 6 checks the full requested tree.
Review `results` in CLI JSON and `evidence` in MCP responses for deeper
checks. A complete verdict can include unsupported targets. Use the
[release checklist](docs/RELEASING.md) when preparing a distribution.
