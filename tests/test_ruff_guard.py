from __future__ import annotations

import ast
import json
from pathlib import Path
import subprocess
import sys
from types import SimpleNamespace

import pytest

from refactoring_guard import Inventory
from ruff_guard import ROOT, ROOTS, VERSION, check, command_for, compare, diagnostic_rows, identity, source_files, syntax_context, syntax_contexts, validate_coverage


def diagnostic(path: Path, line: int) -> dict:
    return {"filename": str(path), "code": "F821", "message": "undefined name", "location": {"row": line}}


def test_violation_identity_includes_expression_and_branch(tmp_path):
    source = tmp_path / "example.py"
    source.write_text("def run(flag):\n    if flag:\n        missing()\n    else:\n        missing()\n", encoding="utf-8")
    first, second = identity(diagnostic(source, 3), tmp_path), identity(diagnostic(source, 5), tmp_path)
    assert first["path"] == second["path"] and first["scope"] == second["scope"]
    assert first["context"] != second["context"]


def test_batched_syntax_contexts_match_single_line_results():
    tree = ast.parse("def run(value):\n    if value:\n        try:\n            return 1\n        except ValueError:\n            return 2\n    return 3\n")
    lines = set(range(1, 8))
    assert syntax_contexts(tree, lines) == {line: syntax_context(tree, line) for line in lines}


@pytest.mark.parametrize("handler", ["except ValueError:", "except* ValueError:"])
def test_except_diagnostic_identity_is_stable(handler, tmp_path):
    source = tmp_path / "example.py"
    source.write_text(f"def run():\n    try:\n        pass\n    {handler}\n        missing()\n", encoding="utf-8")
    result = subprocess.run(command_for(str(ruff_executable()), [source]), cwd=tmp_path, capture_output=True,
                            text=True, encoding="utf-8", check=False)
    assert result.returncode == 1
    first = diagnostic_rows(result.stdout, result.returncode, tmp_path, [source])
    assert "handler:" in first[0]["context"]
    source.write_text("\n" + source.read_text(encoding="utf-8"), encoding="utf-8")
    result = subprocess.run(command_for(str(ruff_executable()), [source]), cwd=tmp_path, capture_output=True,
                            text=True, encoding="utf-8", check=False)
    second = diagnostic_rows(result.stdout, result.returncode, tmp_path, [source])
    assert compare(second, first) == []


def test_blank_lines_do_not_change_violation_identity(tmp_path):
    source = tmp_path / "example.py"
    source.write_text("def run():\n    missing()\n", encoding="utf-8")
    original = identity(diagnostic(source, 2), tmp_path)
    source.write_text("def run():\n\n    missing()\n", encoding="utf-8")
    assert compare([identity(diagnostic(source, 3), tmp_path)], [original]) == []


def test_violation_moved_between_try_sections_is_new_debt(tmp_path):
    source = tmp_path / "example.py"
    source.write_text("def run():\n    try:\n        missing()\n    finally:\n        missing()\n", encoding="utf-8")
    body, final = identity(diagnostic(source, 3), tmp_path), identity(diagnostic(source, 5), tmp_path)
    assert body["scope"] == final["scope"] and body["context"] != final["context"]


def test_ratchet_rejects_replacement_repeats_and_stale_entries():
    approved = [{"rule": "F821", "path": "a.py", "scope": "run", "context": "try/body", "message": "undefined"}]
    assert compare(approved, approved) == []
    assert compare([{**approved[0], "context": "try/handler"}], approved) == ["new", "stale"]
    assert compare([{**approved[0], "path": "b.py"}], approved) == ["new", "stale"]
    assert compare(approved * 2, approved) == ["new"]
    assert compare([], approved) == ["stale"]


@pytest.mark.parametrize("raw,code", [("{", 1), ("[]", 1), ("[]", 2), ('[{"code":"F401"}]', 1)])
def test_report_parser_fails_closed(raw, code):
    with pytest.raises((ValueError, KeyError, TypeError, json.JSONDecodeError)):
        diagnostic_rows(raw, code)


def test_full_baseline_runs_and_reports_in_both_languages(capsys):
    assert check(SimpleNamespace(bootstrap=False, language="ru")) == 0
    assert "Полная проверка Ruff" in capsys.readouterr().out
    assert check(SimpleNamespace(bootstrap=False, language="en")) == 0
    assert "Ruff check passed" in capsys.readouterr().out


def test_guard_functions_follow_the_architecture_length_limit():
    path = ROOT / "tests/support/ruff_guard.py"
    functions = Inventory(path.relative_to(ROOT).as_posix(), ast.parse(path.read_text(encoding="utf-8"))).functions
    assert not [function for function in functions if function["length"] > 20]


def test_guard_import_has_no_side_effects(tmp_path):
    from test_refactoring_guards import _probe

    assert _probe(["ruff_guard"], tmp_path, ROOT / "src") == []


def test_checker_code_stays_clean_under_the_full_profile():
    files = [ROOT / "tests/support/ruff_guard.py", Path(__file__).resolve()]
    result = subprocess.run(command_for(str(ruff_executable()), files), cwd=ROOT, capture_output=True,
                            text=True, encoding="utf-8", check=False)
    assert result.returncode == 0, result.stdout + result.stderr


def test_source_discovery_covers_all_roots_and_new_files(tmp_path):
    for folder in ROOTS:
        path = tmp_path / folder / "new.py"
        path.parent.mkdir(parents=True)
        path.write_text("pass\n", encoding="utf-8")
    files = source_files(tmp_path)
    assert len(files) == len(ROOTS)
    assert {folder for folder in ROOTS if any(path.is_relative_to(tmp_path / folder) for path in files)} == set(ROOTS)


@pytest.mark.parametrize("empty_root", ROOTS)
def test_empty_source_root_blocks_the_inventory(empty_root, tmp_path):
    for folder in ROOTS:
        path = tmp_path / folder
        path.mkdir(parents=True)
        if folder != empty_root:
            (path / "source.py").write_text("pass\n", encoding="utf-8")
    with pytest.raises(ValueError, match="missing or empty"):
        source_files(tmp_path)


def test_full_file_discovery_matches_ruff():
    files = source_files()
    executable = str(ruff_executable())
    assert len(files) == 205
    validate_coverage(executable, files)


def test_isolated_command_cannot_inherit_suppressions():
    command = command_for("ruff", [ROOT / "tests/test_ruff_guard.py"])
    assert "--isolated" in command and "--ignore-noqa" in command and "--select" in command


def test_changed_ruff_version_or_configuration_blocks_baseline(tmp_path):
    from ruff_guard import load_baseline

    baseline = tmp_path / "tests/analyzers/ruff/extended-baseline.json"
    baseline.parent.mkdir(parents=True)
    (tmp_path / "pyproject.toml").write_text("changed = true", encoding="utf-8")
    baseline.write_text(json.dumps({"version": VERSION, "config_sha256": "old"}), encoding="utf-8")
    with pytest.raises(ValueError, match="version or configuration"):
        load_baseline(tmp_path)


def test_wrong_or_missing_ruff_binary_is_a_hard_failure(monkeypatch):
    import ruff_guard

    monkeypatch.setattr(ruff_guard, "ruff_executable", lambda: "missing-ruff")
    monkeypatch.setattr(ruff_guard, "run", lambda *_args: SimpleNamespace(returncode=127, stdout="", stderr="missing"))
    with pytest.raises(ValueError, match="missing or its version"):
        check(SimpleNamespace(bootstrap=False, language="en"))


def test_analyzer_timeout_is_a_hard_failure(monkeypatch):
    import ruff_guard
    from subprocess import TimeoutExpired

    monkeypatch.setattr(ruff_guard, "run", lambda *_args: (_ for _ in ()).throw(TimeoutExpired("ruff", 60)))
    with pytest.raises(TimeoutExpired):
        check(SimpleNamespace(bootstrap=False, language="en"))


def test_noqa_cannot_hide_a_diagnostic_in_a_new_file(tmp_path):
    source = tmp_path / "hidden.py"
    source.write_text("import os  # noqa: F401\n", encoding="utf-8")
    result = subprocess.run(command_for(str(ruff_executable()), [source]), cwd=ROOT, capture_output=True,
                            text=True, encoding="utf-8", check=False)
    assert result.returncode == 1 and json.loads(result.stdout)[0]["code"] == "F401"


def ruff_executable() -> Path:
    return Path(sys.executable).with_name("ruff.exe" if sys.platform == "win32" else "ruff")
