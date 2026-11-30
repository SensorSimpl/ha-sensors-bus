"""Identifiers and MQTT topics.

The device identifier and entity unique_id schemes below are FROZEN: changing
them breaks entity history in Home Assistant and requires a MAJOR release with a
migration (SPEC section 10.1).
"""

from __future__ import annotations

import re
from dataclasses import dataclass

ID_PREFIX = "sensorbus"
BASE_TOPIC = "sensorbus"
DISCOVERY_PREFIX = "homeassistant"
HA_STATUS_TOPIC = f"{DISCOVERY_PREFIX}/status"
DEVICE_DISCOVERY_WILDCARD = f"{DISCOVERY_PREFIX}/device/+/config"

GATEWAY_ONLINE = "online"
GATEWAY_PORT_LOST = "port_lost"
GATEWAY_OFFLINE = "offline"  # MQTT last will
SENSOR_ONLINE = "online"
SENSOR_OFFLINE = "offline"


@dataclass(frozen=True, slots=True, order=True)
class SensorIdentity:
    vid: int
    pid: int
    serial: int

    @property
    def topic_id(self) -> str:
        return f"{self.vid:08x}_{self.pid:08x}_{self.serial:08x}"

    @property
    def device_id(self) -> str:
        """Home Assistant device identifier (frozen scheme)."""
        return f"{ID_PREFIX}_{self.topic_id}"

    @property
    def serial_text(self) -> str:
        return f"{self.serial:08X}"

    @property
    def model_id(self) -> str:
        return f"{self.vid}:{self.pid}"

    def __str__(self) -> str:
        return f"{self.vid}/{self.pid}/{self.serial_text}"


def entity_unique_id(device_id: str, key: str) -> str:
    """Entity unique_id (frozen scheme)."""
    return f"{device_id}_{key}"


def slugify(text: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "_", text.strip().lower()).strip("_")
    return slug or "default"


def gateway_id(adapter_serial: str | None, gateway_name: str) -> str:
    """Gateway device identifier (frozen scheme)."""
    source = adapter_serial if adapter_serial else gateway_name
    return f"{ID_PREFIX}_gw_{slugify(source)}"


def device_id_from_discovery_topic(topic: str) -> str | None:
    parts = topic.split("/")
    if (
        len(parts) == 4
        and parts[0] == DISCOVERY_PREFIX
        and parts[1] == "device"
        and parts[3] == "config"
    ):
        return parts[2]
    return None


class Topics:
    """MQTT topic layout."""

    @staticmethod
    def discovery(device_id: str) -> str:
        return f"{DISCOVERY_PREFIX}/device/{device_id}/config"

    @staticmethod
    def gateway_availability(gw_id: str) -> str:
        return f"{BASE_TOPIC}/gateway/{gw_id}/availability"

    @staticmethod
    def gateway_state(gw_id: str, key: str) -> str:
        return f"{BASE_TOPIC}/gateway/{gw_id}/{key}"

    @staticmethod
    def gateway_attributes(gw_id: str, key: str) -> str:
        return f"{BASE_TOPIC}/gateway/{gw_id}/{key}/attributes"

    @staticmethod
    def sensor_availability(identity: SensorIdentity) -> str:
        return f"{BASE_TOPIC}/sensor/{identity.topic_id}/availability"

    @staticmethod
    def sensor_state(identity: SensorIdentity, key: str) -> str:
        return f"{BASE_TOPIC}/sensor/{identity.topic_id}/{key}"
