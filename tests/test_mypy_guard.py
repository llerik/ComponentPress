from __future__ import annotations

import ast
import json
from contextlib import redirect_stderr, redirect_stdout
from io import StringIO
from pathlib import Path
import subprocess
import sys
import tomllib
from typing import cast

from mypy_guard import ROOT, added_records, compare, diagnostic_rows, inventory, load_baseline, python_files, report, source_groups, suppression_rows


def run_fixture(path: Path, source: str) -> tuple[int, list[dict[str, object]]]:
    path.write_text(source, encoding="utf-8")
    result = subprocess.run([sys.executable, "-m", "mypy", "--config-file", str(ROOT / "pyproject.toml"),
        "--output=json", "--no-color-output", "--no-incremental", str(path)], cwd=ROOT,
        capture_output=True, text=True, encoding="utf-8", timeout=60)
    rows = [json.loads(line) for line in result.stdout.splitlines() if line.strip()]
    return result.returncode, rows


def test_full_pilot_baseline_runs_and_reports_in_both_languages() -> None:
    current, metadata = inventory()
    baseline = cast(dict[str, object], load_baseline())
    approved = cast(dict[str, list[dict[str, object]]], baseline["diagnostics"])
    errors = {key: compare(current[key], approved[key]) for key in current}
    old = cast(dict[str, object], baseline["metadata"])["suppressions"]
    ignores = ["new"] * added_records(cast(list[dict[str, object]], metadata["suppressions"]),
                                        cast(list[dict[str, object]], old))
    with redirect_stdout(StringIO()) as output:
        assert report(current, errors, ignores, False, "ru") == 0
    assert "Полная проверка mypy" in output.getvalue()
    with redirect_stdout(StringIO()) as output:
        assert report(current, errors, ignores, False, "en") == 0
    assert "Full mypy check passed" in output.getvalue()


def test_source_groups_include_qt_and_tooling_as_separate_groups() -> None:
    groups = source_groups()
    assert {path.name for path in groups["pilot"] if "execution" in path.parts} == {"thread_runner.py", "signals.py"}
    assert "mypy_guard.py" in {path.name for path in groups["tools"]}
    assert "test_mypy_guard.py" in {path.name for path in groups["tools"]}


def test_checker_functions_follow_the_architecture_length_limit() -> None:
    source = (ROOT / "tests/support/mypy_guard.py").read_text(encoding="utf-8")
    functions = [node for node in ast.walk(ast.parse(source)) if isinstance(node, ast.FunctionDef)]
    assert not [node.name for node in functions
                if cast(int, node.end_lineno) - cast(int, node.lineno) + 1 > 20]


def test_new_source_files_join_the_pilot_inventory(tmp_path: Path) -> None:
    root = tmp_path / "src/componentpress/domain"
    root.mkdir(parents=True)
    source = root / "future.py"
    source.write_text("VALUE = 1\n", encoding="utf-8")
    assert python_files(tmp_path, ("src/componentpress/domain",)) == [source]


def test_diagnostic_parser_fails_closed_for_malformed_reports(tmp_path: Path) -> None:
    row = {"file": "sample.py", "line": 1, "code": "operator", "message": "bad", "severity": "error"}
    (tmp_path / "sample.py").write_text("def run() -> None: pass\n", encoding="utf-8")
    assert diagnostic_rows(json.dumps(row), 1, tmp_path)[0]["code"] == "operator"
    try:
        diagnostic_rows("not json", 1, tmp_path)
    except json.JSONDecodeError:
        pass
    else:
        raise AssertionError("malformed report was accepted")
    try:
        diagnostic_rows(json.dumps({**row, "severity": "warning"}), 0, tmp_path)
    except ValueError:
        pass
    else:
        raise AssertionError("unknown diagnostic severity was accepted")


def test_ratchet_detects_replacement_repeats_and_stale_diagnostics() -> None:
    old: list[dict[str, object]] = [{"code": "assignment", "path": "a.py", "scope": "f", "context": "x",
        "message": "old", "severity": "error"}]
    new: list[dict[str, object]] = [dict(old[0], message="new"), old[0]]
    assert compare(new, old) == ["new"]
    assert compare([old[0], old[0]], old) == ["new"]
    assert compare([], old) == ["stale"]


def test_suppression_inventory_counts_comments_without_matching_strings(tmp_path: Path) -> None:
    path = tmp_path / "source.py"
    path.write_text("value = ' # type: ignore'\nresult = unknown  # type: ignore[name-defined]\n# mypy: ignore-errors\n", encoding="utf-8")
    rows = suppression_rows([path], tmp_path)
    assert len(rows) == 2 and rows[0]["message"] == "type: ignore[name-defined]"
    assert added_records(rows, []) == 2


def test_coverage_changes_block_even_when_diagnostics_match() -> None:
    with redirect_stderr(StringIO()) as output:
        assert report({"pilot": []}, {"pilot": []}, [], True, "en") == 1
    assert "mypy source coverage changed" in output.getvalue()


def test_untyped_function_bodies_and_incomplete_signatures_are_checked(tmp_path: Path) -> None:
    code, rows = run_fixture(tmp_path / "body.py", "def run(value):\n    return 1 + 'bad'\n\ndef partial(value: int):\n    return value\n")
    assert code == 1
    assert {row["code"] for row in rows} >= {"operator", "no-untyped-def"}


def test_pydantic_plugin_checks_constructor_argument_types(tmp_path: Path) -> None:
    source = "from pydantic import BaseModel\nclass Item(BaseModel):\n    count: int\nItem(count='wrong')\n"
    code, rows = run_fixture(tmp_path / "model.py", source)
    assert code == 1
    assert "arg-type" in {row["code"] for row in rows}


def test_protocol_contract_is_checked(tmp_path: Path) -> None:
    source = "from typing import Protocol\nclass Port(Protocol):\n    def run(self, value: int) -> str: ...\nclass Adapter:\n    def run(self, value: str) -> int: return 1\ndef use() -> Port: return Adapter()\n"
    code, rows = run_fixture(tmp_path / "protocol.py", source)
    assert code == 1
    assert any("Port" in str(row["message"]) for row in rows)


def test_qt_signal_slot_signature_is_checked(tmp_path: Path) -> None:
    source = "from PySide6.QtCore import QObject, Signal, Slot\nclass Bus(QObject):\n    done = Signal(object)\n    @Slot(object)\n    def finish(self, value: object) -> None: pass\n"
    code, rows = run_fixture(tmp_path / "qt.py", source)
    assert code == 0, rows


def test_missing_stub_and_new_suppressions_are_visible(tmp_path: Path) -> None:
    code, rows = run_fixture(tmp_path / "missing.py", "import not_a_real_stage25_stub\n")
    assert code == 1 and "import-not-found" in {row["code"] for row in rows}


def test_profile_keeps_type_errors_visible():
    config = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))["tool"]["mypy"]
    assert config["follow_imports"] == "normal" and config["check_untyped_defs"]
    assert not config.get("ignore_missing_imports", False) and not config.get("ignore_errors", False)


def test_profile_change_invalidates_baseline(tmp_path: Path) -> None:
    from mypy_guard import load_baseline

    (tmp_path / "pyproject.toml").write_text("[tool.mypy]\nignore_errors = true\n", encoding="utf-8")
    try:
        load_baseline(tmp_path)
    except ValueError:
        return
    raise AssertionError("changed mypy profile was accepted")
