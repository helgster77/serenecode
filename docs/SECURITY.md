# Security and trust model

SereneCode is a **local developer tool**. It reads files you point it at and, when you opt in, runs code from those projects on your machine. It does not implement a sandbox.

## Trust boundaries

| Operation | What runs or changes |
|---|---|
| L1 and `tidy-tags` preview | Static analysis of project files. The preview prints a diff. |
| L2 | mypy runs in a subprocess. Project configuration can request executable plugins or a Python interpreter. |
| L3 | pytest runs in the project root with coverage, including project fixtures and plugins. |
| L4 | The process imports project modules. Hypothesis can call constructors, strategies, contracts, targets and reference functions. Declared coroutine targets use a separate worker. |
| L5 | CrossHair searches eligible targets in child processes. |
| L6 | Structural analysis of modules and integrations. A normal L6 command includes the earlier execution stages. |

**Files written by commands.** `init` creates project guides and missing spec
files. `init --yes` can replace `SERENECODE.md` and append a missing section
to `CLAUDE.md`. `tidy-tags --apply` edits eligible source files directly.
Run `tidy-tags` without `--apply` first to inspect the proposed changes. `report --output FILE` writes a report.
Choose output paths deliberately. Test runs can also create caches and other
files through the project and its dependencies.

L1–L2 do not run the execution-based stages. mypy itself can be made to run
code by two project settings: `plugins` (Python modules mypy imports) and
`python_executable` (a program mypy starts). Level 2 looks for the project's
mypy configuration the way mypy does — `mypy.ini`, `.mypy.ini`,
`pyproject.toml` with `[tool.mypy]`, `setup.cfg` with `[mypy]`, in the resolved project
root and then each ancestor up to the repository boundary — and, when the
first one found sets either option, does not start mypy without
`--allow-code-execution`. It reports a failed `<mypy>` record naming the file
and the settings instead. A user-level mypy configuration (`~/.mypy.ini`,
`~/.config/mypy/config`) is your own and is not examined. “No
`--allow-code-execution`” is still not a sandbox, and this check covers the two
settings named here, not every way a tool's configuration could matter.

**Process isolation of CrossHair.** Importing CrossHair replaces icontract's
runtime checks with no-ops for the whole process. SereneCode therefore never
imports CrossHair into its own process; the Level 5 worker is a spawned child
and is the only place it is loaded. This preserves enabled runtime contracts in the main process when a
Level 4 run precedes Level 5 or Level 6. Avoid `python -O` and
`PYTHONOPTIMIZE` when collecting contract evidence.

**Project output.** SereneCode redirects Python-level stdout to stderr while
the pipeline runs. A child launched by project code can still inherit the
original stdout file descriptor and pollute a JSON report. Keep project
imports quiet and capture output from any child processes they launch.

**Reference calculations.** Level 4 calls any registered reference in the
same interpreter as the target. Copying arguments can invoke project
methods. Both the reference and the target can change global state.
Use deterministic functions on trusted inputs.

**Generated regressions.** Reports can include concrete inputs, expected
answers and actual results. Replays can store both inputs and expected
values. Review them before sharing a report or committing a generated
test. Only the CLI option `--write-regressions DIR` saves tests.
Running a replay imports the target project and executes its code.

**Async execution.** Coroutine properties run in a worker with a 30-second
timeout per target. Discovery can still import project code in the main
process. The timeout protects the check from a stalled worker and provides
no isolation of project permissions.

**Child processes** (mypy, pytest, the async property worker, CrossHair CLI) receive a **filtered environment** (`safe_subprocess_env`): only an allowlisted set of variables from your shell is passed through, plus paths such as `PYTHONPATH`. This reduces accidental leakage of secrets to subprocesses; it is **not** a guarantee against malicious code, which still runs with your user privileges.

Setting **`SERENECODE_DEBUG=1`** prints the **names** of environment keys passed to subprocesses (not values) to stderr when `safe_subprocess_env` builds an environment.

## MCP server

- The server uses **stdio** and trusts the **MCP client** to pass sensible `project_root` and file paths. Paths are **not** restricted to a single workspace by SereneCode itself.
- **`--allow-code-execution`** enables the same execution surface as the CLI for Levels 3–6.

## Environment overrides (CLI)

| Variable | Effect |
|----------|--------|
| `SERENECODE_MAX_WORKERS` | Overrides `--workers` when set (integer, ≥ 1, capped at 32 in the pipeline). |
| `SERENECODE_COVERAGE_TIMEOUT` | Overrides `--coverage-timeout` when set (seconds, ≥ 1). |

## Exit code 11 (`ExitCode.ADVISORY`)

`serenecode check --fail-on-advisory` exits **11** when verification **passed** but **advisories** remain (including dead code, module-health warnings and weak postconditions). Use this in CI if you want a non-zero exit until advisories are triaged.

## What SereneCode does not do

- It does not isolate network access, filesystem writes, or privileged operations performed by project code.
- It does not verify that third-party tools (mypy, Hypothesis, CrossHair, vulture, pytest) are free of vulnerabilities.

For regulatory or safety-critical systems, treat SereneCode as **one layer** among reviews, tests, and process controls—not as sole assurance.
