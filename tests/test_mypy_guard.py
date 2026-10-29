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

from mypy_guard import (ROOT, TOOL_FILES, added_records, checked_files, command_for, compare, diagnostic_rows,
                        inventory, load_baseline, report, source_groups, suppression_rows, tool_diagnostics,
                        write_run)


def run_fixture(path: Path, source: str) -> tuple[int, list[dict[str, object]]]:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(source, encoding="utf-8")
    result = subprocess.run([sys.executable, "-m", "mypy", "--config-file", str(ROOT / "pyproject.toml"),
        "--output=json", "--no-color-output", "--no-incremental", str(path)], cwd=ROOT,
        capture_output=True, text=True, encoding="utf-8", timeout=60)
    rows = [json.loads(line) for line in result.stdout.splitlines() if line.strip()]
    return result.returncode, rows


def test_full_baseline_runs_and_reports_in_both_languages() -> None:
    current, metadata = inventory()
    baseline = cast(dict[str, object], load_baseline())
    approved = cast(dict[str, list[dict[str, object]]], baseline["diagnostics"])
    errors = {key: compare(current[key], approved[key]) for key in current}
    old_metadata = cast(dict[str, object], baseline["metadata"])
    old = old_metadata["suppressions"]
    ignores = ["new"] * added_records(cast(list[dict[str, object]], metadata["suppressions"]),
                                        cast(list[dict[str, object]], old))
    changed_coverage = any(metadata[key] != old_metadata[key]
                           for key in ("modules_checked", "source_files_checked"))
    with redirect_stdout(StringIO()) as output:
        assert report(current, errors, ignores, changed_coverage, "ru") == 0
    assert "Полная проверка mypy" in output.getvalue()
    with redirect_stdout(StringIO()) as output:
        assert report(current, errors, ignores, changed_coverage, "en") == 0
    assert "Full mypy check passed" in output.getvalue()


def test_source_groups_cover_each_root_and_keep_tooling_separate() -> None:
    groups = source_groups()
    assert set(groups) == {"full", "tools"}
    assert all(any(path.relative_to(ROOT).as_posix().startswith(f"{root}/") for path in groups["full"])
               for root in ("src/componentpress", "tests", "packaging", "examples"))
    assert {path.name for path in groups["full"] if "execution" in path.parts} >= {"thread_runner.py", "signals.py"}
    assert "mypy_guard.py" in {path.name for path in groups["tools"]}
    assert "test_mypy_guard.py" in {path.name for path in groups["tools"]}


def test_checker_functions_follow_the_architecture_length_limit() -> None:
    source = (ROOT / "tests/support/mypy_guard.py").read_text(encoding="utf-8")
    functions = [node for node in ast.walk(ast.parse(source)) if isinstance(node, ast.FunctionDef)]
    assert not [node.name for node in functions
                if cast(int, node.end_lineno) - cast(int, node.lineno) + 1 > 20]


def test_new_files_in_all_roots_join_the_inventory(tmp_path: Path) -> None:
    roots = ("src/componentpress", "tests", "packaging", "examples")
    for name in roots:
        folder = tmp_path / name
        folder.mkdir(parents=True)
        (folder / "future.py").write_text("VALUE = 1\n", encoding="utf-8")
    for name in TOOL_FILES:
        path = tmp_path / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("VALUE = 1\n", encoding="utf-8")
    groups = source_groups(tmp_path)
    expected = {f"{name}/future.py" for name in roots} | set(TOOL_FILES)
    assert {path.relative_to(tmp_path).as_posix() for path in groups["full"]} == expected


def test_missing_or_empty_root_blocks_the_inventory(tmp_path: Path) -> None:
    for name in ("src/componentpress", "tests", "packaging", "examples"):
        (tmp_path / name).mkdir(parents=True)
    (tmp_path / "packaging/future.py").write_text("VALUE = 1\n", encoding="utf-8")
    try:
        source_groups(tmp_path)
    except ValueError as exc:
        assert "empty" in str(exc)
    else:
        raise AssertionError("empty source roots were accepted")
    try:
        source_groups(tmp_path / "missing")
    except ValueError as exc:
        assert "invalid" in str(exc)
    else:
        raise AssertionError("missing source roots were accepted")


def test_current_reports_do_not_replace_historical_stage26(tmp_path: Path) -> None:
    reports = tmp_path / "tests/analyzers/mypy"
    reports.mkdir(parents=True)
    for suffix in ("output.json", "stderr.txt", "any-exprs.txt", "types-of-anys.txt"):
        (reports / f"stage26-full-{suffix}").write_text("historical", encoding="utf-8")
    cache = tmp_path / ".mypy_cache/stage27-full-any"
    cache.mkdir(parents=True)
    for name in ("any-exprs.txt", "types-of-anys.txt"):
        (cache / name).write_text(name, encoding="utf-8")
    result = subprocess.CompletedProcess([], 0, "{}\n", "LOG:  Parsing tests/sample.py (3.14)\n")

    write_run("full", result, tmp_path, "stage27")

    assert all((reports / f"stage26-full-{suffix}").read_text(encoding="utf-8") == "historical"
               for suffix in ("output.json", "stderr.txt", "any-exprs.txt", "types-of-anys.txt"))
    assert (reports / "stage27-full-output.json").read_text(encoding="utf-8") == "{}\n"
    (tmp_path / "tests/sample.py").parent.mkdir(parents=True, exist_ok=True)
    (tmp_path / "tests/sample.py").write_text("VALUE = 1\n", encoding="utf-8")
    assert [path.relative_to(tmp_path).as_posix() for path in checked_files(tmp_path, {"full": []})] == [
        "tests/sample.py"]
    command = command_for("mypy", [], "full", tmp_path)
    assert ".mypy_cache/stage27-full-any" in command


def test_source_bodies_in_each_root_are_type_checked(tmp_path: Path) -> None:
    for name in ("src/componentpress", "tests", "packaging", "examples"):
        code, rows = run_fixture(tmp_path / name / "sample.py", "def run():\n    return 1 + 'bad'\n")
        assert code == 1 and "operator" in {row["code"] for row in rows}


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
    assert diagnostic_rows("", 0, tmp_path) == []


def test_full_graph_tool_diagnostics_block_bootstrap() -> None:
    row: dict[str, object] = {"path": TOOL_FILES[0], "code": "operator"}
    assert tool_diagnostics([row]) == [row]


def test_ratchet_detects_replacement_repeats_and_stale_diagnostics() -> None:
    old: list[dict[str, object]] = [{"code": "assignment", "path": "a.py", "scope": "f", "context": "x",
        "message": "old", "severity": "error"}]
    new: list[dict[str, object]] = [dict(old[0], message="new"), old[0]]
    assert compare(new, old) == ["new"]
    assert compare([dict(old[0], message="new")], old) == ["new", "stale"]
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
