"""BridgeCore end to end without MQTT or hardware: discovery, states, availability."""

from __future__ import annotations

import json
import os
from datetime import UTC, datetime

import pytest

from sensorbus_bridge.contract import ContractStore
from sensorbus_bridge.core import BridgeCore, BridgeDefaults
from sensorbus_bridge.discovery import GatewayInfo
from sensorbus_bridge.ids import SensorIdentity
from sensorbus_bridge.state_store import StateStore

from conftest import dump_yaml, frame, hum, load_yaml, temp

GW = GatewayInfo(id="sensorbus_gw_a50285bi", name="Bus", serial_number="A50285BI")
S13 = SensorIdentity(1, 3, 0x12345678)
DISC_13 = "homeassistant/device/sensorbus_00000001_00000003_12345678/config"
AVAIL_13 = "sensorbus/sensor/00000001_00000003_12345678/availability"
TEMP_13 = "sensorbus/sensor/00000001_00000003_12345678/temperature"
HUM_13 = "sensorbus/sensor/00000001_00000003_12345678/humidity"
GW_AVAIL = "sensorbus/gateway/sensorbus_gw_a50285bi/availability"


def make_core(tmp_path, contract_file, clock, language="en") -> BridgeCore:
    store = ContractStore(contract_file)
    store.load()
    core = BridgeCore(
        contract_store=store,
        state_store=StateStore(tmp_path / "data" / "state.json"),
        gateway=GW,
        defaults=BridgeDefaults(),
        language=language,
        monotonic=clock,
        wall=lambda: datetime(2026, 11, 30, 12, 0, tzinfo=UTC),
    )
    core.start()
    return core


def messages(core) -> dict[str, str]:
    """Last payload per topic."""
    return {m.topic: m.payload for m in core.drain()}


@pytest.fixture
def core(tmp_path, contract_file, clock):
    c = make_core(tmp_path, contract_file, clock)
    c.on_port_state(True)
    c.drain()
    return c


def test_first_frame_creates_device(core):
    core.feed(frame(1, 3, 0x12345678, temp(23.5) + hum(47)))
    out = messages(core)
    discovery = json.loads(out[DISC_13])
    assert discovery["device"]["identifiers"] == ["sensorbus_00000001_00000003_12345678"]
    assert discovery["device"]["via_device"] == GW.id
    assert discovery["device"]["model_id"] == "1:3"
    assert discovery["device"]["serial_number"] == "12345678"
    assert discovery["device"]["model"] == "Temperature & humidity sensor"
    assert discovery["availability_mode"] == "all"
    assert [a["topic"] for a in discovery["availability"]] == [GW_AVAIL, AVAIL_13]
    temperature = discovery["components"]["temperature"]
    assert temperature["unique_id"] == "sensorbus_00000001_00000003_12345678_temperature"
    assert temperature["device_class"] == "temperature"
    assert "name" not in temperature
    assert temperature["unit_of_measurement"] == "°C"
    assert temperature["state_class"] == "measurement"
    assert temperature["suggested_display_precision"] == 1
    assert "expire_after" not in temperature
    assert out[AVAIL_13] == "online"
    assert out[TEMP_13] == "23.5"
    assert out[HUM_13] == "47"
    assert core.counters.valid == 1
    assert S13 in core.known_sensors


def test_device_names_follow_language(tmp_path, contract_file, clock):
    core = make_core(tmp_path, contract_file, clock, language="pl")
    core.on_port_state(True)
    core.feed(frame(1, 3, 0x12345678, temp(23.5) + hum(47)))
    discovery = json.loads(messages(core)[DISC_13])
    assert discovery["device"]["model"] == "Czujnik temperatury i wilgotności"
    assert discovery["device"]["name"] == "Czujnik temperatury i wilgotności 12345678"


def test_named_field_without_device_class(tmp_path, contract_file, clock):
    data = load_yaml(contract_file.read_text(encoding="utf-8"))
    data["profiles"][0]["fields"].append(
        {
            "key": "dew_point_raw",
            "type": "int16",
            "name": {"en": "Dew point raw", "pl": "Punkt rosy"},
        }
    )
    contract_file.write_text(dump_yaml(data), encoding="utf-8")
    core = make_core(tmp_path, contract_file, clock, language="pl")
    core.on_port_state(True)
    core.feed(frame(1, 1, 1, temp(20) + (5).to_bytes(2, "little")))
    discovery = json.loads(
        messages(core)["homeassistant/device/sensorbus_00000001_00000001_00000001/config"]
    )
    assert discovery["components"]["dew_point_raw"]["name"] == "Punkt rosy"
    assert "device_class" not in discovery["components"]["dew_point_raw"]


def test_on_change_policy_applied(core, clock):
    core.feed(frame(1, 3, 0x12345678, temp(23.5) + hum(47)))
    core.drain()
    clock.advance(10)
    core.feed(frame(1, 3, 0x12345678, temp(23.6) + hum(47)))  # below both deadbands
    assert messages(core) == {}
    clock.advance(10)
    core.feed(frame(1, 3, 0x12345678, temp(23.7) + hum(48)))
    assert messages(core) == {TEMP_13: "23.7", HUM_13: "48"}


def test_counters_and_unknown(core, clock):
    core.feed(b"garbage" + frame(9, 9, 1, b"\x00") + frame(1, 3, 1, temp(1)))  # 2nd: bad length
    assert core.counters.unknown == 1
    assert core.counters.invalid == 1
    assert core.counters.valid == 0
    core.drain()
    clock.advance(BridgeCore.DIAGNOSTICS_INTERVAL)
    core.tick()
    out = messages(core)
    assert out["sensorbus/gateway/sensorbus_gw_a50285bi/frames_unknown"] == "1"
    assert out["sensorbus/gateway/sensorbus_gw_a50285bi/frames_invalid"] == "1"
    # Unchanged diagnostics are not sent again.
    assert "sensorbus/gateway/sensorbus_gw_a50285bi/last_frame" not in out
    assert "sensorbus/gateway/sensorbus_gw_a50285bi/port" not in out
    assert not any(t.startswith("homeassistant/device/sensorbus_00000009") for t in out)


def test_diagnostics_rate_limited_but_port_immediate(core, clock):
    valid = "sensorbus/gateway/sensorbus_gw_a50285bi/frames_valid"
    last = "sensorbus/gateway/sensorbus_gw_a50285bi/last_frame"
    port = "sensorbus/gateway/sensorbus_gw_a50285bi/port"
    for _ in range(5):  # frames every 10 s for 50 s
        clock.advance(10)
        core.feed(frame(1, 1, 1, temp(20)))
        core.tick()
    out = messages(core)
    assert valid not in out
    assert last not in out
    clock.advance(10)  # 60 s since the last diagnostics update
    core.tick()
    out = messages(core)
    assert out[valid] == "5"
    assert last in out
    core.on_port_state(False)  # not rate limited
    assert messages(core)[port] == "OFF"


def test_out_of_range_not_published_but_sensor_online(core):
    core.feed(frame(1, 3, 0x12345678, temp(99.0) + hum(47)))
    out = messages(core)
    assert TEMP_13 not in out
    assert out[HUM_13] == "47"
    assert out[AVAIL_13] == "online"
    assert core.counters.valid == 1


def test_sensor_goes_offline_after_timeout(core, clock):
    core.feed(frame(1, 3, 0x12345678, temp(20) + hum(40)))
    core.drain()
    clock.advance(29)
    core.tick()
    assert AVAIL_13 not in messages(core)
    clock.advance(1)
    core.tick()
    assert messages(core)[AVAIL_13] == "offline"
    core.feed(frame(1, 3, 0x12345678, temp(20) + hum(40)))
    assert messages(core)[AVAIL_13] == "online"


def test_port_loss_marks_gateway_and_sensors(core):
    core.feed(frame(1, 3, 0x12345678, temp(20) + hum(40)))
    core.drain()
    core.on_port_state(False)
    out = messages(core)
    assert out[GW_AVAIL] == "port_lost"
    assert out[AVAIL_13] == "offline"
    assert out["sensorbus/gateway/sensorbus_gw_a50285bi/port"] == "OFF"
    core.on_port_state(True)
    out = messages(core)
    assert out[GW_AVAIL] == "online"
    assert AVAIL_13 not in out  # back only with its next frame


def test_gateway_discovery_diagnostics(core):
    core.publish_all()
    out = messages(core)
    gw = json.loads(out["homeassistant/device/sensorbus_gw_a50285bi/config"])
    assert gw["device"]["serial_number"] == "A50285BI"
    assert set(gw["components"]) == {
        "port",
        "frames_valid",
        "frames_invalid",
        "frames_unknown",
        "last_frame",
        "known_sensors",
        "contract",
    }
    assert all(c["entity_category"] == "diagnostic" for c in gw["components"].values())
    assert gw["components"]["last_frame"]["enabled_by_default"] is False
    assert all(
        "enabled_by_default" not in c for k, c in gw["components"].items() if k != "last_frame"
    )
    assert "'offline'" in gw["availability"][0]["value_template"]
    assert out["sensorbus/gateway/sensorbus_gw_a50285bi/contract"] == "ok"
    assert (
        json.loads(out["sensorbus/gateway/sensorbus_gw_a50285bi/contract/attributes"])["error"]
        is None
    )


def test_restart_restores_discovery_and_starts_offline(tmp_path, contract_file, clock):
    first = make_core(tmp_path, contract_file, clock)
    first.on_port_state(True)
    first.feed(frame(1, 3, 0x12345678, temp(20) + hum(40)))

    second = make_core(tmp_path, contract_file, clock)
    second.publish_all()
    out = messages(second)
    assert DISC_13 in out
    assert out[AVAIL_13] == "offline"
    assert out[GW_AVAIL] == "port_lost"  # port not opened yet
    assert out["sensorbus/gateway/sensorbus_gw_a50285bi/known_sensors"] == "1"


def test_ha_birth_republishes_discovery(core):
    core.feed(frame(1, 3, 0x12345678, temp(20) + hum(40)))
    core.drain()
    core.on_ha_birth()
    out = messages(core)
    assert DISC_13 in out
    assert "homeassistant/device/sensorbus_gw_a50285bi/config" in out


def test_device_deleted_in_ha_is_forgotten(core):
    core.feed(frame(1, 3, 0x12345678, temp(20) + hum(40)))
    core.drain()
    core.on_discovery_message(DISC_13, b"{}")  # our own retained config: ignored
    assert S13 in core.known_sensors
    core.on_discovery_message(DISC_13, b"")
    assert S13 not in core.known_sensors
    out = messages(core)
    assert out[AVAIL_13] == ""
    assert out[TEMP_13] == ""
    core.feed(frame(1, 3, 0x12345678, temp(20) + hum(40)))
    assert DISC_13 in messages(core)


def test_contract_change_republishes_and_removes_fields(tmp_path, contract_file, clock):
    core = make_core(tmp_path, contract_file, clock)
    core.on_port_state(True)
    core.feed(frame(1, 3, 0x12345678, temp(20) + hum(40)))
    core.drain()

    data = load_yaml(contract_file.read_text(encoding="utf-8"))
    data["profiles"][2]["fields"][1]["ignore"] = True
    contract_file.write_text(dump_yaml(data), encoding="utf-8")
    os.utime(contract_file, ns=(7, 7))
    activated = core.contract_store.reload_if_changed()
    assert activated
    core.contract_updated(activated)
    discovery = json.loads(messages(core)[DISC_13])
    assert discovery["components"]["humidity"] == {"platform": "sensor"}
    assert "temperature" in discovery["components"]


def test_invalid_contract_change_reports_error(tmp_path, contract_file, clock):
    core = make_core(tmp_path, contract_file, clock)
    contract_file.write_text("schema_version: [", encoding="utf-8")
    os.utime(contract_file, ns=(8, 8))
    activated = core.contract_store.reload_if_changed()
    core.contract_updated(activated)
    out = messages(core)
    assert out["sensorbus/gateway/sensorbus_gw_a50285bi/contract"] == "error"
    attributes = json.loads(out["sensorbus/gateway/sensorbus_gw_a50285bi/contract/attributes"])
    assert attributes["using_last_valid_contract"] is True
    # Decoding continues with the last valid contract.
    core.on_port_state(True)
    core.feed(frame(1, 1, 1, temp(5)))
    assert core.counters.valid == 1


def test_no_contract_no_decoding(tmp_path, contract_file, clock):
    contract_file.write_text(
        contract_file.read_text(encoding="utf-8").replace("schema_version: 1", "schema_version: 2"),
        encoding="utf-8",
    )
    core = make_core(tmp_path, contract_file, clock)
    core.on_port_state(True)
    core.feed(frame(1, 1, 1, temp(5)))
    assert core.counters.valid == 0
    core.publish_all()
    assert messages(core)["sensorbus/gateway/sensorbus_gw_a50285bi/contract"] == "error"


def test_min_interval_timer_via_tick(tmp_path, contract_file, clock):
    data = load_yaml(contract_file.read_text(encoding="utf-8"))
    data["profiles"][0]["publish"] = {"mode": "every", "min_interval": 30}
    contract_file.write_text(dump_yaml(data), encoding="utf-8")
    core = make_core(tmp_path, contract_file, clock)
    core.on_port_state(True)
    topic = "sensorbus/sensor/00000001_00000001_00000001/temperature"
    core.feed(frame(1, 1, 1, temp(20)))
    assert messages(core)[topic] == "20.0"
    clock.advance(10)
    core.feed(frame(1, 1, 1, temp(21)))
    clock.advance(10)
    core.feed(frame(1, 1, 1, temp(22)))
    assert topic not in messages(core)
    clock.advance(10)
    core.tick()
    assert messages(core)[topic] == "22.0"
