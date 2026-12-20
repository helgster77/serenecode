# Verification record — 19 December 2026

The 0.8.0 release preparation uses a local checkout based on `22bcaa8cd0fe`
on macOS arm64. The sections below record different snapshots. Local results
do not establish a remote CI outcome or a publication on PyPI.

## PyPI release preparation — 19 December

PyPI listed 0.7.0. The checkout, lockfile, wheel and source archive all
reported 0.8.0. Fresh installations and upgrades from the 0.7.0 wheel
passed dependency checks and the Level 3 smoke test on Python 3.10.20
and 3.13.12. The previous wheel's SHA-256 matched PyPI's published digest.
In all four environments, the README example found the bug at Level 4,
the saved regression caught it at Level 3 and the repaired version passed.

The Python 3.10 suite passed 2,127 tests with one Hypothesis warning about
`.example()`. The Python 3.13 Level 6 check completed in 8m 44.9s with
835 passing records, zero failures, zero skips and 623 exemptions including
130 advisories. The additional advisory since 14 December was a result-only
postcondition on `is_valid_verification_level`. The implementation passed
its separate tests for valid and invalid levels.

The build now selects release files explicitly. In a temporary checkout,
both archives excluded dummy credentials, including a package-local key
file. The offline [archive check](../tests/smoke/check_release_files.py)
rejected synthetic credentials in either archive without echoing values.
The [release checklist](RELEASING.md) includes that check and a separate
review of the file lists.

The packaging changes left the wheel byte-identical. From the rebuilt
source distribution, both Python versions passed strict mypy, Level 2
and the 2,085 non-slow tests. The 42 slow tests were excluded from those
two additional runs.

## 0.8.0 release checks

The following measurements are from 14 December.

The full CLI self-check completed **Level 6** in 8m 32.0s on Python 3.13.12
with 835 passing records, 0 failures, 0 skips and 622 exemptions.
The exemptions include 129 advisories, of which 13 flag result-only
postconditions. These counts include repeated symbols at different levels.
Level 4 verified 64 targets and Level 5 recorded 21 bounded passes.
A complete verdict allows exclusions.

```bash
serenecode check src --level 6 --allow-code-execution --coverage-timeout 1200 --workers 7 --format json
```

| Check | Local result |
|---|---|
| Locked dependencies | Strict mypy passed on 77 files and the Level 2 self-check completed on Python 3.10.20 and 3.13.12. The specification validated with 86 requirements and five integration points. |
| Repository tests | Python 3.10 passed 2,127 tests with one existing Hypothesis warning about `.example()`. Python 3.13 collected 2,127 tests and ran the suite under the full gate's coverage stage. |
| Examples | The plain example passed 59 tests and the SereneCode example passed 67. The latter completed Level 6 with 47 passes and seven exemptions on Python 3.13. |
| Documentation | Checked all 15 Markdown files, repository links, headings referenced by links, code fences, eight CLI commands, 29 long options, 15 MCP tools and five resources. Rendered the Markdown package description and exercised the README example. |
| Distribution | Both archives passed `twine check --strict`. A rebuild from the source archive produced a byte-identical wheel. Clean wheel installs with the MCP extra passed dependency checks, the Level 3 smoke test and the Level 4 README workflow on both Python versions. |

The clean installs resolved dependencies independently of `uv.lock`.
On Python 3.13, the installed wheel repeated the 35 trials described below.
Verdicts, achieved levels, CLI and pytest exit codes, reported finding types
and regression replay outcomes matched. The MCP repair check returned
`remaining` for the original bug, `contract_changed` for either alteration
of the reference and `fixed` for the repaired calculation.

See the [release checklist](RELEASING.md) for the build and verification steps.

## First-run checks and automatic inputs

These field trials used the development build before the version change.
It still reported 0.7.0 and included work beyond the `v0.7.0` tag.

The installed wheel ran **35 trials on seven invented projects**. Level 4
caught six selected behavior errors that passed ordinary pytest, including
a dropped ticket digit and a partial carton missing from a print order.
The six cases used their normal contracts or a supplied reference. Other
trials deliberately weakened the checks. These examples do not estimate
detection rates on other projects.

| Trial | Observation |
|---|---|
| One-gram parcel, result-only postcondition | The broken implementation still passed by default. Level 4 added `weak_postcondition`. In the isolated case this was the only advisory and `--fail-on-advisory` returned 11. |
| Same parcel with a reference | The first run reported `reference_mismatch`, expected 1 and got 0. The generated pytest failed before repair and passed afterwards. The corrected function completed 100 calls against the reference. |
| Print shop | Field invariants supplied 100 valid print runs. A reference caught 240 cartons where 241 were needed. Object inputs prevented literal replay. |
| Ticket number | The literal regex supplied 100 matching tickets without a registered strategy. The dropped digit failed at Level 4. A supplied strategy also worked. |
| Deeper checks | The working async and waiting-room examples reached Level 4. Three requests for Level 6 remained incomplete because no target was eligible for symbolic checking. |

A fresh MCP server using the installed wheel reported `remaining` for the
unchanged parcel bug and `contract_changed` after either removing the
reference or making it repeat the bug. Restoring the original reference
and repairing the calculation returned `fixed`.

### Existing projects with constrained inputs

The four related project copies in the earlier trial had completed zero,
zero, zero and one successful calls to the target using automatic inputs.
With the new generator, **all four reached a contract failure** with no
manual strategy. Each full Level 4 run had one failing target and no skips.
These checks used temporary copies with duplicate tag headings cleaned up
where present. The original projects stayed unchanged.

A second, focused experiment captured the failing arguments and passed
them directly to each implementation. All four reproduced the violation.
Positive floating-point inputs rounded to zero during multiplication or
division, contradicting an invariant that required a positive result.
These were extreme values admitted by the exercise contracts. The projects
share a problem definition, so this is evidence for one class of edge case.
Three used Python 3.13.12 and one required 3.14.4.

### Local verification

The checkout completed Level 6 in **8m 38.9s** on Python 3.13.12 with
835 passing records, zero failures, zero skips and 622 exemptions
including 129 advisories. Counts include repeated symbols at different
levels. This run used the default project configuration.

```sh
serenecode check src --level 6 --allow-code-execution --coverage-timeout 1200 --workers 7 --format json
```

Level 3 found sufficient coverage for 469 records and no measurable lines
for 159. Level 4 completed 4,553 calls on 64 targets, excluded 124 and
flagged 13 result-only checks. Eight of those warnings were for predicates
whose postconditions check only that the result is a boolean. Each
warning identifies a gap in what the condition can detect. It supplies
no evidence that the implementation returned a wrong answer.
Level 5 recorded 21 bounded passes and 167 unsupported targets.

| Check | Result |
|---|---|
| `serenecode spec SPEC.md` | Valid, 86 requirements and five integration points |
| `mypy src examples/dosage-serenecode/src` | Passed on 77 files |
| `pytest -q -m 'not slow'` | 2,082 passed and 42 deselected on Python 3.10.20 and 3.13.12, with one existing Hypothesis warning about interactive `.example()` use |
| Focused tests on Python 3.14.4 | 50 passed across input generation, reference calculations, contract fingerprints, replay and methods |
| Bundled example | Completed Level 6 on Python 3.10 and 3.13 with 47 passes and seven exemptions including four advisories |
| Packaging | Wheel and source archive passed `twine check`. All 72 Python source files matched the wheel. |

## Earlier field trials

SereneCode caught **five of five planted behavior errors** that passed the
ordinary tests, up from four. These were deliberately chosen examples. The
result does not estimate a general detection rate. The 30 trials on six
small projects also included working implementations, changes to their
specifications and cases with too little evidence to verify a function.

| Example | What changed in the rerun |
|---|---|
| Seat booking | Booking the last seat now fails Level 4 on `SeatBlock.free_after`, even when a helper passes and line and branch coverage are both 100%. |
| Parcel pricing | A valid import alias passes. A different module with the same final function name fails Level 6. The caller names the helper whose contract failed. |
| Dispatch | Generated inputs reached both shifts. Level 4 detected the evening error that previously needed the symbolic solver. |
| Retry | The asynchronous counterexample still reproduces in pytest. |
| Ticket numbers | The supplied regex generator lets Level 4 run the correct implementation and reject the broken one. Without it, Level 4 remains inconclusive and Level 5 finds the error. |
| Waiting room | The project’s own constructor now receives its actual fields. The original module name and the renamed module both complete Level 4. |

Five generated tests across four of the five behavior changes failed before
the repair and passed afterwards. The seat case uses an object receiver,
so it reports the failing call without a literal replay. Both parcel
replays still failed when only the contract was weakened. An MCP stdio
session returned `remaining`, `contract_changed` and `fixed` in order for
the bug, changed postcondition and repaired implementation.

**Limits at that point.** Starting with the weak parcel contract and no
previous evidence let the broken calculation pass without a warning. Fingerprints flag changes to known
expectations. They cannot judge whether a contract is adequate. Level 4
supports static methods and constructible frozen dataclass receivers.
The CrossHair CLI adapter explicitly excludes methods. See the
[verification semantics](VERIFICATION_LEVELS.md) for additional limits.

### Results on existing projects

These runs used copies of 14 local trees with 880 Python source files.
Several were variations on the same exercise. The tag cleanup renamed
standalone duplicate headings in 491 files and a second preview was empty.
Level 1 blocking records fell from 1,702 to 1,211. Six trees passed, up
from three. Partial headings and headings containing other prose stayed
in place for review.

For one selection per tree, the first comparison found 64 extra dead-code
advisories on five trees because some uses were outside the selected files.
After preserving references and inheritance across the requested tree, the
selected files matched **all 496 findings** from the full checks, with no
extras. The full scans themselves retained the same findings on all 14
trees. The comparison included the path, status, rule, line, symbol,
message and number of occurrences. A selected scan can still omit issues
in files outside its scope.

| Source files | Selected | Earlier full | Updated full | Updated selected |
|---:|---:|---:|---:|---:|
| 96 | 8 | 731.7 ms | 141.2 ms | 107.3 ms |
| 165 | 2 | 730.2 ms | 187.4 ms | 127.3 ms |
| 80 | 13 | 250.1 ms | 71.4 ms | 79.5 ms |
| 54 | 44 | 537.3 ms | 89.0 ms | 107.0 ms |

The times are medians of five Level 1 MCP handler calls per mode, after a
warm-up and with a fresh comment edit before each call. The modes ran in
alternating order without transport overhead. The earlier build already
had the changes for unresolved test imports. The updated build caches
file-local dead-code facts and accommodates larger files. Full scans were
71–83% faster in these runs. Selection overhead still made two of the
four updated selected runs slower than their corresponding full scans.
Other verification jobs ran concurrently. These figures are local
observations and exclude cold startup.

### Calls through a local instance

On a separate ten-file project the stricter integration check initially
rejected a valid call. The code imported a class, created a local instance
and called its `run` method. After resolving the receiver in statement
order, the rebuilt wheel completed Level 6 on the same copy with 135
passing records and 48 exemptions. Level 4 exercised three targets and
excluded 15. Level 5 checked two and excluded 16. Regression tests cover
a different class with the same method and reassignment on either side of
the call.

### Existing projects with constrained constructors

Four separate copies of the same programming exercise had a function with
complex input objects. Using automatic generation, three completed zero
calls to that function and reported an incomplete check. The fourth
completed one call and the project reached Level 6. Two of the incomplete
copies had previously passed with the implicitly selected example generator.

In separate Level 4 checks I registered the project’s existing Hypothesis
strategies for two variants, adapted a third variant’s own test factories
and property ranges, and explicitly enabled the bundled generator on the
compatible fourth variant. Each completed **100 calls** to the target.
These are focused property checks, separate from a full project verdict.
The variant requiring Python 3.14 ran on 3.14.4 and the other three used
3.13.12. Changes to these projects stayed in temporary copies.

### Verification of the updated checkout

The repository completed Level 6 in 9m 12.8s on Python 3.13.12 with
828 passing records, zero failures, zero skips and 601 exemptions including
115 advisories. Counts include repeated symbols at different levels.

```sh
serenecode check src --level 6 --allow-code-execution --coverage-timeout 1200 --workers 7 --format json
```

Level 3 ran the repository suite (2,096 tests collected), including the
strict integration check. There were 467 sufficient coverage records and
157 exemptions with no measurable lines under the current coverage
configuration. Level 4 completed 4,553 calls across 64 targets and excluded
122. Level 5 returned 21 bounded passes and 165 unsupported records.
A complete project verdict can include these exclusions.

| Check | Local result |
|---|---|
| `serenecode spec SPEC.md` | Valid, 82 requirements and 5 integration points |
| `mypy src examples/dosage-serenecode/src` | Passed on 76 files |
| Bundled example, full L1–L6 | Python 3.10 and 3.13 both completed with 47 passing records and 7 exemptions including 4 advisories |
| `pytest -q -m 'not slow'` | 2,054 passed and 42 deselected on both Python 3.10.20 and 3.13.12, with one existing Hypothesis warning about interactive `.example()` use |
| Distribution | Wheel and source archive passed `twine check`. The wheel installed into a fresh environment and reproduced all 30 trial outcomes, including the two broken seat variants |
| Parallel solver startup | Three passes over 71 modules with seven workers and a simulated solver process completed without import errors |

## Earlier checks on 14 December

The following measurements predate the field trial changes.

| Check | Local result |
|---|---|
| `serenecode spec SPEC.md` | Valid, 77 requirements and 5 integration points |
| `mypy src examples/dosage-serenecode/src` | Passed on 72 files |
| Repository, full L1–L6 on Python 3.13.12 | Complete in 9m 0.1s. 805 passing records, 528 exemptions including 112 advisories, zero failures or skips |
| `pytest -q -m 'not slow'` | 1,996 passed and 42 deselected on each of Python 3.10.20 and 3.13.12. Both emitted the existing Hypothesis warning about interactive `.example()` use |
| Bundled example, full L1–L6 | Both versions completed with 47 passing records, 7 exemptions and no skips or failures |
| MCP over stdio | From a separate directory, the server used the configured root, retained the unchanged advisory, reported an async failure and confirmed the corrected implementation |
| Regression replay | Fresh pytest processes reproduced synchronous, asynchronous and CrossHair failures and passed on the corrected source |

The repository command was
`serenecode check src --level 6 --allow-code-execution --coverage-timeout 1200 --workers 7 --format json`.
Level 3 ran the repository suite, including the strict L4–L6 integration
test. Pytest collected 2,038 tests. The outer Level 4 run recorded 4,053
completed calls across 59 targets. Level 5 returned 21 bounded passes.

The six high-priority reproductions from the [December review](REVIEW-2026-12-14.md)
now give the expected verdicts. A failure in the second configured pytest
directory and an active uncovered function both exit 3. The async contract
and disjunctive precondition examples both exit 4. Type checking exits 2
from either working directory. An unchanged decorator-line advisory stays
open when checked by function name.

The field trial follow-up above covers two more cases from the review. A
declared integration source must match its tag and a call in a default argument
cannot supply evidence of a call in the function body.

Other cases remain open. Project-launched child processes can pollute stdout.
The checker can miss a required `OLD` snapshot, treat production verification
tags as test references, and lack a positive L1 record for a passing test
function in a focused MCP check.

### Local performance comparison

Both implementations checked copies of the same source and test files from
`22bcaa8cd0fe`. After warming the MCP handler, the benchmark changed one
comment before each of five Level 1 checks of `run_pipeline`. A sixth edit
introduced an invalid requirement tag, which both implementations rejected.
The second benchmark measured three runs against 400 synthetic coverage
entries, building a new index in each run. Neither measurement includes
network transport. Wall times vary with machine load.

| Median time | Base revision | Updated checkout |
|---|---:|---:|
| One function check after a small edit | 468.60 ms | 72.79 ms |
| All 400 report lookups | 714.33 ms | 4.95 ms |

## Historical measurements — 7 September 2026

This records local measurements of the working tree containing the seven defect
fixes and documentation/template corrections. The base commit was
`a2fb95fb76dc1699bf5f198d021d14dfcf87a1bd`; changes were uncommitted. Package metadata said
`0.5.1` at the time of that run. The November rerun below used `0.7.0`.
The [machine-readable snapshot](verification-2026-09-07.json) contains the counts,
commands, timestamps, and tool versions **of that run only** — it is a dated
artifact and does not carry the re-measured numbers noted below. Refresh this record when the inputs change;
it is a dated result, not a continuously updated badge.

**Superseded in part.** Figures below are from 7 September 2026 unless a
later date is given. The contract-binding checks, the CLI and
Level 4 corrections, and the contract/coverage scope changes of
`REQ-037`–`REQ-053` and `INT-005` landed afterwards and changed
some of these inputs, so the record needs a full re-measurement before its
counts can be quoted again. Measured after that work, on the same machine:

- Root `SPEC.md` validates with **53 requirements and 5 integration points**
  (was 36 and 4).
- `pytest --collect-only -q` collects **1877 tests** (was 1770).
- `pytest -q`: **1861 passed, 16 skipped**, exit 0.
- `serenecode check src --level 4 --allow-code-execution`: exit **0**,
  **complete**, 1071 records — 845 passed, 0 failed, 0 skipped, 226 exempt
  including 104 advisories. Wall time 6m 4.0s.
- `mypy --strict src`: passed on **61 source files** (was 63 across src and
  the example; this run covers `src` only).

The L5/L6 stages, the example-project runs, and the icontract decorator count
in the tables below were not re-measured in that pass.

**Re-measured on 10 November 2026**, on the tree of the `Prepare 0.7.0`
commit. Its parent, `afa59a4`, holds the verdict-soundness work of
`REQ-054`–`REQ-070`; the preparation adds the version bump, the lockfile, and
the changelog. The measurements were taken before that commit was made. Same
machine, Python 3.13.12:

- Root `SPEC.md` holds **70 requirements and 5 integration points** (was 53
  and 5).
- `pytest --collect-only -q` collects **2012 tests** (was 1877).
- `pytest -q`: **2012 passed**, 0 skipped, exit 0, 5m 34s.
- `serenecode check src --level 6 --allow-code-execution --format json`: exit
  **0**, achieved **L6**, **complete**, 1,276 records — 774 passed, 0 failed,
  0 skipped, 502 exempt including 107 advisories. Wall time 10m 32.2s. The
  report's `version` field read `0.7.0`.
- `mypy src examples/dosage-serenecode/src`: passed on **68 source files**.
- `examples/dosage-serenecode`: `pytest -q` 67 passed; the L6 command exited 0,
  complete, L6, with 47 passed records, 0 failed, 0 skipped, 7 exempt including
  4 advisories. `examples/dosage-regular`: `pytest -q` 59 passed. The example
  runs were measured earlier the same day, before the version bump; no source
  file changed in between.
- Python 3.10.20, with the locked dependencies, mirroring the CI job:
  `mypy src examples/dosage-serenecode/src` passed, both Level 2 self-checks
  exited 0, and `pytest -q` passed all **2012** tests. The full 3.10 suite ran
  before the version bump; after it, the 1970 tests not marked slow were
  re-run and passed.
- `uv build` produced the `0.7.0` wheel and sdist; `twine check` passed both,
  and the clean-wheel Level 3 smoke check passed on Python 3.10.

Two things about this run differ in kind from the earlier ones. CrossHair is no
longer imported into the SereneCode process (`REQ-054`), so icontract contracts
are enforced during Level 4 inside a Level 5 or Level 6 run and throughout the
test suite; before, they were switched off in both. And Level 4 input
generation is unseeded, so a rare counterexample can appear in one run and not
the next: one such finding (a whitespace-only name accepted by the Level 6
dataclasses) appeared once in 24 strict Level 4 runs, was fixed, and did not
recur in 36 further runs. A passing run is evidence within those bounds, not a
proof that no further rare input exists.

These are local measurements. Remote CI has not run on this tree, and nothing
here is a claim about a published PyPI artifact.

### September framework results

```bash
.venv/bin/serenecode check src --level 6 --allow-code-execution --format json
```

The complete L1–L6 run exited **0**, achieved **L6**, and reported **complete** at
`2026-09-07T21:56:33.779249+00:00`. Wall time: **9m 37.7s** on this machine.
L3 ran the full repository test suite under coverage and accepted its successful
pytest outcome. Timing depends on the machine, dependencies, and analysis budgets.

| Result records | Count |
|---|---:|
| Total (`total_functions`) | 1,139 |
| Passed | 800 |
| Failed | 0 |
| Skipped | 0 |
| Exempt, including advisories | 339 |
| Advisory subset of exempt | 101 |

These are **records, not unique functions or pytest test counts**. A symbol may
appear at several levels; module and spec records also count. Advisories are
included in exemptions. A complete verdict includes exclusions and does not imply
that every function was exercised by every backend. Ordinary MCP `findings` omit
passing records and non-advisory exemptions; CLI JSON retains them.

`pytest --collect-only -q` collected **1770 tests**. Collection is not a
pass count. The CLI does not retain pytest's successful pass/skip breakdown in its
JSON, so this record does not invent one. The strict self-check integration test
starts at L4 and covers only L4–L6; the command above separately exercises L1–L6
using the repository's default configuration.

### September examples

| Check | Result |
|---|---|
| `pytest -q` in `examples/dosage-regular` | 59 passed |
| `pytest -q` in `examples/dosage-serenecode` | 67 passed |
| `serenecode check src --level 6 --allow-code-execution --format json` in `examples/dosage-serenecode` | Exit 0, complete, L6; 47 passed records, 0 failed, 0 skipped, 7 exempt including 4 advisories |
| AST count of icontract decorators in the SereneCode example's source | 42: 10 preconditions, 13 postconditions, 19 invariants |

The example's final L6 run was recorded at `2026-09-07T21:49:45.037184+00:00` and took
13.0s. Only `adjust_for_renal_function` passed L5;
`calculate_dose`, `check_daily_safety`, and `check_contraindications` were exempt
from symbolic analysis. Those functions did pass L3 and L4. The written renal
contracts do not specify every tier multiplier. None of these results establishes
clinical validity or exact decimal arithmetic.

### Other September validation

- `mypy src examples/dosage-serenecode/src`: passed on **63 source files**.
- Template/config/init, symbolic-classification, and Hypothesis adapter tests:
  **157 passed**.
- Final diagnostic/documentation wording corrections: **55 reporter/property
  tests passed** after the full run; verification logic was unchanged.
- Fresh wheel installation with `[mcp]`: the real L3 smoke check passed, pytest
  and pytest-cov were installed, and the wheel contained `serenecode/py.typed`.
- All three generated convention documents parsed back to their intended preset,
  including every exemption and module-health threshold.
- Checked-in example `SERENECODE.md` and `CLAUDE.md` matched their generators.
- The arithmetic teaching examples passed bounded property and boundary checks.
- Root spec validation passed with **36 requirements and 4 integration points**;
  example spec validation passed with **25 requirements**. These count valid
  references/format, not proven requirements.

The focused test command was:

```bash
.venv/bin/pytest -q tests/unit/test_templates_content.py tests/unit/test_config.py \
  tests/e2e/test_init.py tests/e2e/test_init_command.py \
  tests/unit/checker/test_symbolic.py tests/integration/test_hypothesis_adapter.py
```

The wheel check used `uv build --wheel`, a new virtual environment, installation
of that wheel with `[mcp]`, and `tests/smoke/check_installed_wheel.py`. The clean
wheel environment resolved dependencies independently of the repository lockfile.

### September environment and interpretation

Python **3.13.12**, Darwin arm64.
The JSON snapshot records installed backend versions. CI is configured to check
Python 3.10 and 3.13, but the September snapshot describes local Python 3.13 evidence only.

Historical measurements in [PROJECT_REVIEW.md](PROJECT_REVIEW.md) describe the
pre-fix checkout and remain labeled historical. Product proposals there are not
claims of implemented features. See [VERIFICATION_LEVELS.md](VERIFICATION_LEVELS.md)
for sampling bounds, configuration behavior, scope, and the meaning of completion.
