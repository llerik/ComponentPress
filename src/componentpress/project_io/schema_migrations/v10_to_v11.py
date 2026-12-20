"""Project data conversion for schema 10 to schema 11."""

from pathlib import Path
from ruamel.yaml.comments import CommentedMap

from componentpress.domain.diagnostics import Diagnostic, ProjectError
from componentpress.project_io.paths import PROJECT_MANIFEST, project_manifest_path, resolve_project_path
from componentpress.project_io.yaml_codec import _load, dump_yaml

from .legacy_schema import SCHEMA11_HTML_FIELDS, convert_print_margins, parse_legacy_project, reject_html_fields
from .validation import validate_converted


ID = "schema-10-to-11"
SOURCE_VERSION = 10
TARGET_VERSION = 11


def prepare(root: Path) -> tuple[list[tuple[str, bytes]], str]:
    manifest = project_manifest_path(root)
    tree = _read_tree(manifest)
    _require_schema(tree, manifest)
    paths = _component_paths(tree, manifest)
    convert_print_margins(tree, manifest)
    targets = [_convert(PROJECT_MANIFEST, manifest, tree)]
    targets.extend(_convert_component(root, relative) for relative in paths)
    project, _ = parse_legacy_project(targets[0][1].decode("utf-8"), manifest, TARGET_VERSION)
    validate_converted(root, project, targets[1:], schema_version=TARGET_VERSION)
    return targets, project.id


def _component_paths(tree: CommentedMap, manifest: Path) -> list[str]:
    refs = tree.get("components")
    if not isinstance(refs, list):
        raise _error("SCHEMA_MIGRATION_INVALID", "реестр компонентов повреждён", manifest)
    paths = [item.get("path") if isinstance(item, dict) else None for item in refs]
    if not all(isinstance(path, str) for path in paths) or len(set(paths)) != len(paths):
        raise _error("SCHEMA_MIGRATION_INVALID", "путь компонента повреждён", manifest)
    return [path for path in paths if isinstance(path, str)]


def _convert_component(root: Path, relative: str) -> tuple[str, bytes]:
    path = resolve_project_path(root, relative)
    tree = _read_tree(path)
    _require_schema(tree, path)
    reject_html_fields(tree, path, SCHEMA11_HTML_FIELDS, SOURCE_VERSION)
    return _convert(relative, path, tree)


def _convert(relative: str, path: Path, tree: CommentedMap) -> tuple[str, bytes]:
    tree["schema_version"] = TARGET_VERSION
    try:
        data = dump_yaml(tree).encode("utf-8")
    except (TypeError, ValueError) as exc:
        raise _error("SCHEMA_MIGRATION_INVALID", "не удалось преобразовать YAML", path) from exc
    return relative, data


def validate_staged(root: Path, files: list[dict], project_id: str | None) -> None:
    manifest = next(item for item in files if item["target"] == PROJECT_MANIFEST)
    model, _ = parse_legacy_project((root / manifest["staged"]).read_text(encoding="utf-8"), root / PROJECT_MANIFEST,
                                    TARGET_VERSION)
    if model.id != project_id:
        raise _error("SCHEMA_MIGRATION_CONFLICT", "ID проекта изменился", root / PROJECT_MANIFEST)
    components = [(item["target"], (root / item["staged"]).read_bytes())
                  for item in files if item["target"] != PROJECT_MANIFEST]
    expected = {PROJECT_MANIFEST, *(item.path for item in model.components)}
    if expected != {item["target"] for item in files}:
        raise _error("SCHEMA_MIGRATION_CONFLICT", "набор компонентов изменился", root / PROJECT_MANIFEST)
    validate_converted(root, model, components, schema_version=TARGET_VERSION)


def _read_tree(path: Path) -> CommentedMap:
    try:
        tree = _load(path.read_text(encoding="utf-8"), path)
    except OSError as exc:
        raise _error("FILE_READ", str(exc), path) from exc
    if not isinstance(tree, CommentedMap):
        raise _error("SCHEMA_MIGRATION_INVALID", "корневой YAML должен быть объектом", path)
    return tree


def _require_schema(tree: CommentedMap, path: Path) -> None:
    if type(tree.get("schema_version")) is not int or tree["schema_version"] != SOURCE_VERSION:
        raise _error("SCHEMA_UNSUPPORTED", f"ожидалась schema {SOURCE_VERSION}", path)


def _error(code: str, message: str, path: Path) -> ProjectError:
    return ProjectError(Diagnostic(code, message, path))
