"""Duplicated module references can be renamed without losing symbol references."""

from pathlib import Path

from click.testing import CliRunner
import pytest

from serenecode.adapters.tag_cleanup import rename_duplicate_tags, tidy_file
from serenecode.cli import main

INDEX = '''# notice
"""List of work.
Implements: REQ-001, INT-002
Implements: REQ-003, REQ-004
"""
def compute():
    """Implements: REQ-001, INT-002, REQ-003"""
    return 1
'''


def test_preview_and_explicit_cleanup_preserve_partial_headings(tmp_path: Path) -> None:
    """Verifies: REQ-082"""
    file = tmp_path / "example.py"
    original = INDEX.replace("\n", "\r\n").encode()
    file.write_bytes(original)
    file.chmod(0o750)
    preview = CliRunner().invoke(main, ["tidy-tags", str(tmp_path)])
    assert preview.exit_code == 0 and "+Implementation index: REQ-001, INT-002" in preview.output
    assert file.read_bytes() == original
    result = CliRunner().invoke(main, ["tidy-tags", str(tmp_path), "--apply"])
    assert result.exit_code == 0 and "1 files updated" in result.output
    assert file.read_bytes() == original.replace(b"Implements:", b"Implementation index:", 1)
    assert file.stat().st_mode & 0o777 == 0o750
    assert not tidy_file(file, True)


@pytest.mark.parametrize("source", [
    '"""Implements: REQ-010"""', '"""none"""', 'def bad(',
    '# Implements: REQ-001\npass', 'def f():\n    """Implements: REQ-001"""',
    INDEX.replace("Implements: REQ-001, INT-002", "Implements: REQ-001, INT-002, unknown", 1),
    INDEX.replace("Implements: REQ-001, INT-002", r"Implements:\x20REQ-001, INT-002", 1),
])
def test_unrecognized_docstrings_are_unchanged(source: str) -> None:
    assert rename_duplicate_tags(source) == source


def test_test_index_cleanup_and_link_safety(tmp_path: Path) -> None:
    file = tmp_path / "test_values.py"
    file.write_text(INDEX.replace("Implements:", "Verifies:"))
    link = tmp_path / "link.py"
    link.symlink_to(file)
    assert not tidy_file(link, True)
    assert "Test index:" in tidy_file(file, True)
    file.write_bytes(b"\xff")
    assert not tidy_file(file, True)
    file.write_bytes(b"one\r\ntwo\n")
    assert not tidy_file(file, True)


def test_cli_ignores_clean_files_and_reports_io_failures(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    file = tmp_path / "example.py"
    file.write_text('"""Already clean."""\n')
    result = CliRunner().invoke(main, ["tidy-tags", str(tmp_path)])
    assert result.exit_code == 0 and "0 files" in result.output

    def changed(*args: object) -> str:
        raise OSError("changed during cleanup")

    monkeypatch.setattr("serenecode.adapters.tag_cleanup.tidy_file", changed)
    result = CliRunner().invoke(main, ["tidy-tags", str(tmp_path), "--apply"])
    assert result.exit_code != 0 and "changed during cleanup" in result.output
