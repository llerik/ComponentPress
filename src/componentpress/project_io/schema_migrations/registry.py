"""Registry of version-specific project data conversions."""

from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from . import v8_to_v9, v9_to_v10, v10_to_v11


@dataclass(frozen=True)
class SchemaMigration:
    id: str
    source_version: int
    target_version: int
    prepare: Callable[[Path], tuple[list[tuple[str, bytes]], str]]
    validate_staged: Callable[[Path, list[dict], str | None], None]


MIGRATIONS = tuple(
    SchemaMigration(item.ID, item.SOURCE_VERSION, item.TARGET_VERSION, item.prepare, item.validate_staged)
    for item in (v8_to_v9, v9_to_v10, v10_to_v11)
)
MIGRATIONS_BY_ID = {migration.id: migration for migration in MIGRATIONS}
MIGRATIONS_BY_SOURCE = {migration.source_version: migration for migration in MIGRATIONS}
