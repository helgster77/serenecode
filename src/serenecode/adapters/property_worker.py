"""Run coroutine properties in an independent interpreter with a hard wall-clock limit."""

from __future__ import annotations

import json
import subprocess
import sys
import tempfile
from dataclasses import asdict
from pathlib import Path

import icontract

from serenecode.adapters import safe_subprocess_env
from serenecode.ports.property_tester import PropertyFinding


@icontract.require(lambda examples, timeout: examples > 0 and timeout > 0, "worker budgets are positive")
@icontract.ensure(lambda result, name: result.function_name == name, "the worker must report the requested target")
def run_async_property(
    module: str, name: str, search_paths: tuple[str, ...], examples: int, timeout: float = 30,
) -> PropertyFinding:
    """A separate file keeps project prints and child-process output off the result channel."""
    with tempfile.TemporaryDirectory() as directory:
        output = Path(directory, "finding.json")
        try:
            proc = subprocess.run(
                [sys.executable, "-I", "-m", __name__, str(output)],
                input=json.dumps([module, name, search_paths, examples]),
                text=True, capture_output=True, timeout=timeout, env=safe_subprocess_env(),
            )
            if proc.returncode == 0 and output.is_file():
                return PropertyFinding(**json.loads(output.read_text(encoding="utf-8")))
            reason = f"worker exited {proc.returncode} without a result. {proc.stderr[-500:]}"
        except subprocess.TimeoutExpired:
            reason = f"worker timed out after {timeout:g} seconds"
        return PropertyFinding(name, module, True, "skipped", f"Cannot verify '{name}'. Async {reason}")


@icontract.ensure(lambda: Path(sys.argv[1]).is_file(), "a successful worker writes a result")
def _main() -> None:
    """Resolve and run one target inside the trusted-code worker."""
    from serenecode.adapters.hypothesis_adapter import HypothesisPropertyTester
    from serenecode.adapters.module_loader import _temporary_sys_path, load_python_module

    module, name, paths, examples = json.load(sys.stdin)
    tester = HypothesisPropertyTester(allow_code_execution=True)
    with _temporary_sys_path(tuple(paths)):
        loaded = load_python_module(module, tuple(paths))
        parent, _, leaf = name.rpartition(".")
        func = getattr(getattr(loaded, parent) if parent else loaded, leaf)
        result = tester._test_single_function(name, func, module, examples)
    Path(sys.argv[1]).write_text(json.dumps(asdict(result)), encoding="utf-8")


if __name__ == "__main__":
    _main()
