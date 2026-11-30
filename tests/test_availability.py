"""Availability (SPEC 6): timeouts from layers and online/offline transitions."""

from __future__ import annotations

from sensorbus_bridge.availability import (
    AvailabilityDefaults,
    AvailabilityTracker,
    resolve_timeout,
)
from sensorbus_bridge.contract import parse_contract
from sensorbus_bridge.ids import SensorIdentity

DEFAULTS = AvailabilityDefaults(report_interval=20, missed_reports=5)
SENSOR = SensorIdentity(1, 3, 0x12345678)


def test_timeout_from_profile(contract):
    assert resolve_timeout(SENSOR, contract.profile(1, 3), contract, DEFAULTS) == 30


def test_timeout_from_options_when_profile_has_none(default_data):
    del default_data["profiles"][2]["report_interval"]
    del default_data["profiles"][2]["missed_reports"]
    contract, _ = parse_contract(default_data)
    assert resolve_timeout(SENSOR, contract.profile(1, 3), contract, DEFAULTS) == 100


def test_override_wins_per_setting(default_data):
    default_data["overrides"] = [{"vid": 1, "pid": 3, "serial": 0x12345678, "report_interval": 60}]
    contract, _ = parse_contract(default_data)
    # report_interval from the override, missed_reports from the profile.
    assert resolve_timeout(SENSOR, contract.profile(1, 3), contract, DEFAULTS) == 180
    other = SensorIdentity(1, 3, 1)
    assert resolve_timeout(other, contract.profile(1, 3), contract, DEFAULTS) == 30


def test_mixed_layers(default_data):
    del default_data["profiles"][2]["missed_reports"]
    default_data["overrides"] = [{"vid": 1, "pid": 3, "serial": 0x12345678, "report_interval": 7}]
    contract, _ = parse_contract(default_data)
    # override report_interval (7) x options missed_reports (5)
    assert resolve_timeout(SENSOR, contract.profile(1, 3), contract, DEFAULTS) == 35


def test_transitions():
    tracker = AvailabilityTracker()
    tracker.register(SENSOR, timeout=30)
    assert not tracker.is_online(SENSOR)  # known sensors start offline
    assert tracker.frame_received(SENSOR, 0) is True
    assert tracker.frame_received(SENSOR, 10) is False
    assert tracker.expire(39) == []
    assert tracker.expire(40) == [SENSOR]
    assert not tracker.is_online(SENSOR)
    assert tracker.expire(100) == []  # reported only once
    assert tracker.frame_received(SENSOR, 101) is True  # first valid frame -> online


def test_set_all_offline():
    tracker = AvailabilityTracker()
    other = SensorIdentity(1, 1, 1)
    tracker.register(SENSOR, 30)
    tracker.register(other, 30)
    tracker.frame_received(SENSOR, 0)
    assert tracker.set_all_offline() == [SENSOR]
    assert not tracker.is_online(SENSOR)
