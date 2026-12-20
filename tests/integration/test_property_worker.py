"""The async worker never awards a pass for an absent result."""

from __future__ import annotations

import asyncio
import io
import json
from pathlib import Path
import sys

import pytest

from serenecode.adapters.hypothesis_adapter import HypothesisPropertyTester
from serenecode.adapters.property_worker import _main, run_async_property


def test_worker_reports_zero_argument_failure(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Verifies: REQ-072"""
    (tmp_path / "async_ops.py").write_text(
        "import icontract\n@icontract.ensure(lambda result: result >= 0)\n"
        "async def bad() -> int:\n    return -1\n"
    )
    path = tmp_path / "result.json"
    monkeypatch.setattr(sys, "argv", ["worker", str(path)])
    monkeypatch.setattr(sys, "stdin", io.StringIO(json.dumps(["async_ops", "bad", [str(tmp_path)], 3])))
    _main()
    report = json.loads(path.read_text())
    assert report["finding_type"] == "postcondition_violated"
    assert "asyncio.run(target())" in report["regression_test"]

    async def running_loop() -> None:
        tester = HypothesisPropertyTester(allow_code_execution=True)
        item, = tester.test_module("async_ops", search_paths=(str(tmp_path),))
        assert item.finding_type == "postcondition_violated" and not item.passed

    asyncio.run(running_loop())


def test_timeout_or_lost_worker_withholds_credit(tmp_path: Path) -> None:
    """Verifies: REQ-072"""
    (tmp_path / "hang.py").write_text("async def wait():\n    while True: pass\n")
    timed = run_async_property("hang", "wait", (str(tmp_path),), 1, timeout=0.5)
    assert timed.finding_type == "skipped" and "timed out" in timed.message
    missing = run_async_property("not_a_real_worker_module", "unknown", (), 1)
    assert missing.finding_type == "skipped" and "without a result" in missing.message
