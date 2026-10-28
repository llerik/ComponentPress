"""Run the fixed Ruff profile and reject diagnostic inventory changes."""

from __future__ import annotations

import ast
from collections import Counter
import hashlib
import os
import json
from pathlib import Path
import shutil
import subprocess
import sys
from types import SimpleNamespace
from typing import cast

ROOT = Path(__file__).resolve().parents[2]
VERSION = "0.16.8"
PILOT = ("src/componentpress/domain", "src/componentpress/application")
ROOTS = ("src/componentpress", "tests", "packaging", "examples")
BASELINE = ROOT / "tests/analyzers/ruff/extended-baseline.json"
INITIAL = ROOT / "tests/analyzers/ruff/full-stage24-initial.json"
INITIAL_METADATA = ROOT / "tests/analyzers/ruff/full-stage24-initial-metadata.json"


def source_files(root: Path = ROOT, folders: tuple[str, ...] = ROOTS) -> list[Path]:
    roots = [root / folder for folder in folders]
    groups = [[path for path in folder.rglob("*.py")] for folder in roots if folder.is_dir()]
    if len(groups) != len(roots) or any(not group for group in groups):
        raise ValueError("Ruff source roots are missing or empty")
    return sorted(path for group in groups for path in group)


def localized(key: str, **values: str) -> str:
    from componentpress.i18n import tr

    return tr(key, **values)


def run(command: list[str], root: Path = ROOT) -> subprocess.CompletedProcess[str]:
    return subprocess.run(command, cwd=root, capture_output=True, text=True, encoding="utf-8", timeout=60)


def command_for(executable: str, files: list[Path], root: Path = ROOT) -> list[str]:
    return [executable, "check", "--isolated", "--target-version", "py314",
            "--select", "E4,E7,E9,F", "--ignore-noqa", "--no-respect-gitignore", "--no-force-exclude",
            "--no-cache", "--output-format", "json", *map(str, files)]


def diagnostic_rows(raw: str, result_code: int, root: Path = ROOT, files: list[Path] | None = None) -> list[dict]:
    records = json.loads(raw)
    if not isinstance(records, list) or result_code != (1 if records else 0):
        raise ValueError("Ruff report and exit code disagree")
    if any(not isinstance(row, dict) or not all(key in row for key in ("filename", "code", "message", "location"))
           for row in records):
        raise ValueError("Ruff report has an invalid diagnostic")
    rows = [identity(row, root) for row in records]
    allowed = {p.relative_to(root).as_posix() for p in files if files is not None} if files is not None else {
        p.relative_to(root).as_posix() for p in source_files(root)}
    if any(row["path"] not in allowed for row in rows):
        raise ValueError("Ruff report contains a file outside the declared source roots")
    return rows


def identity(row: dict, root: Path = ROOT) -> dict:
    path = Path(row["filename"]).resolve()
    relative = path.relative_to(root.resolve()).as_posix()
    source = path.read_text(encoding="utf-8")
    try:
        tree = ast.parse(source)
    except SyntaxError:
        return {"rule": row["code"], "path": relative, "context": source.splitlines()[row["location"]["row"] - 1].strip(),
                "scope": "", "message": row["message"], "line": row["location"]["row"]}
    scope, context = syntax_context(tree, row["location"]["row"])
    return {"rule": row["code"], "path": relative, "scope": scope, "context": context,
            "message": row["message"], "line": row["location"]["row"]}


def syntax_context(tree: ast.AST, line: int) -> tuple[str, str]:
    return syntax_contexts(tree, {line})[line]


def syntax_contexts(tree: ast.AST, lines: set[int]) -> dict[int, tuple[str, str]]:
    parents = {child: parent for parent in ast.walk(tree) for child in ast.iter_child_nodes(parent)}
    statements: dict[int, list[ast.stmt]] = {}
    for item in (node for node in ast.walk(tree) if isinstance(node, ast.stmt)):
        for current in range(cast(int, item.lineno), cast(int, item.end_lineno) + 1):
            if current in lines:
                statements.setdefault(current, []).append(item)
    result = {}
    for line in lines:
        candidates = statements.get(line, [])
        statement = min(candidates, key=lambda node: cast(int, node.end_lineno) - cast(int, node.lineno)) if candidates else tree
        result[line] = statement_context(statement, parents)
    return result


def statement_context(statement: ast.AST, parents: dict[ast.AST, ast.AST]) -> tuple[str, str]:
    scope, branches, node, child = [], [], statement, statement
    while node in parents:
        child, node = node, parents[node]
        if isinstance(node, (ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)):
            scope.append(node.name)
        if branch := branch_context(node, child):
            branches.append(branch)
    context = "|".join((*reversed(branches), ast.dump(statement, include_attributes=False)))
    return ".".join(reversed(scope)), context


def branch_context(node: ast.AST, child: ast.AST) -> str | None:
    if isinstance(node, (ast.If, ast.For, ast.AsyncFor, ast.While)):
        slot = "else" if child in node.orelse else "body"
        test = node.iter if isinstance(node, (ast.For, ast.AsyncFor)) else node.test
        return f"{type(node).__name__}:{slot}:{ast.dump(test)}"
    if isinstance(node, (ast.Try, ast.TryStar)):
        return try_branch(node, child)
    if isinstance(node, ast.ExceptHandler):
        return f"except:{ast.dump(node.type) if node.type else 'bare'}"
    if isinstance(node, ast.Match):
        return f"match:{ast.dump(node.subject)}"
    if isinstance(node, ast.match_case):
        return f"case:{ast.dump(node.pattern)}:{ast.dump(node.guard) if node.guard else ''}"
    return None


def try_branch(node: ast.Try | ast.TryStar, child: ast.AST) -> str | None:
    section = next((name for name in ("body", "orelse", "finalbody") if child in getattr(node, name)), None)
    if section:
        return section
    handler = next((handler for handler in node.handlers if handler is child), None)
    return f"handler:{ast.dump(handler.type) if handler.type else 'bare'}" if handler else None


def validate_coverage(executable: str, files: list[Path], root: Path = ROOT) -> None:
    result = run([executable, "check", "--show-files", "--isolated", *map(str, files)], root)
    shown = [str(Path(line).resolve()) for line in result.stdout.splitlines() if line.strip()]
    if result.returncode or result.stderr or shown != sorted(str(path.resolve()) for path in files):
        raise ValueError("Ruff file discovery differs from the complete source list")


def inventory(executable: str, root: Path = ROOT) -> tuple[list[dict], str]:
    files = source_files(root)
    validate_coverage(executable, files, root)
    result = run(command_for(executable, files, root), root)
    raw = result.stdout
    (root / ".ruff_cache").mkdir(exist_ok=True)
    (root / ".ruff_cache/ruff-current.json").write_text(raw, encoding="utf-8")
    (root / ".ruff_cache/ruff-stderr.txt").write_text(result.stderr, encoding="utf-8")
    (root / ".ruff_cache/ruff-status.txt").write_text(str(result.returncode), encoding="ascii")
    if result.stderr or result.returncode not in (0, 1):
        raise ValueError("Ruff failed to produce a complete report")
    return diagnostic_rows(raw, result.returncode, root), raw


def report(items: list[dict]) -> Counter:
    return Counter((row["rule"], row["path"], row["scope"], row["context"], row["message"]) for row in items)


def compare(current: list[dict], approved: list[dict]) -> list[str]:
    actual, baseline = report(current), report(approved)
    new = ["new" for key, count in (actual - baseline).items() for _ in range(count)]
    stale = ["stale" for key, count in (baseline - actual).items() for _ in range(count)]
    return new + stale


def config_hash(root: Path = ROOT) -> str:
    return hashlib.sha256((root / "pyproject.toml").read_bytes()).hexdigest()


def load_baseline(root: Path = ROOT) -> dict:
    baseline = json.loads((root / "tests/analyzers/ruff/extended-baseline.json").read_text(encoding="utf-8"))
    if baseline["version"] != VERSION or baseline["config_sha256"] != config_hash(root):
        raise ValueError("Ruff version or configuration differs from the approved baseline")
    if baseline["roots"] != list(ROOTS) or not baseline["files"] or not isinstance(baseline["diagnostics"], list):
        raise ValueError("Ruff baseline has an invalid source inventory")
    return cast(dict, baseline)


def bootstrap(items: list[dict], raw: str, root: Path = ROOT) -> None:
    if BASELINE.exists():
        raise FileExistsError("Ruff full baseline already exists")
    initial, metadata = load_initial_inventory(root)
    if compare(items, initial_identities(initial, root)):
        raise ValueError("Current diagnostics differ from the pre-integration inventory")
    pilot = [row for row in items if any(row["path"].startswith(folder + "/") for folder in PILOT)]
    approved_pilot = json.loads((root / "tests/analyzers/ruff/baseline.json").read_text(encoding="utf-8"))
    if compare(pilot, approved_pilot["diagnostics"]):
        raise ValueError("The accepted Ruff pilot diagnostic inventory changed")
    for row in items:
        row["stage"], row["owner"] = "27", "coder:" + row["path"].rsplit("/", 1)[0]
    baseline = baseline_data(items, metadata, root)
    BASELINE.write_text(json.dumps(baseline, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    (BASELINE.parent / "extended-output.json").write_text(json.dumps(initial, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    (BASELINE.parent / "extended-stderr.txt").write_text(metadata["stderr"], encoding="utf-8")


def load_initial_inventory(root: Path) -> tuple[list[dict], dict]:
    records = json.loads((root / INITIAL.relative_to(ROOT)).read_text(encoding="utf-8"))
    metadata = json.loads((root / INITIAL_METADATA.relative_to(ROOT)).read_text(encoding="utf-8"))
    files = [path.relative_to(root).as_posix() for path in source_files(root)]
    if files != metadata["files"] or metadata["diagnostic_count"] != len(records):
        raise ValueError("Pre-integration Ruff inventory is incomplete")
    return records, metadata


def baseline_data(items: list[dict], metadata: dict, root: Path) -> dict:
    return {**metadata, "exit_code": 1 if items else 0, "version": VERSION, "python": metadata["python"],
                "config_sha256": config_hash(root), "roots": list(ROOTS), "files": metadata["files"],
                "diagnostics": items, "command": "ruff check --isolated --target-version py314 --select E4,E7,E9,F --ignore-noqa --no-respect-gitignore --no-force-exclude --no-cache --output-format json <all source files>"}


def initial_identities(records: list[dict], root: Path = ROOT) -> list[dict]:
    return [identity(row, root) for row in records]


def check(args: SimpleNamespace) -> int:
    executable = ruff_executable()
    version = run([executable, "--version"])
    if version.returncode or version.stdout.strip() != f"ruff {VERSION}":
        raise ValueError("Ruff is missing or its version differs from the lock")
    current, raw = inventory(executable)
    if args.bootstrap:
        bootstrap(current, raw)
        print(localized("dev.ruff_baseline_created", locale=args.language, count=str(len(current))))
        return 0
    approved = load_baseline()["diagnostics"]
    errors = compare(current, approved)
    if errors:
        print(localized("dev.ruff_baseline_changed", locale=args.language, new=str(errors.count("new")),
                        stale=str(errors.count("stale"))), file=sys.stderr)
        return 1
    print(localized("dev.ruff_check_passed", locale=args.language, count=str(len(current))))
    return 0


def ruff_executable() -> str:
    name = "ruff.exe" if os.name == "nt" else "ruff"
    local = Path(sys.executable).with_name(name)
    return str(local) if local.is_file() else shutil.which("ruff") or str(local)


def options(arguments: list[str]) -> SimpleNamespace:
    result = SimpleNamespace(bootstrap=False, language="ru", help=False)
    while arguments:
        option = arguments.pop(0)
        if option == "--bootstrap" and not result.bootstrap:
            result.bootstrap = True
        elif option == "--language" and arguments and arguments[0] in ("ru", "en"):
            result.language = arguments.pop(0)
        elif option == "--help":
            result.help = True
        else:
            raise ValueError("arguments")
    return result


def main() -> int:
    args = SimpleNamespace(language="ru")
    try:
        args = options(sys.argv[1:])
        if args.help:
            print(localized("dev.ruff_help", locale=args.language))
            return 0
        return check(args)
    except (OSError, ValueError, KeyError, TypeError, json.JSONDecodeError, subprocess.SubprocessError) as error:
        print(localized("dev.ruff_check_failed", locale=args.language, error=type(error).__name__), file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
