"""Check the full mypy source inventory against its diagnostic baseline."""

from __future__ import annotations

import ast
from collections import Counter
import hashlib
import io
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tokenize
from types import SimpleNamespace
from typing import cast

from componentpress.i18n import tr
from ruff_guard import syntax_contexts

ROOT = Path(__file__).resolve().parents[2]
VERSION = "2.4.0"
SOURCE_ROOTS = ("src/componentpress", "tests", "packaging", "examples")
TOOL_FILES = ("tests/support/mypy_guard.py", "tests/support/ruff_guard.py", "tests/test_mypy_guard.py")
BASELINE = ROOT / "tests/analyzers/mypy/extended-baseline.json"
REPORT_PREFIX = "stage27"
FOLLOW_UP = {"src/componentpress": "Аннотации приложения и адаптеров; отдельное решение для внешних stubs.",
             "tests": "Аннотации тестов и средств контроля.",
             "packaging": "Аннотации сценариев сборки.", "examples": "Аннотации вспомогательных сценариев."}
SUPPRESSION = re.compile(r"#\s*(type:\s*ignore\b.*|mypy:\s*.*)", re.I)


def python_files(root: Path, paths: tuple[str, ...]) -> list[Path]:
    folders = [root / name for name in paths]
    if any(not folder.is_dir() for folder in folders):
        raise ValueError("mypy source inventory is invalid")
    files = [path for folder in folders for path in folder.rglob("*.py")]
    if len(files) != len(set(files)) or any(not path.is_file() for path in files):
        raise ValueError("mypy source inventory is invalid")
    if any(not any(path.is_relative_to(folder) for path in files) for folder in folders):
        raise ValueError("mypy source root is empty")
    return sorted(files)


def source_groups(root: Path = ROOT) -> dict[str, list[Path]]:
    groups = {"full": python_files(root, SOURCE_ROOTS), "tools": [root / path for path in TOOL_FILES]}
    if any(not path.is_file() for paths in groups.values() for path in paths):
        raise ValueError("mypy source inventory has a missing file")
    return groups


def mypy_executable() -> str:
    name = "mypy.exe" if os.name == "nt" else "mypy"
    local = Path(sys.executable).with_name(name)
    return str(local) if local.is_file() else shutil.which("mypy") or str(local)


def command_for(executable: str, files: list[Path], group: str, root: Path = ROOT) -> list[str]:
    return [executable, "--config-file", "pyproject.toml", "--output=json", "--no-color-output",
            "--no-incremental", "--verbose", "--any-exprs-report", f".mypy_cache/{REPORT_PREFIX}-{group}-any",
            *[str(path.relative_to(root)) for path in files]]


def run(command: list[str], root: Path = ROOT) -> subprocess.CompletedProcess[str]:
    return subprocess.run(command, cwd=root, capture_output=True, text=True, encoding="utf-8", timeout=120)


def diagnostic_rows(raw: str, result_code: int, root: Path = ROOT) -> list[dict[str, object]]:
    rows = [json.loads(line) for line in raw.splitlines() if line.strip()]
    fields = {"file": str, "line": int, "code": str, "message": str, "severity": str}
    if any(not isinstance(row, dict) or any(not isinstance(row.get(key), kind) for key, kind in fields.items())
           or row["severity"] not in ("error", "note")
           for row in rows) or result_code != (1 if any(row["severity"] == "error" for row in rows) else 0):
        raise ValueError("mypy report and exit code disagree")
    contexts = source_contexts(rows, root)
    return [diagnostic_identity(row, root, contexts) for row in rows]


def source_contexts(rows: list[dict[str, object]], root: Path) -> dict[tuple[Path, int], tuple[str, str]]:
    paths: dict[Path, set[int]] = {}
    for row in rows:
        paths.setdefault((root / str(row["file"])).resolve(), set()).add(cast(int, row["line"]))
    contexts = {}
    for path, lines in paths.items():
        path.relative_to(root.resolve())
        source = path.read_text(encoding="utf-8")
        try:
            tree = ast.parse(source)
        except SyntaxError:
            values = source.splitlines()
            contexts.update({(path, line): ("", values[line - 1].strip()) for line in lines})
        else:
            contexts.update({(path, line): value for line, value in syntax_contexts(tree, lines).items()})
    return contexts


def diagnostic_identity(row: dict[str, object], root: Path = ROOT,
                        contexts: dict[tuple[Path, int], tuple[str, str]] | None = None) -> dict[str, object]:
    path = (root / str(row["file"])).resolve()
    path.relative_to(root.resolve())
    if contexts is None:
        contexts = source_contexts([row], root)
    scope, context = contexts[path, cast(int, row["line"])]
    return {"code": row["code"], "path": path.relative_to(root.resolve()).as_posix(), "scope": scope,
            "context": context, "message": row["message"], "severity": row["severity"], "line": row["line"]}


def record_key(row: dict[str, object]) -> str:
    fields = ("code", "path", "scope", "context", "message", "severity")
    return json.dumps([row[field] for field in fields], ensure_ascii=False)


def added_records(current: list[dict[str, object]], approved: list[dict[str, object]]) -> int:
    return sum((Counter(map(record_key, current)) - Counter(map(record_key, approved))).values())


def tool_diagnostics(rows: list[dict[str, object]]) -> list[dict[str, object]]:
    return [row for row in rows if row["path"] in TOOL_FILES]


def compare(current: list[dict[str, object]], approved: list[dict[str, object]]) -> list[str]:
    actual, baseline = Counter(map(record_key, current)), Counter(map(record_key, approved))
    return ["new"] * sum((actual - baseline).values()) + ["stale"] * sum((baseline - actual).values())


def suppression_rows(files: list[Path], root: Path = ROOT) -> list[dict[str, object]]:
    rows = []
    for path in files:
        source = path.read_text(encoding="utf-8")
        comments = tokenize.generate_tokens(io.StringIO(source).readline)
        for comment in (item for item in comments if item.type == tokenize.COMMENT):
            if match := SUPPRESSION.search(comment.string):
                rows.append(diagnostic_identity({"file": path.relative_to(root).as_posix(), "line": comment.start[0],
                    "code": "suppression", "message": match[1].casefold(), "severity": "error"}, root))
    return rows


def parsed_modules(stderr: str) -> list[str]:
    pattern = re.compile(r"LOG:  Parsing .+? \(([^)]+)\)$")
    return sorted({match[1] for line in stderr.splitlines() if (match := pattern.search(line))})


def source_coverage(stderr: str, root: Path) -> set[Path]:
    paths = re.findall(r"LOG:  Parsing (.+?) \([^)]+\)$", stderr, re.M)
    return {(root / path).resolve() if not Path(path).is_absolute() else Path(path).resolve() for path in paths}


def validate_explicit_coverage(stderr: str, files: list[Path], root: Path) -> None:
    if not {path.resolve() for path in files} <= source_coverage(stderr, root):
        raise ValueError("mypy did not check every explicit source file")


def config_hash(root: Path = ROOT) -> str:
    return hashlib.sha256((root / "pyproject.toml").read_bytes()).hexdigest()


def checked_files(root: Path, groups: dict[str, list[Path]]) -> list[Path]:
    logs = "\n".join(load_raw_stderr(root, key, REPORT_PREFIX) for key in groups)
    paths = re.findall(r"LOG:  Parsing (.+?) \([^)]*\)$", logs, re.M)
    allowed = tuple(root / path for path in SOURCE_ROOTS)
    return sorted({(root / path).resolve() for path in paths if (root / path).is_file()
                   and any((root / path).resolve().is_relative_to(folder.resolve()) for folder in allowed)})


def load_baseline(root: Path = ROOT) -> dict[str, object]:
    data = cast(dict[str, object], json.loads(BASELINE.read_text(encoding="utf-8")))
    if data["version"] != VERSION or data["config_sha256"] != config_hash(root):
        raise ValueError("mypy version or configuration differs from the approved baseline")
    if data["groups"] != {key: [p.relative_to(root).as_posix() for p in values]
                          for key, values in source_groups(root).items()}:
        raise ValueError("mypy source inventory differs from the approved baseline")
    return data


def inventory(root: Path = ROOT) -> tuple[dict[str, list[dict[str, object]]], dict[str, object]]:
    version = run([mypy_executable(), "--version"], root)
    if version.returncode or version.stdout.split()[:2] != ["mypy", VERSION] or version.stderr:
        raise ValueError("mypy is missing or its version differs from the lock")
    groups, modules, outputs = source_groups(root), [], {}
    for name, paths in groups.items():
        result = run(command_for(mypy_executable(), paths, name, root), root)
        rows = diagnostic_rows(result.stdout, result.returncode, root)
        if "Build finished" not in result.stderr:
            raise ValueError("mypy did not check the complete source inventory")
        validate_explicit_coverage(result.stderr, paths, root)
        outputs[name] = rows
        modules.extend(parsed_modules(result.stderr))
        write_run(name, result, root, REPORT_PREFIX)
    all_files = checked_files(root, groups)
    suppressions = suppression_rows(all_files, root)
    metadata = {"modules_checked": sorted(set(modules)), "source_files_checked": [p.relative_to(root).as_posix()
                for p in all_files], "suppression_count": len(suppressions), "suppressions": suppressions}
    return outputs, metadata


def write_run(group: str, result: subprocess.CompletedProcess[str], root: Path, prefix: str) -> None:
    folder = root / "tests/analyzers/mypy"
    folder.mkdir(parents=True, exist_ok=True)
    (folder / f"{prefix}-{group}-output.json").write_text(result.stdout, encoding="utf-8")
    escaped_root = str(root).replace("\\", "\\\\")
    safe_stderr = result.stderr.replace(f"{root}{os.sep}", "").replace(escaped_root + "\\\\", "").replace(escaped_root, "")
    (folder / f"{prefix}-{group}-stderr.txt").write_text(safe_stderr, encoding="utf-8")
    for report in ("any-exprs.txt", "types-of-anys.txt"):
        shutil.copyfile(root / f".mypy_cache/{prefix}-{group}-any/{report}", folder / f"{prefix}-{group}-{report}")


def load_raw_stderr(root: Path, group: str, prefix: str) -> str:
    return (root / f"tests/analyzers/mypy/{prefix}-{group}-stderr.txt").read_text(encoding="utf-8")


def make_baseline(current: dict[str, list[dict[str, object]]], metadata: dict[str, object], root: Path) -> None:
    if BASELINE.exists():
        raise ValueError("full mypy baseline already exists")
    if current["tools"] or tool_diagnostics(current["full"]):
        raise ValueError("mypy checker tooling must have zero diagnostics")
    revision, status = run(["git", "rev-parse", "HEAD"], root), run(["git", "status", "--short"], root)
    if revision.returncode or status.returncode:
        raise ValueError("could not record the source revision and working-tree state")
    data = {"source_revision": revision.stdout.strip(), "dirty_paths": status.stdout.splitlines(),
            "python": sys.version.split()[0],
            "version": VERSION, "config_sha256": config_hash(root), "roots": list(SOURCE_ROOTS),
            "tool_files": list(TOOL_FILES),
            "groups": {key: [p.relative_to(root).as_posix() for p in values]
                       for key, values in source_groups(root).items()},
            "command": "mypy --config-file pyproject.toml --output=json --no-color-output --no-incremental --verbose <explicit files>",
            "metadata": metadata, "diagnostics": current, "follow_up_stage": 27,
            "follow_up_owners": FOLLOW_UP}
    BASELINE.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def check(args: SimpleNamespace) -> int:
    current, metadata = inventory()
    if args.bootstrap:
        make_baseline(current, metadata, ROOT)
        print(tr("dev.mypy_baseline_created", count=str(sum(map(len, current.values()))), locale=args.language))
        return 0
    baseline = load_baseline()
    approved = cast(dict[str, list[dict[str, object]]], baseline["diagnostics"])
    errors = {key: compare(current[key], approved[key]) for key in current}
    old_metadata = cast(dict[str, object], baseline["metadata"])
    coverage_changed = any(metadata[key] != old_metadata[key] for key in ("modules_checked", "source_files_checked"))
    approved_suppression = old_metadata["suppressions"]
    new_suppressions = ["new"] * added_records(cast(list[dict[str, object]], metadata["suppressions"]),
        cast(list[dict[str, object]], approved_suppression))
    return report(current, errors, new_suppressions, coverage_changed, args.language)


def report(current: dict[str, list[dict[str, object]]], errors: dict[str, list[str]],
           suppressions: list[str], coverage_changed: bool, language: str) -> int:
    count = sum(map(len, current.values()))
    if coverage_changed:
        print(tr("dev.mypy_coverage_changed", locale=language), file=sys.stderr)
    if any(errors.values()) or suppressions or coverage_changed:
        print(tr("dev.mypy_baseline_changed", new=str(sum(e.count("new") for e in errors.values())),
                 stale=str(sum(e.count("stale") for e in errors.values())), suppressions=str(len(suppressions)),
                 locale=language), file=sys.stderr)
        return 1
    print(tr("dev.mypy_check_passed", count=str(count), locale=language))
    return 0


def options(arguments: list[str]) -> SimpleNamespace:
    args = SimpleNamespace(bootstrap=False, language="ru", help=False)
    if arguments == ["--bootstrap"]:
        args.bootstrap = True
    elif arguments == ["--language", "en"]:
        args.language = "en"
    elif arguments == ["--language", "ru"]:
        pass
    elif arguments == ["--help"]:
        args.help = True
    elif arguments:
        raise ValueError("arguments")
    return args


def main() -> int:
    args = SimpleNamespace(language="ru")
    try:
        args = options(sys.argv[1:])
        if args.help:
            print(tr("dev.mypy_help", locale=args.language))
            return 0
        return check(args)
    except (OSError, ValueError, subprocess.SubprocessError, json.JSONDecodeError) as exc:
        print(tr("dev.mypy_check_failed", error=type(exc).__name__, locale=args.language), file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
