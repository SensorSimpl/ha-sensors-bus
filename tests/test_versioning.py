"""Schema versions and migrations of the contract and the state file (SPEC 10.3, 7)."""

from __future__ import annotations

import json
import logging
import re
from datetime import datetime

from sensorbus_bridge.contract import ContractStore
from sensorbus_bridge.ids import SensorIdentity
from sensorbus_bridge.state_store import KnownSensor, StateStore

from conftest import load_yaml

FIXED_NOW = datetime(2026, 11, 30, 12, 0, 0)


def fake_migrations():
    """Pretend the current schema is 3 and v1/v2 files need migrating."""

    def v1_to_v2(data):
        data["framing"]["max_payload_chars"] = 128
        return ["framing.max_payload_chars set to 128"]

    def v2_to_v3(data):
        for profile in data["profiles"]:
            profile.setdefault("missed_reports", 4)
        return ["missed_reports defaulted to 4"]

    return {1: v1_to_v2, 2: v2_to_v3}


def test_current_version_loads_without_backup(contract_file):
    store = ContractStore(contract_file)
    assert store.load() is True
    assert store.status.schema_version == 1
    assert list(contract_file.parent.glob("*.bak-*")) == []


def test_chained_migration_creates_backup_and_rewrites(contract_file, caplog):
    original = contract_file.read_text(encoding="utf-8")
    # Profile 1/1 relies on the v2->v3 migration to get missed_reports.
    original = re.sub(r"\n    missed_reports: 3[^\n]*", "", original, count=1)
    contract_file.write_text(original, encoding="utf-8")
    store = ContractStore(
        contract_file, current_version=3, migrations=fake_migrations(), now=lambda: FIXED_NOW
    )
    with caplog.at_level(logging.INFO):
        assert store.load() is True

    backup = contract_file.with_name("contract.yaml.bak-v1-20261130-120000")
    assert backup.read_text(encoding="utf-8") == original

    migrated_text = contract_file.read_text(encoding="utf-8")
    migrated = load_yaml(migrated_text)
    assert migrated["schema_version"] == 3
    assert migrated["framing"]["max_payload_chars"] == 128
    assert migrated["profiles"][0]["missed_reports"] == 4
    # Comments survive the round trip.
    assert "# Sensor Bus contract" in migrated_text

    assert store.contract.schema_version == 3
    assert store.contract.framing.max_payload_chars == 128
    assert "v1->v2: framing.max_payload_chars set to 128" in caplog.text
    assert "v2->v3: missed_reports defaulted to 4" in caplog.text

    # Reloading the migrated file does not migrate again.
    assert store.reload_if_changed() is False


def test_newer_version_is_refused_and_file_untouched(contract_file):
    text = contract_file.read_text(encoding="utf-8").replace(
        "schema_version: 1", "schema_version: 2"
    )
    contract_file.write_text(text, encoding="utf-8")
    before = contract_file.read_bytes()
    store = ContractStore(contract_file)
    assert store.load() is False
    assert store.contract is None
    assert "newer than the supported version 1" in store.status.error
    assert contract_file.read_bytes() == before
    assert list(contract_file.parent.glob("*.bak-*")) == []


def test_missing_migration_is_refused(contract_file):
    before = contract_file.read_bytes()
    migrations = fake_migrations()
    del migrations[2]
    store = ContractStore(contract_file, current_version=3, migrations=migrations)
    assert store.load() is False
    assert "no migration available from schema_version 2 to 3" in store.status.error
    assert contract_file.read_bytes() == before


def test_newer_version_on_reload_keeps_last_valid(contract_file):
    store = ContractStore(contract_file)
    store.load()
    text = contract_file.read_text(encoding="utf-8").replace(
        "schema_version: 1", "schema_version: 9"
    )
    contract_file.write_text(text, encoding="utf-8")
    assert store.reload_if_changed() is False
    assert store.contract is not None
    assert store.status.using_last_valid
    assert "schema_version 9 is newer" in store.status.error


# -- state file --------------------------------------------------------------


def test_state_roundtrip(tmp_path):
    store = StateStore(tmp_path / "state.json")
    assert store.load() == {}
    sensor = KnownSensor(SensorIdentity(1, 3, 0x12345678), "2026-11-30T12:00:00", ("temperature",))
    store.save({sensor.identity: sensor})
    assert StateStore(tmp_path / "state.json").load() == {sensor.identity: sensor}


def test_state_migration(tmp_path):
    path = tmp_path / "state.json"
    path.write_text(json.dumps({"schema_version": 1, "devices": [[1, 3, 5]]}), encoding="utf-8")

    def v1_to_v2(data):
        data["sensors"] = [
            {"vid": v, "pid": p, "serial": s, "first_seen": "unknown"}
            for v, p, s in data.pop("devices")
        ]
        return ["devices list converted to sensors"]

    store = StateStore(path, current_version=2, migrations={1: v1_to_v2}, now=lambda: FIXED_NOW)
    sensors = store.load()
    assert SensorIdentity(1, 3, 5) in sensors
    assert path.with_name("state.json.bak-v1-20261130-120000").exists()
    assert json.loads(path.read_text(encoding="utf-8"))["schema_version"] == 2


def test_state_newer_version_is_not_overwritten(tmp_path):
    path = tmp_path / "state.json"
    path.write_text(json.dumps({"schema_version": 5, "sensors": []}), encoding="utf-8")
    before = path.read_bytes()
    store = StateStore(path)
    assert store.load() == {}
    assert store.read_only
    store.save({})
    assert path.read_bytes() == before


def test_state_corrupt_file_is_moved_aside(tmp_path):
    path = tmp_path / "state.json"
    path.write_text("{not json", encoding="utf-8")
    store = StateStore(path, now=lambda: FIXED_NOW)
    assert store.load() == {}
    assert path.with_name("state.json.corrupt-20261130-120000").exists()
