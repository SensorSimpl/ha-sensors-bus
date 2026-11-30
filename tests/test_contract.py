"""Contract validation and the contract store (SPEC section 3)."""

from __future__ import annotations

import os

import pytest

from sensorbus_bridge.contract import ContractError, ContractStore, parse_contract

from conftest import dump_yaml, load_yaml


def errors_of(data) -> list[str]:
    with pytest.raises(ContractError) as info:
        parse_contract(data)
    return info.value.issues


def test_default_contract_is_valid(contract):
    assert set(contract.profiles) == {(1, 1), (1, 2), (1, 3)}
    assert contract.header_size == 12
    profile = contract.profile(1, 3)
    assert [f.key for f in profile.fields] == ["temperature", "humidity"]
    assert profile.fields[0].precision == 1
    assert profile.fields[1].precision == 0
    assert profile.report_interval == 10
    assert profile.missed_reports == 3
    assert profile.fields[0].publish.deadband == 0.2
    assert profile.model == {
        "en": "Temperature & humidity sensor",
        "pl": "Czujnik temperatury i wilgotności",
    }


def test_missing_and_unknown_top_level_keys(default_data):
    del default_data["framing"]
    default_data["profilez"] = []
    issues = errors_of(default_data)
    assert any(i.startswith("framing: required key is missing") for i in issues)
    assert any(i.startswith("profilez: unknown key") for i in issues)


def test_wrong_types_report_paths(default_data):
    default_data["framing"]["max_payload_chars"] = "many"
    default_data["profiles"][2]["fields"][0]["type"] = "float"
    default_data["profiles"][1]["vid"] = True
    issues = errors_of(default_data)
    assert "framing.max_payload_chars: expected an integer, got string" in issues
    assert any(
        i.startswith("profiles[2 (1/3)].fields[0 (temperature)].type: invalid value 'float'")
        for i in issues
    )
    assert any(i.startswith("profiles[1 (True/2)].vid: expected an integer") for i in issues)


def test_typo_in_field_key_is_an_error(default_data):
    default_data["profiles"][0]["fields"][0]["devcie_class"] = "temperature"
    issues = errors_of(default_data)
    assert any("devcie_class: unknown key" in i for i in issues)


def test_device_class_unit_mismatch(default_data):
    default_data["profiles"][1]["fields"][0]["unit"] = "%RH"
    issues = errors_of(default_data)
    assert len(issues) == 1
    assert issues[0].startswith("profiles[1 (1/2)].fields[0 (humidity)].unit: unit '%RH'")
    assert "allowed: '%'" in issues[0]


def test_unknown_device_class(default_data):
    default_data["profiles"][0]["fields"][0]["device_class"] = "temprature"
    issues = errors_of(default_data)
    assert any("'temprature' is not a Home Assistant sensor device class" in i for i in issues)


def test_non_numeric_device_class_is_rejected(default_data):
    default_data["profiles"][0]["fields"][0]["device_class"] = "timestamp"
    default_data["profiles"][0]["fields"][0].pop("unit")
    assert any(
        "not a Home Assistant sensor device class usable" in i for i in errors_of(default_data)
    )


def test_state_class_incompatible_with_device_class(default_data):
    default_data["profiles"][0]["fields"][0]["state_class"] = "total_increasing"
    issues = errors_of(default_data)
    assert any(
        "state_class 'total_increasing' is not valid for device_class 'temperature'" in i
        for i in issues
    )


def test_name_with_device_class_is_a_warning(default_data):
    default_data["profiles"][0]["fields"][0]["name"] = "Temp"
    contract, warnings = parse_contract(default_data)
    assert warnings == [
        "profiles[0 (1/1)].fields[0 (temperature)].name: ignored: fields with a device_class "
        "are named by Home Assistant"
    ]
    assert contract.profile(1, 1).fields[0].name is None


def test_field_without_device_class_requires_name(default_data):
    field = default_data["profiles"][0]["fields"][0]
    del field["device_class"]
    issues = errors_of(default_data)
    assert issues == [
        "profiles[0 (1/1)].fields[0 (temperature)]: a field without device_class requires 'name'"
    ]
    field["name"] = {"en": "Raw temperature", "pl": "Surowa temperatura"}
    contract, warnings = parse_contract(default_data)
    assert contract.profile(1, 1).fields[0].name["pl"] == "Surowa temperatura"
    assert warnings == []


def test_language_mapping_without_en_is_an_error(default_data):
    default_data["profiles"][0]["model"] = {"pl": "Czujnik"}
    issues = errors_of(default_data)
    assert issues == ["profiles[0 (1/1)].model: language mapping must contain the 'en' key"]


def test_marker_with_payload_characters_is_rejected(default_data):
    default_data["framing"]["start"] = "41AD"  # 0x41 == 'A'
    issues = errors_of(default_data)
    assert any(i.startswith("framing.start: marker contains bytes 0x41") for i in issues)


def test_profile_longer_than_max_payload(default_data):
    default_data["framing"]["max_payload_chars"] = 28
    issues = errors_of(default_data)
    assert issues == [
        "profiles[2 (1/3)]: payload needs 30 characters, more than framing.max_payload_chars (28)"
    ]


def test_min_greater_than_max(default_data):
    default_data["profiles"][0]["fields"][0]["min"] = 100
    assert any("min (100) is greater than max (85)" in i for i in errors_of(default_data))


def test_duplicate_profile_and_field(default_data):
    default_data["profiles"].append(default_data["profiles"][0])
    default_data["profiles"][2]["fields"].append(
        {"key": "humidity", "type": "uint8", "device_class": "humidity", "unit": "%"}
    )
    issues = errors_of(default_data)
    assert any("duplicate profile for VID/PID 1/1" in i for i in issues)
    assert any("duplicate field key 'humidity'" in i for i in issues)


def test_header_requires_all_keys(default_data):
    default_data["header"] = [{"key": "vid", "type": "uint32"}, {"key": "pid", "type": "uint32"}]
    assert errors_of(default_data) == ["header: missing header keys: serial"]


def test_overrides(default_data):
    default_data["overrides"] = [
        {"vid": 1, "pid": 3, "serial": 0x12345678, "report_interval": 60},
        {"vid": 1, "pid": 3, "serial": "0xABCDEF01", "missed_reports": 5},
        {"vid": 9, "pid": 9, "serial": 1, "report_interval": 5},
    ]
    contract, warnings = parse_contract(default_data)
    assert contract.override(1, 3, 0x12345678).report_interval == 60
    assert contract.override(1, 3, 0xABCDEF01).missed_reports == 5
    assert warnings == ["overrides[2]: no profile for VID/PID 9/9; override has no effect"]


def test_hex_serial_literal_in_yaml():
    from sensorbus_bridge.contract.loader import default_contract_text

    text = default_contract_text().replace(
        "overrides: []",
        "overrides:\n  - { vid: 1, pid: 3, serial: 0x12345678, report_interval: 60 }",
    )
    contract, _ = parse_contract(load_yaml(text))
    assert (1, 3, 0x12345678) in contract.overrides


# -- ContractStore -----------------------------------------------------------


def test_store_creates_default_contract(tmp_path):
    store = ContractStore(tmp_path / "cfg" / "contract.yaml")
    assert store.ensure_exists() is True
    assert store.ensure_exists() is False
    assert store.load() is True
    assert store.status.ok
    assert len(store.contract.profiles) == 3


def test_store_keeps_last_valid_contract_after_bad_change(contract_file):
    store = ContractStore(contract_file)
    assert store.load() is True
    good = store.contract

    data = load_yaml(contract_file.read_text(encoding="utf-8"))
    data["profiles"][1]["fields"][0]["unit"] = "%RH"
    contract_file.write_text(dump_yaml(data), encoding="utf-8")
    os.utime(contract_file, ns=(1, 1))  # make sure the change is detected

    assert store.reload_if_changed() is False
    assert store.contract is good
    assert not store.status.ok
    assert store.status.using_last_valid
    assert "profiles[1 (1/2)].fields[0 (humidity)].unit" in store.status.error
    attributes = store.status.attributes()
    assert attributes["using_last_valid_contract"] is True

    # Unchanged broken file: no reload attempt, status stays.
    assert store.reload_if_changed() is False

    # Fixing the file activates the new contract.
    data["profiles"][1]["fields"][0]["unit"] = "%"
    data["profiles"][1]["report_interval"] = 30
    contract_file.write_text(dump_yaml(data), encoding="utf-8")
    os.utime(contract_file, ns=(2, 2))
    assert store.reload_if_changed() is True
    assert store.status.ok
    assert store.contract.profile(1, 2).report_interval == 30


def test_store_yaml_syntax_error(contract_file):
    contract_file.write_text("schema_version: 1\nframing: [unclosed\n", encoding="utf-8")
    store = ContractStore(contract_file)
    assert store.load() is False
    assert store.contract is None
    assert store.status.error.startswith("YAML syntax error")
    assert not store.status.using_last_valid


def test_store_reload_without_change(contract_file):
    store = ContractStore(contract_file)
    store.load()
    assert store.reload_if_changed() is False
    # Touching the file without changing content does not reload.
    os.utime(contract_file, ns=(5, 5))
    assert store.reload_if_changed() is False
