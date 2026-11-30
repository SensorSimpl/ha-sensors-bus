"""Decoder: ranges, unknown VID/PID, ignored fields, endianness."""

from __future__ import annotations

from sensorbus_bridge.contract import parse_contract
from sensorbus_bridge.decoder import Reading, UnknownProfile, decode, scale_value

from conftest import hum, payload, temp


def test_value_above_max_is_not_published(contract):
    reading = decode(payload(1, 3, 1, temp(90.0) + hum(50)), contract)
    assert isinstance(reading, Reading)
    assert reading.values == {"humidity": 50}
    assert reading.out_of_range == (("temperature", 90.0, -40.0, 85.0),)


def test_value_below_min_is_not_published(contract):
    reading = decode(payload(1, 1, 1, temp(-40.1)), contract)
    assert isinstance(reading, Reading)
    assert reading.values == {}
    assert reading.out_of_range[0][0] == "temperature"


def test_boundary_values_are_published(contract):
    reading = decode(payload(1, 3, 1, temp(-40.0) + hum(100)), contract)
    assert isinstance(reading, Reading)
    assert reading.values == {"temperature": -40.0, "humidity": 100}


def test_unknown_vid_pid(contract):
    result = decode(payload(7, 9, 0xABCDEF01, b"\x01\x02"), contract)
    assert isinstance(result, UnknownProfile)
    assert (result.identity.vid, result.identity.pid) == (7, 9)
    assert result.identity.serial == 0xABCDEF01
    assert result.payload.startswith("07000000")


def test_ignored_field_and_big_endian(default_data):
    default_data["framing"]["endianness"] = "big"
    default_data["profiles"][0]["fields"].insert(
        0, {"key": "reserved", "type": "uint8", "ignore": True}
    )
    contract, _ = parse_contract(default_data)
    raw = (1).to_bytes(4, "big") + (1).to_bytes(4, "big") + (5).to_bytes(4, "big")
    raw += b"\xff" + (-55).to_bytes(2, "big", signed=True)
    reading = decode(raw.hex().upper().encode(), contract)
    assert isinstance(reading, Reading)
    assert reading.values == {"temperature": -5.5}


def test_scale_value_rounding():
    assert scale_value(235, 0.1, 1) == 23.5
    assert scale_value(3, 0.1, 1) == 0.3  # not 0.30000000000000004
    assert scale_value(47, 1.0, 0) == 47
    assert isinstance(scale_value(47, 1.0, 0), int)
