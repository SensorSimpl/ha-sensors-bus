"""Persistent state in /data: sensors learned so far (SPEC section 7).

The file has its own schema_version and migrations handled like the contract's:
backup + migrate + save for older versions; refuse (and never overwrite) newer
ones.
"""

from __future__ import annotations

import json
import logging
import os
import shutil
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from .contract.migrations import Migration, UnsupportedVersionError, apply_migrations
from .ids import SensorIdentity

_LOGGER = logging.getLogger(__name__)

STATE_SCHEMA_VERSION = 1
STATE_MIGRATIONS: dict[int, Migration] = {}


@dataclass(frozen=True, slots=True)
class KnownSensor:
    identity: SensorIdentity
    first_seen: str
    # Discovery component keys last published for this device; used to remove
    # entities whose fields disappeared from the profile.
    components: tuple[str, ...] = ()


class StateStore:
    def __init__(
        self,
        path: Path,
        *,
        current_version: int = STATE_SCHEMA_VERSION,
        migrations: Mapping[int, Migration] = STATE_MIGRATIONS,
        now: Callable[[], datetime] = datetime.now,
    ) -> None:
        self.path = Path(path)
        self._current_version = current_version
        self._migrations = migrations
        self._now = now
        # When the file cannot be understood safely, never overwrite it.
        self.read_only = False

    def load(self) -> dict[SensorIdentity, KnownSensor]:
        if not self.path.exists():
            return {}
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError) as err:
            stamp = self._now().strftime("%Y%m%d-%H%M%S")
            broken = self.path.with_name(f"{self.path.name}.corrupt-{stamp}")
            _LOGGER.error(
                "State file %s is unreadable (%s); moved to %s, starting empty",
                self.path,
                err,
                broken.name,
            )
            try:
                shutil.move(self.path, broken)
            except OSError:
                self.read_only = True
            return {}

        try:
            original, changes = apply_migrations(
                data, self._current_version, self._migrations, "state file"
            )
        except UnsupportedVersionError as err:
            _LOGGER.error("%s; known sensors are not restored and the file is left intact", err)
            self.read_only = True
            return {}
        if original != self._current_version:
            stamp = self._now().strftime("%Y%m%d-%H%M%S")
            backup = self.path.with_name(f"{self.path.name}.bak-v{original}-{stamp}")
            shutil.copy2(self.path, backup)
            self._write(data)
            _LOGGER.info(
                "State file migrated from schema_version %d to %d (backup: %s)",
                original,
                self._current_version,
                backup.name,
            )
            for change in changes:
                _LOGGER.info("State migration: %s", change)

        sensors: dict[SensorIdentity, KnownSensor] = {}
        for entry in data.get("sensors", []):
            try:
                identity = SensorIdentity(
                    int(entry["vid"]), int(entry["pid"]), int(entry["serial"])
                )
                sensors[identity] = KnownSensor(
                    identity,
                    str(entry.get("first_seen", "")),
                    tuple(str(c) for c in entry.get("components", [])),
                )
            except (KeyError, TypeError, ValueError) as err:
                _LOGGER.warning("Skipping malformed state entry %r: %s", entry, err)
        return sensors

    def save(self, sensors: Mapping[SensorIdentity, KnownSensor]) -> None:
        if self.read_only:
            return
        data = {
            "schema_version": self._current_version,
            "sensors": [
                {
                    "vid": s.identity.vid,
                    "pid": s.identity.pid,
                    "serial": s.identity.serial,
                    "first_seen": s.first_seen,
                    "components": list(s.components),
                }
                for s in sorted(sensors.values(), key=lambda s: s.identity)
            ],
        }
        self._write(data)

    def _write(self, data: object) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_name(self.path.name + ".tmp")
        tmp.write_text(json.dumps(data, indent=2), encoding="utf-8")
        os.replace(tmp, self.path)
