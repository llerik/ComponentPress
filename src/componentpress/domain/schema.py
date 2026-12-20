"""Current shared project and component document schema."""

from typing import Any, Final, Literal, TypeAlias

SCHEMA_VERSION: Final = 11
SchemaVersion: TypeAlias = Literal[11]
PROJECT_MANIFEST = "project.cpress"


def require_current_schema(value: Any) -> int:
    """Require an actual integer using the one shared schema number."""
    if type(value) is not int or value != SCHEMA_VERSION:
        raise ValueError(f"неподдерживаемая версия схемы {value!r}")
    return value
