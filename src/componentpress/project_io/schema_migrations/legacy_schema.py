"""Read older schema documents through the current model without changing its contract."""

from collections.abc import Callable
from pathlib import Path
from typing import Any

from componentpress.domain.component import ComponentDefinition
from componentpress.domain.diagnostics import Diagnostic, ProjectError
from componentpress.domain.project import MARGIN_FIELDS, ProjectDefinition, split_legacy_margin
from componentpress.domain.schema import SCHEMA_VERSION
from componentpress.project_io.yaml_codec import _load, dump_yaml, parse_component, parse_project


SCHEMA10_HTML_FIELDS = frozenset({"font_bold", "font_italic", "font_strikethrough", "font_underline"})
SCHEMA11_HTML_FIELDS = frozenset({"text_valign"})


def reject_html_fields(tree: dict[str, Any], path: Path, fields: frozenset[str], version: int) -> None:
    """Reject HTML node fields introduced after the document's own schema."""
    def visit(nodes: Any) -> None:
        if not isinstance(nodes, list):
            return
        for node in nodes:
            if not isinstance(node, dict):
                continue
            if node.get("type") == "html":
                for key in sorted(fields & node.keys()):
                    raise ProjectError(Diagnostic("SCHEMA_MIGRATION_INVALID", f"поле {key} недоступно в schema {version}", path, key))
            visit(node.get("children"))

    visit(tree.get("elements"))


def convert_print_margins(tree: dict[str, Any], path: Path) -> None:
    """Convert the schema 10 shared print margin into the schema 11 per-edge margins."""
    settings = tree.get("print")
    if not isinstance(settings, dict):
        return
    for key in MARGIN_FIELDS:
        if key in settings:
            raise ProjectError(Diagnostic("SCHEMA_MIGRATION_INVALID", f"поле {key} недоступно в schema 10", path, key))
    split_legacy_margin(settings)


def _upgrade9(tree: dict[str, Any], path: Path, component: bool) -> None:
    if component:
        reject_html_fields(tree, path, SCHEMA10_HTML_FIELDS, 9)


def _upgrade10(tree: dict[str, Any], path: Path, component: bool) -> None:
    if component:
        reject_html_fields(tree, path, SCHEMA11_HTML_FIELDS, 10)
    else:
        convert_print_margins(tree, path)


_UPGRADES: dict[int, Callable[[dict[str, Any], Path, bool], None]] = {9: _upgrade9, 10: _upgrade10}


def _current_text(text: str, path: Path, version: int, *, component: bool) -> str:
    tree = _load(text, path)
    if not isinstance(tree, dict) or type(tree.get("schema_version")) is not int or tree["schema_version"] != version:
        raise ProjectError(Diagnostic("SCHEMA_UNSUPPORTED", f"ожидалась schema {version}", path, "schema_version"))
    for source in range(version, SCHEMA_VERSION):
        _UPGRADES[source](tree, path, component)
        tree["schema_version"] = source + 1
    return dump_yaml(tree)


def parse_legacy_project(text: str, path: Path, version: int) -> tuple[ProjectDefinition, Any]:
    return parse_project(_current_text(text, path, version, component=False), path)


def parse_legacy_component(text: str, path: Path, variables: dict[str, str] | None,
                           version: int) -> tuple[ComponentDefinition, Any]:
    return parse_component(_current_text(text, path, version, component=True), path, variables)
