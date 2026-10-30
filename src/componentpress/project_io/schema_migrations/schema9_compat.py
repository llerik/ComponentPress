"""Read schema 9 documents through the current model without changing its contract."""

from pathlib import Path
from typing import Any

from componentpress.domain.diagnostics import Diagnostic, ProjectError
from componentpress.domain.component import ComponentDefinition
from componentpress.domain.project import ProjectDefinition
from componentpress.project_io.yaml_codec import _load, dump_yaml, parse_component, parse_project


_SCHEMA10_FIELDS = {"font_bold", "font_italic", "font_strikethrough", "font_underline"}


def _current_text(text: str, path: Path, *, component: bool = False) -> str:
    tree = _load(text, path)
    if not isinstance(tree, dict) or type(tree.get("schema_version")) is not int or tree["schema_version"] != 9:
        raise ProjectError(Diagnostic("SCHEMA_UNSUPPORTED", "ожидалась schema 9", path, "schema_version"))
    if component:
        reject_schema10_component_fields(tree, path)
    tree["schema_version"] = 10
    return dump_yaml(tree)


def reject_schema10_component_fields(tree: dict[str, Any], path: Path) -> None:
    def visit(nodes: Any) -> None:
        if not isinstance(nodes, list):
            return
        for node in nodes:
            if not isinstance(node, dict):
                continue
            if node.get("type") == "html":
                for key in _SCHEMA10_FIELDS & node.keys():
                    raise ProjectError(Diagnostic("SCHEMA_MIGRATION_INVALID", f"поле {key} недоступно в schema 9", path, key))
            visit(node.get("children"))

    visit(tree.get("elements"))


def parse_project9(text: str, path: Path) -> tuple[ProjectDefinition, Any]:
    return parse_project(_current_text(text, path), path)


def parse_component9(text: str, path: Path, variables: dict[str, str] | None = None) -> tuple[ComponentDefinition, Any]:
    return parse_component(_current_text(text, path, component=True), path, variables)
