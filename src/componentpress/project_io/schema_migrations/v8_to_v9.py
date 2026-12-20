"""Project data conversion for schema 8 to schema 9."""

from __future__ import annotations

from pathlib import Path
from typing import Any, cast
from ruamel.yaml.comments import CommentedMap

from componentpress.domain.diagnostics import Diagnostic, ProjectError
from componentpress.project_io.paths import PROJECT_MANIFEST, project_manifest_path, resolve_project_path
from componentpress.project_io.yaml_codec import _load, dump_yaml
from .legacy_schema import parse_legacy_project
from .validation import validate_converted


ID = "schema-8-to-9"
SOURCE_VERSION = 8
TARGET_VERSION = 9


def prepare(root: Path) -> tuple[list[tuple[str, bytes]], str]:
    _reject_legacy_recovery(root)
    manifest = project_manifest_path(root)
    tree = _read_tree(manifest)
    _require_schema(tree, SOURCE_VERSION, manifest)
    refs = tree.get("components")
    if not isinstance(refs, list):
        raise _error("SCHEMA_MIGRATION_INVALID", "реестр компонентов повреждён", manifest)
    targets = [_convert_yaml(PROJECT_MANIFEST, manifest, tree)]
    paths = [cast(str, item.get("path")) for item in refs if isinstance(item, dict)]
    if len(paths) != len(refs) or not all(isinstance(path, str) for path in paths) or len(set(paths)) != len(paths):
        raise _error("SCHEMA_MIGRATION_INVALID", "путь компонента повреждён", manifest)
    targets.extend(_convert_component(root, relative) for relative in paths)
    project, _ = parse_legacy_project(targets[0][1].decode("utf-8"), manifest, TARGET_VERSION)
    validate_converted(root, project, targets[1:], schema_version=TARGET_VERSION)
    return targets, project.id


def _reject_legacy_recovery(root: Path) -> None:
    transactions = root / ".componentpress" / "transactions"
    journals = [transactions / "add-component.json", transactions / "component-membership.json"]
    journals.extend((transactions / "resource-imports").glob("*.json"))
    journals.extend((root / ".componentpress" / "migrations").glob("*-active.json"))
    journals.extend((root / ".componentpress" / "versioning").glob("*/publish.json"))
    if any(path.is_file() for path in journals):
        raise _error("SCHEMA_MIGRATION_RECOVERY_PENDING", "сначала восстановите незавершённые операции в версии 0.21.9", root)


def _convert_component(root: Path, relative: str) -> tuple[str, bytes]:
    path = resolve_project_path(root, relative)
    tree = _read_tree(path)
    _require_schema(tree, SOURCE_VERSION, path)
    return _convert_yaml(relative, path, tree)


def _convert_yaml(relative: str, path: Path, tree: dict[str, Any]) -> tuple[str, bytes]:
    tree["schema_version"] = TARGET_VERSION
    for icon in (tree.get("icons") or {}).values():
        if isinstance(icon, dict):
            icon.pop("width_px", None)
            icon.pop("height_px", None)
    try:
        data = dump_yaml(cast(CommentedMap, tree)).encode("utf-8")
    except (TypeError, ValueError) as exc:
        raise _error("SCHEMA_MIGRATION_INVALID", "не удалось преобразовать YAML", path) from exc
    return relative, data


def validate_staged(root: Path, files: list[dict[str, Any]], project_id: str | None) -> None:
    manifest = next(item for item in files if item["target"] == PROJECT_MANIFEST)
    model, _ = parse_legacy_project((root / manifest["staged"]).read_text(encoding="utf-8"), root / PROJECT_MANIFEST,
                                    TARGET_VERSION)
    if model.id != project_id:
        raise _error("SCHEMA_MIGRATION_CONFLICT", "ID проекта изменился", root / PROJECT_MANIFEST)
    expected = {PROJECT_MANIFEST, *(item.path for item in model.components)}
    if expected != {item["target"] for item in files}:
        raise _error("SCHEMA_MIGRATION_CONFLICT", "набор компонентов изменился", root / PROJECT_MANIFEST)
    components = [(item["target"], (root / item["staged"]).read_bytes())
                  for item in files if item["target"] != PROJECT_MANIFEST]
    validate_converted(root, model, components, schema_version=TARGET_VERSION)


def _read_tree(path: Path) -> dict[str, Any]:
    try:
        tree = _load(path.read_text(encoding="utf-8"), path)
    except OSError as exc:
        raise _error("FILE_READ", str(exc), path) from exc
    if not isinstance(tree, dict):
        raise _error("SCHEMA_MIGRATION_INVALID", "корневой YAML должен быть объектом", path)
    return tree


def _require_schema(tree: dict[str, Any], version: int, path: Path) -> None:
    if type(tree.get("schema_version")) is not int or tree["schema_version"] != version:
        raise _error("SCHEMA_UNSUPPORTED", f"ожидалась schema {version}", path)


def _error(code: str, message: str, path: Path) -> ProjectError:
    return ProjectError(Diagnostic(code, message, path))
