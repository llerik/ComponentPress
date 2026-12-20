"""Validate converted project resources and component identities."""

from pathlib import Path
from typing import Any

from componentpress.bindings.grammar import parse_references
from componentpress.domain.diagnostics import Diagnostic, ProjectError
from componentpress.domain.html_resources import html_image_sources
from componentpress.domain.nodes import GroupNode, HtmlNode, ImageNode
from componentpress.domain.project import ProjectDefinition
from componentpress.project_io.paths import check_exact_case, resolve_project_path
from componentpress.domain.schema import SCHEMA_VERSION
from componentpress.project_io.yaml_codec import parse_component

from .legacy_schema import parse_legacy_component


def validate_converted(root: Path, project: ProjectDefinition, components: list[tuple[str, bytes]], *,
                       schema_version: int) -> None:
    for relative in (*project.images, *(icon.path for icon in project.icons.values())):
        check_exact_case(root, relative)
        resolve_project_path(root, relative)
    for relative, data in components:
        text = data.decode("utf-8")
        if schema_version == SCHEMA_VERSION:
            model, _ = parse_component(text, root / relative, project.variables)
        else:
            model, _ = parse_legacy_component(text, root / relative, project.variables, schema_version)
        reference = next(item for item in project.components if item.path == relative)
        if model.id != reference.id:
            raise ProjectError(Diagnostic("COMPONENT_ID_MISMATCH", "ID в реестре не совпадает с документом", root / relative))
        _validate_node_paths(root, model.elements)


def _validate_node_paths(root: Path, nodes: tuple[Any, ...]) -> None:
    for node in nodes:
        if isinstance(node, ImageNode) and node.source_mode == "manual":
            _check_resource(root, node.source)
        elif isinstance(node, HtmlNode) and node.content_mode == "manual":
            for path in html_image_sources(node.html):
                _check_resource(root, path)
        elif isinstance(node, GroupNode):
            _validate_node_paths(root, node.children)


def _check_resource(root: Path, relative: str) -> None:
    if not parse_references(relative):
        check_exact_case(root, relative)
        resolve_project_path(root, relative)
