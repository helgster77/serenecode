"""Explicit change selection includes project importers and labels every scoped verdict."""

from __future__ import annotations

import json
from pathlib import Path

from click.testing import CliRunner
import pytest

from serenecode.adapters.change_scope import _affected_files, _imports, select_changes
from serenecode.adapters.local_fs import LocalFileReader
from serenecode.cli import main
from serenecode.core.pipeline import SourceFile
from serenecode.mcp.tools import reset_state, tool_check
from serenecode.source_discovery import build_source_files


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    reset_state()
    (tmp_path / "pyproject.toml").touch()
    (tmp_path / "src/pkg").mkdir(parents=True)
    (tmp_path / "tests").mkdir()
    (tmp_path / "src/pkg/__init__.py").write_text('"""Example."""\n')
    (tmp_path / "src/pkg/helper.py").write_text(
        '"""Arithmetic."""\nimport icontract\n'
        '@icontract.require(lambda n: n >= 0, "nonnegative")\n'
        '@icontract.ensure(lambda result: result > 0, "positive")\n'
        'def inc(n: int) -> int:\n    """Implements: REQ-123"""\n    return n + 1\n'
    )
    (tmp_path / "src/pkg/caller.py").write_text('"""Consumer."""\nfrom .helper import inc\nVALUE = inc(0)\n')
    (tmp_path / "src/pkg/unrelated.py").write_text('"""Independent."""\nVALUE = 1\n')
    (tmp_path / "tests/test_helper.py").write_text(
        'from pkg.caller import VALUE\ndef test_api():\n    """Verifies: REQ-123"""\n    assert VALUE > 0\n'
    )
    (tmp_path / "tests/test_caller.py").write_text('"""More checks."""\n')
    return tmp_path


def test_cli_and_mcp_report_the_same_transitive_scope(repo: Path) -> None:
    """Verifies: REQ-077"""
    changed = "src/pkg/helper.py"
    args = ["check", str(repo / "src"), "--changed", changed, "--level", "1"]
    cli = CliRunner().invoke(main, [*args, "--format", "json"])
    assert cli.exit_code == 0, cli.output
    scope = json.loads(cli.stdout)["scope"]
    assert scope["mode"] == "selected"
    assert scope["selected_files"] == ["src/pkg/caller.py", changed]
    assert scope["affected_tests"] == ["tests/test_helper.py"]
    assert scope["references"] == ["REQ-123"]
    assert "scope is selected" in CliRunner().invoke(main, args).stdout
    mcp = tool_check(str(repo / "src"), changed_paths=[changed])
    assert mcp["passed"] and mcp["scope"] == scope
    (repo / "src/pkg/caller.py").write_text("from .helper import inc\ndef broken(n):\n    return inc(n)\n")
    assert not tool_check(str(repo / "src"), changed_paths=[changed])["passed"]


def test_unknown_dependencies_and_global_changes_widen_scope(repo: Path) -> None:
    """Verifies: REQ-077"""
    reader = LocalFileReader()
    changed = ("src/pkg/helper.py",)
    sources = build_source_files(reader.list_python_files(str(repo)), reader, str(repo))
    for items, level in [(changed, 6), (("SPEC.md",), 1), (("removed.py",), 4),
                         (("tests/test_helper.py",), 1), (("src/pkg/__init__.py",), 2)]:
        selected, scope = select_changes(sources, items, str(repo), level, reader)
        assert selected == sources and scope["mode"] == "full"
    for code in ["from abc import *", "importlib.import_module(name)", "from importlib import import_module", "def ("]:
        assert _imports(code, "pkg/other.py") is None
    (repo / "src/pkg/unrelated.py").write_text("importlib.import_module(name)")
    result = tool_check(str(repo), changed_paths=list(changed))
    assert result["scope"]["mode"] == "full"
    assert "Unresolved" in result["scope"]["reason"]
    bad = SourceFile(file_path="unknown.py", module_path="unknown.py", source="pass")
    assert _affected_files({"unknown.py": bad}, {"unknown.py"})[1] == "Ambiguous module identity"


@pytest.mark.parametrize("statement", ["from plugin import *", "__import__('plugin')", "def ("])
def test_test_only_uncertainty_keeps_all_tests_and_their_importers(repo: Path, statement: str) -> None:
    """Verifies: REQ-077"""
    (repo / "tests/test_caller.py").write_text(statement + "\n")
    (repo / "src/pkg/consumer.py").write_text("import tests.test_caller\n")
    reader = LocalFileReader()
    sources = build_source_files(reader.list_python_files(str(repo / "src")), reader, str(repo))
    selected, scope = select_changes(sources, ("src/pkg/helper.py",), str(repo), 1, reader)
    assert scope["mode"] == "selected" and "All tests included" in scope["reason"]
    assert scope["affected_tests"] == ["tests/test_caller.py", "tests/test_helper.py"]
    assert {Path(item.file_path).stem for item in selected} == {"helper", "caller", "consumer"}
    assert scope["references"] == ["REQ-123"]


def test_changed_scan_keeps_usage_and_base_classes_outside_selection(repo: Path) -> None:
    """Verifies: REQ-077"""
    path = repo / "src/pkg/unrelated.py"
    path.write_text('"""External module."""\nclass Parent:\n    def reserve(self): ...\nobj.release()\n')
    changed = "src/pkg/caller.py"
    (repo / changed).write_text(
        '"""Consumer."""\nfrom .unrelated import Parent\n'
        'class Child(Parent):\n    def reserve(self): ...\n    def release(self): ...\n'
        '    def stale(self): ...\n'
    )

    def warnings(files: list[str] | None) -> set[str]:
        report = tool_check(str(repo / "src"), changed_paths=files)
        if files:
            assert report["scope"]["selected_files"] == [changed]
        return {f["function"] for f in report["findings"] if f["file"].endswith(changed)
                and f["finding_type"] == "dead_code"}

    assert warnings([changed]) == warnings(None) == {"Child", "stale"}
    path.write_text(path.read_text().replace("release", "refresh"))
    assert warnings([changed]) == warnings(None) == {"Child", "stale", "release"}
    path.write_text(path.read_text().replace("reserve", "unknown"))
    assert warnings([changed]) == warnings(None) == {"Child", "stale", "release", "reserve"}
