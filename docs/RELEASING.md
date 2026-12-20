# Preparing a SereneCode release

Use a trusted checkout. The full test and verification runs execute project
code. Review the [trust model](SECURITY.md) before running them.

## Check the release inputs

1. Compare the proposed version with the repository tags and the package
   index. Change `project.version` in `pyproject.toml` and run `uv lock`.
   Check the lockfile diff for unintended dependency changes.
2. Update [the changelog](../CHANGELOG.md) with upgrade instructions, especially
   new failures, exclusions, exit codes and wire format changes. Keep the
   entry marked unreleased until its release date is confirmed.
3. Match the [agent skill](../skills/serenecode/SKILL.md), CLI help, README
   and generated project conventions to the candidate. Regenerate the
   bundled project's Strict guides in a temporary directory using
   `serenecode init --level strict --spec existing --no-mcp` and review
   the differences. Preserve the example's existing specification.
4. Check `git status --short`, including new files. Confirm the intended
   release revision includes every source module, fixture and guide.

## Verify the candidate

Use both Python versions in [CI](../.github/workflows/ci.yml). For each,
start with a separate environment. The following example uses Python 3.13.

```bash
uv sync --locked --python 3.13 --extra dev --extra mcp
uv run --no-sync serenecode spec SPEC.md
uv run --no-sync mypy src examples/dosage-serenecode/src
uv run --no-sync serenecode check src --level 2
uv run --no-sync pytest -q
uv run --no-sync serenecode check examples/dosage-serenecode/src --level 2 --project-root examples/dosage-serenecode
```

Run the full gate on Python 3.13. Its coverage stage runs the repository
suite again. The Strict integration test inside that suite starts at L4.
The outer CLI command starts at L1 with the repository's default preset.
Both repository checks allow additional symbolic search time for hosted runners.

```bash
uv run --no-sync serenecode check src --level 6 --allow-code-execution --coverage-timeout 1200 \
  --per-condition-timeout 60 --per-path-timeout 20 --module-timeout 600 --format json
```

Inspect the verdict, achieved level, failures, skips, advisories and
excluded targets. Update the [verification record](VERIFICATION_STATUS.md)
with the revision, environment, commands and results. Keep historical
measurements tied to their original revisions.

## Build and test distribution files

Build in a fresh directory so an older wheel cannot enter the candidate
set. From the repository root, use the following commands on macOS or Linux.

```bash
out="$(mktemp -d)"
uv build --out-dir "$out/dist"
uv run --no-sync twine check --strict "$out"/dist/*
uv run --no-sync python tests/smoke/check_release_files.py "$out/dist"
for version in 3.10 3.13; do
    uv venv --python "$version" "$out/smoke-$version"
    interpreter="$out/smoke-$version/bin/python"
    for wheel in "$out"/dist/*.whl; do
        uv pip install --python "$interpreter" "${wheel}[mcp]"
    done
    uv pip check --python "$interpreter"
    "$interpreter" tests/smoke/check_installed_wheel.py
done
```

Keep upload credentials outside the checkout. The build selects release
paths explicitly. The smoke check scans both archives for private filenames,
PyPI and GitHub token patterns and private key headers. It runs offline
and reports no matched values. Review any findings before proceeding and
check for project-specific secrets that the patterns could miss.

Inspect the wheel and source archive. Check package metadata, licenses,
the typing marker and file lists. Build a second wheel from the source
archive and compare its installed files with the original wheel. Try the
[README example](../README.md#try-a-failing-example) with the installed CLI
from an empty directory. Record checksums of the exact candidate files.

## Before publication

Review remote CI for the intended commit and confirm the version and
release date. Rebuild and verify from the final revision if any files
changed. Keep the package index, tag and release notes aligned. A local
build does not publish a release.
