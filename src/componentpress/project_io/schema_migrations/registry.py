"""Registry of version-specific project data conversions."""

from dataclasses import dataclass
from typing import Callable

from . import v8_to_v9, v9_to_v10


@dataclass(frozen=True)
class SchemaMigration:
    id: str
    source_version: int
    target_version: int
    prepare: Callable
    validate_staged: Callable


MIGRATIONS = tuple(
    SchemaMigration(item.ID, item.SOURCE_VERSION, item.TARGET_VERSION, item.prepare, item.validate_staged)
    for item in (v8_to_v9, v9_to_v10)
)
MIGRATIONS_BY_ID = {migration.id: migration for migration in MIGRATIONS}
MIGRATIONS_BY_SOURCE = {migration.source_version: migration for migration in MIGRATIONS}
