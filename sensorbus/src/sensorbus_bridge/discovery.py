"""Home Assistant MQTT device-based discovery payloads (SPEC section 5.1).

One retained message per device (``homeassistant/device/<id>/config``) carries
the device, origin, availability and all of its entities (components).
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from typing import Any

from . import PROJECT_URL, __version__
from .contract.model import Profile
from .i18n import localize
from .ids import (
    GATEWAY_OFFLINE,
    GATEWAY_ONLINE,
    SensorIdentity,
    Topics,
    entity_unique_id,
)

ORIGIN = {"name": "Sensor Bus Bridge", "sw_version": __version__, "support_url": PROJECT_URL}

# Sensor entities: available only when the gateway reports "online" (bridge up
# and serial port open) AND the sensor itself is online.
SENSOR_GATEWAY_TEMPLATE = "{{ 'online' if value == '" + GATEWAY_ONLINE + "' else 'offline' }}"
# Gateway diagnostics: unavailable only when the bridge itself is gone (LWT),
# so they can still show a lost serial port.
GATEWAY_DIAG_TEMPLATE = "{{ 'offline' if value == '" + GATEWAY_OFFLINE + "' else 'online' }}"


@dataclass(frozen=True, slots=True)
class GatewayInfo:
    id: str
    name: str
    serial_number: str | None = None
    manufacturer: str | None = None
    model: str | None = None


# Gateway diagnostic entities: key -> (platform, extra config, {lang: name})
GATEWAY_ENTITIES: dict[str, tuple[str, dict[str, Any], dict[str, str]]] = {
    "port": (
        "binary_sensor",
        {"device_class": "connectivity", "payload_on": "ON", "payload_off": "OFF"},
        {"en": "Serial port", "pl": "Port szeregowy"},
    ),
    "frames_valid": (
        "sensor",
        {"state_class": "total_increasing", "icon": "mdi:check-circle-outline"},
        {"en": "Valid frames", "pl": "Poprawne ramki"},
    ),
    "frames_invalid": (
        "sensor",
        {"state_class": "total_increasing", "icon": "mdi:alert-circle-outline"},
        {"en": "Invalid frames", "pl": "Błędne ramki"},
    ),
    "frames_unknown": (
        "sensor",
        {"state_class": "total_increasing", "icon": "mdi:help-circle-outline"},
        {"en": "Frames from unknown sensors", "pl": "Ramki od nieznanych czujników"},
    ),
    "last_frame": (
        "sensor",
        # Disabled by default: a timestamp that changes every minute would fill the
        # Home Assistant logbook and history. Users can enable it when diagnosing.
        {"device_class": "timestamp", "enabled_by_default": False},
        {"en": "Last valid frame", "pl": "Ostatnia poprawna ramka"},
    ),
    "known_sensors": (
        "sensor",
        {"state_class": "measurement", "icon": "mdi:counter"},
        {"en": "Known sensors", "pl": "Znane czujniki"},
    ),
    "contract": (
        "sensor",
        {"device_class": "enum", "options": ["ok", "error"], "icon": "mdi:file-document-check"},
        {"en": "Contract", "pl": "Kontrakt"},
    ),
}

GATEWAY_DEFAULT_MODEL = {
    "en": "USB-UART sensor bus gateway",
    "pl": "Bramka magistrali czujników USB-UART",
}


def sensor_device_name(identity: SensorIdentity, profile: Profile, language: str | None) -> str:
    return f"{localize(profile.model, language)} {identity.serial_text}"


def sensor_discovery(
    identity: SensorIdentity,
    profile: Profile,
    *,
    gateway_id: str,
    language: str | None,
    removed_keys: Iterable[str] = (),
) -> tuple[str, dict[str, Any]]:
    device_id = identity.device_id
    components: dict[str, dict[str, Any]] = {}
    for field in profile.published_fields:
        component: dict[str, Any] = {
            "platform": "sensor",
            "unique_id": entity_unique_id(device_id, field.key),
            "state_topic": Topics.sensor_state(identity, field.key),
            "suggested_display_precision": field.precision,
        }
        if field.device_class is not None:
            # No "name": Home Assistant names the entity after its device class,
            # translated to the system language.
            component["device_class"] = field.device_class
        else:
            assert field.name is not None
            component["name"] = localize(field.name, language)
        if field.unit is not None:
            component["unit_of_measurement"] = field.unit
        if field.state_class is not None:
            component["state_class"] = field.state_class
        components[field.key] = component
    for key in removed_keys:
        if key not in components:
            components[key] = {"platform": "sensor"}

    payload: dict[str, Any] = {
        "device": {
            "identifiers": [device_id],
            "name": sensor_device_name(identity, profile, language),
            "manufacturer": localize(profile.manufacturer, language),
            "model": localize(profile.model, language),
            "model_id": identity.model_id,
            "serial_number": identity.serial_text,
            "via_device": gateway_id,
        },
        "origin": ORIGIN,
        "availability": [
            {
                "topic": Topics.gateway_availability(gateway_id),
                "value_template": SENSOR_GATEWAY_TEMPLATE,
            },
            {"topic": Topics.sensor_availability(identity)},
        ],
        "availability_mode": "all",
        "components": components,
        "qos": 1,
    }
    return Topics.discovery(device_id), payload


def gateway_discovery(gateway: GatewayInfo, language: str | None) -> tuple[str, dict[str, Any]]:
    components: dict[str, dict[str, Any]] = {}
    for key, (platform, extra, names) in GATEWAY_ENTITIES.items():
        component: dict[str, Any] = {
            "platform": platform,
            "unique_id": entity_unique_id(gateway.id, key),
            "name": localize(names, language),
            "state_topic": Topics.gateway_state(gateway.id, key),
            "entity_category": "diagnostic",
            **extra,
        }
        if key == "contract":
            component["json_attributes_topic"] = Topics.gateway_attributes(gateway.id, key)
        components[key] = component

    device: dict[str, Any] = {
        "identifiers": [gateway.id],
        "name": gateway.name,
        "manufacturer": gateway.manufacturer or "Sensor Bus",
        "model": gateway.model or localize(GATEWAY_DEFAULT_MODEL, language),
        "sw_version": __version__,
    }
    if gateway.serial_number:
        device["serial_number"] = gateway.serial_number
    payload: dict[str, Any] = {
        "device": device,
        "origin": ORIGIN,
        "availability": [
            {
                "topic": Topics.gateway_availability(gateway.id),
                "value_template": GATEWAY_DIAG_TEMPLATE,
            }
        ],
        "components": components,
        "qos": 1,
    }
    return Topics.discovery(gateway.id), payload
