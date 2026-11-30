"""Schema-version migrations, shared by the contract and the state file.

A migration is a function that upgrades data from version N to N+1 *in place*
and returns a list of human-readable descriptions of what it changed. Migrations
are registered in a dict keyed by the source version and applied as a chain.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping, MutableMapping
from typing import Any

Migration = Callable[[MutableMapping[str, Any]], list[str]]

CONTRACT_SCHEMA_VERSION = 1

# from_version -> migration producing from_version + 1
CONTRACT_MIGRATIONS: dict[int, Migration] = {}


class UnsupportedVersionError(Exception):
    """The data uses a schema version this add-on cannot load."""


def read_schema_version(data: Any, what: str) -> int:
    if not isinstance(data, Mapping):
        raise UnsupportedVersionError(f"{what}: expected a mapping at the top level")
    version = data.get("schema_version")
    if isinstance(version, bool) or not isinstance(version, int):
        raise UnsupportedVersionError(
            f"{what}: schema_version is missing or not an integer (got {version!r})"
        )
    return int(version)


def plan_migration(
    data: Any,
    current: int,
    migrations: Mapping[int, Migration],
    what: str,
) -> int:
    """Check that `data` can be brought to `current`. Returns its version.

    Raises `UnsupportedVersionError` for newer versions or a broken chain.
    """
    version = read_schema_version(data, what)
    if version > current:
        raise UnsupportedVersionError(
            f"{what}: schema_version {version} is newer than the supported version "
            f"{current}; update the add-on"
        )
    if version < 1:
        raise UnsupportedVersionError(f"{what}: invalid schema_version {version}")
    missing = [v for v in range(version, current) if v not in migrations]
    if missing:
        raise UnsupportedVersionError(
            f"{what}: no migration available from schema_version {missing[0]} to {missing[0] + 1}"
        )
    return version


def apply_migrations(
    data: MutableMapping[str, Any],
    current: int,
    migrations: Mapping[int, Migration],
    what: str,
) -> tuple[int, list[str]]:
    """Migrate `data` in place to `current`. Returns (original version, changes)."""
    version = plan_migration(data, current, migrations, what)
    changes: list[str] = []
    for step in range(version, current):
        for change in migrations[step](data):
            changes.append(f"v{step}->v{step + 1}: {change}")
        data["schema_version"] = step + 1
    return version, changes
