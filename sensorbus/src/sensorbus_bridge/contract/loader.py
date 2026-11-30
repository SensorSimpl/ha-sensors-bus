"""Loading, migrating and hot-reloading the contract file."""

from __future__ import annotations

import hashlib
import io
import logging
import shutil
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from datetime import datetime
from importlib import resources
from pathlib import Path

from ruamel.yaml import YAML
from ruamel.yaml.error import YAMLError

from .migrations import (
    CONTRACT_MIGRATIONS,
    CONTRACT_SCHEMA_VERSION,
    Migration,
    UnsupportedVersionError,
    apply_migrations,
)
from .model import Contract
from .validation import ContractError, parse_contract

_LOGGER = logging.getLogger(__name__)


def default_contract_text() -> str:
    return (
        resources.files("sensorbus_bridge.contract")
        .joinpath("default_contract.yaml")
        .read_text(encoding="utf-8")
    )


@dataclass(frozen=True)
class ContractStatus:
    ok: bool
    path: str
    error: str | None = None
    warnings: tuple[str, ...] = ()
    schema_version: int | None = None
    loaded_at: datetime | None = None
    using_last_valid: bool = False

    def attributes(self) -> dict[str, object]:
        return {
            "file": self.path,
            "schema_version": self.schema_version,
            "error": self.error,
            "warnings": list(self.warnings),
            "using_last_valid_contract": self.using_last_valid,
            "loaded_at": self.loaded_at.isoformat() if self.loaded_at else None,
        }


@dataclass
class _Fingerprint:
    mtime_ns: int
    size: int
    digest: str = field(default="")


class ContractStore:
    """Owns the contract file and the last valid contract loaded from it."""

    def __init__(
        self,
        path: Path,
        *,
        default_text: str | None = None,
        current_version: int = CONTRACT_SCHEMA_VERSION,
        migrations: Mapping[int, Migration] = CONTRACT_MIGRATIONS,
        now: Callable[[], datetime] = datetime.now,
    ) -> None:
        self.path = Path(path)
        self._default_text = default_text
        self._current_version = current_version
        self._migrations = migrations
        self._now = now
        self._fingerprint: _Fingerprint | None = None
        self.contract: Contract | None = None
        self.status = ContractStatus(ok=False, path=str(self.path), error="not loaded yet")

    # -- file handling -------------------------------------------------------

    def ensure_exists(self) -> bool:
        """Create the contract from the default one if the file is missing."""
        if self.path.exists():
            return False
        text = self._default_text if self._default_text is not None else default_contract_text()
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text(text, encoding="utf-8")
        _LOGGER.info("Created default contract at %s", self.path)
        return True

    def _stat(self) -> _Fingerprint | None:
        try:
            st = self.path.stat()
        except FileNotFoundError:
            return None
        return _Fingerprint(st.st_mtime_ns, st.st_size)

    def reload_if_changed(self) -> bool:
        """Reload when the file changed. Returns True if a new contract is active."""
        current = self._stat()
        previous = self._fingerprint
        if current is None:
            if previous is not None:
                self._fingerprint = None
                self._fail(f"contract file {self.path} is missing")
            return False
        if (
            previous is not None
            and current.mtime_ns == previous.mtime_ns
            and current.size == previous.size
        ):
            return False
        try:
            digest = hashlib.sha256(self.path.read_bytes()).hexdigest()
        except OSError as err:
            self._fail(f"cannot read {self.path}: {err}")
            return False
        if previous is not None and digest == previous.digest:
            self._fingerprint = _Fingerprint(current.mtime_ns, current.size, digest)
            return False
        _LOGGER.info("Contract file changed, reloading")
        return self.load()

    # -- loading -------------------------------------------------------------

    def load(self) -> bool:
        """Load the file. On failure the last valid contract stays active.

        Returns True when a new contract was activated.
        """
        try:
            raw = self.path.read_bytes()
        except OSError as err:
            self._fingerprint = None
            self._fail(f"cannot read {self.path}: {err}")
            return False
        st = self.path.stat()
        self._fingerprint = _Fingerprint(
            st.st_mtime_ns, st.st_size, hashlib.sha256(raw).hexdigest()
        )

        yaml = YAML(typ="rt")
        try:
            data = yaml.load(raw.decode("utf-8"))
        except (YAMLError, UnicodeDecodeError) as err:
            self._fail(f"YAML syntax error: {err}")
            return False

        try:
            original_version, changes = apply_migrations(
                data, self._current_version, self._migrations, "contract"
            )
        except UnsupportedVersionError as err:
            self._fail(str(err))
            return False

        try:
            contract, warnings = parse_contract(data, self._current_version)
        except ContractError as err:
            self._fail("invalid contract:\n" + "\n".join(f"  - {i}" for i in err.issues))
            return False

        if original_version != self._current_version:
            self._write_migrated(yaml, data, original_version, changes)

        for warning in warnings:
            _LOGGER.warning("Contract warning: %s", warning)
        self.contract = contract
        self.status = ContractStatus(
            ok=True,
            path=str(self.path),
            warnings=tuple(warnings),
            schema_version=contract.schema_version,
            loaded_at=self._now(),
        )
        _LOGGER.info(
            "Contract loaded: %d profile(s), %d override(s)",
            len(contract.profiles),
            len(contract.overrides),
        )
        return True

    def _write_migrated(
        self, yaml: YAML, data: object, original_version: int, changes: list[str]
    ) -> None:
        stamp = self._now().strftime("%Y%m%d-%H%M%S")
        backup = self.path.with_name(f"{self.path.name}.bak-v{original_version}-{stamp}")
        shutil.copy2(self.path, backup)
        buffer = io.StringIO()
        yaml.dump(data, buffer)
        self.path.write_text(buffer.getvalue(), encoding="utf-8")
        st = self.path.stat()
        self._fingerprint = _Fingerprint(
            st.st_mtime_ns, st.st_size, hashlib.sha256(self.path.read_bytes()).hexdigest()
        )
        _LOGGER.info(
            "Contract migrated from schema_version %d to %d (backup: %s)",
            original_version,
            self._current_version,
            backup.name,
        )
        for change in changes:
            _LOGGER.info("Contract migration: %s", change)

    def _fail(self, message: str) -> None:
        using_last = self.contract is not None
        suffix = " (keeping the last valid contract)" if using_last else " (frames are not decoded)"
        _LOGGER.error("Contract error in %s: %s%s", self.path, message, suffix)
        self.status = ContractStatus(
            ok=False,
            path=str(self.path),
            error=message,
            schema_version=self.contract.schema_version if self.contract else None,
            loaded_at=self.status.loaded_at if using_last else None,
            using_last_valid=using_last,
        )
