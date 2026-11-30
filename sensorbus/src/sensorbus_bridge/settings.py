"""Add-on options, Supervisor services and Home Assistant language."""

from __future__ import annotations

import asyncio
import json
import logging
import os
import urllib.error
import urllib.request
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .availability import AvailabilityDefaults
from .policy import EffectivePolicy

_LOGGER = logging.getLogger(__name__)

SUPERVISOR_URL = "http://supervisor"
# How long to wait at start-up for Home Assistant Core to report its language.
LANGUAGE_WAIT_TIMEOUT = 120.0  # s
LANGUAGE_WAIT_INTERVAL = 5.0  # s


@dataclass(frozen=True, slots=True)
class MqttConfig:
    host: str
    port: int = 1883
    username: str | None = None
    password: str | None = None


@dataclass(frozen=True, slots=True)
class SerialConfig:
    port: str
    baudrate: int = 115200
    data_bits: int = 8
    parity: str = "none"  # none | even | odd
    stop_bits: int = 1


@dataclass(frozen=True, slots=True)
class Settings:
    serial: SerialConfig
    gateway_name: str
    mqtt_override: MqttConfig | None
    log_level: str
    availability: AvailabilityDefaults
    policy: EffectivePolicy
    config_dir: Path
    data_dir: Path


def _optional_str(options: dict[str, Any], key: str) -> str | None:
    value = options.get(key)
    if value is None:
        return None
    text = str(value).strip()
    return text or None


def settings_from_options(options: dict[str, Any], *, config_dir: Path, data_dir: Path) -> Settings:
    mqtt_host = _optional_str(options, "mqtt_host")
    mqtt_override = None
    if mqtt_host:
        mqtt_override = MqttConfig(
            host=mqtt_host,
            port=int(options.get("mqtt_port") or 1883),
            username=_optional_str(options, "mqtt_username"),
            password=_optional_str(options, "mqtt_password"),
        )
    return Settings(
        serial=SerialConfig(
            port=str(options.get("serial_port") or ""),
            baudrate=int(options.get("baudrate", 115200)),
            data_bits=int(options.get("data_bits", 8)),
            parity=str(options.get("parity", "none")),
            stop_bits=int(options.get("stop_bits", 1)),
        ),
        gateway_name=str(options.get("gateway_name") or "Sensor bus gateway"),
        mqtt_override=mqtt_override,
        log_level=str(options.get("log_level", "info")),
        availability=AvailabilityDefaults(
            report_interval=float(options.get("report_interval", 10)),
            missed_reports=int(options.get("missed_reports", 3)),
        ),
        policy=EffectivePolicy(
            mode=str(options.get("publish_mode", "on_change")),
            deadband=float(options.get("publish_deadband", 0)),
            max_interval=float(options.get("publish_max_interval", 300)),
            min_interval=float(options.get("publish_min_interval", 0)),
        ),
        config_dir=config_dir,
        data_dir=data_dir,
    )


def load_options(path: Path) -> dict[str, Any]:
    if not path.exists():
        _LOGGER.warning("Options file %s not found, using defaults", path)
        return {}
    return json.loads(path.read_text(encoding="utf-8"))


class Supervisor:
    """Minimal Supervisor API client (only what the bridge needs)."""

    def __init__(self, token: str | None = None, base_url: str = SUPERVISOR_URL) -> None:
        self.token = token if token is not None else os.environ.get("SUPERVISOR_TOKEN")
        self.base_url = base_url

    @property
    def available(self) -> bool:
        return bool(self.token)

    def _get(self, path: str) -> Any:
        request = urllib.request.Request(
            f"{self.base_url}{path}",
            headers={"Authorization": f"Bearer {self.token}"},
        )
        with urllib.request.urlopen(request, timeout=10) as response:
            return json.loads(response.read().decode("utf-8"))

    async def get(self, path: str) -> Any:
        return await asyncio.to_thread(self._get, path)

    async def mqtt_service(self) -> MqttConfig | None:
        if not self.available:
            return None
        try:
            body = await self.get("/services/mqtt")
        except (urllib.error.URLError, OSError, ValueError) as err:
            _LOGGER.error("Cannot get MQTT service from the Supervisor: %s", err)
            return None
        data = body.get("data") or {}
        if not data.get("host"):
            return None
        return MqttConfig(
            host=str(data["host"]),
            port=int(data.get("port") or 1883),
            username=data.get("username") or None,
            password=data.get("password") or None,
        )

    async def ha_language(self, *, log_errors: bool = True) -> str | None:
        if not self.available:
            return None
        try:
            body = await self.get("/core/api/config")
        except (urllib.error.URLError, OSError, ValueError) as err:
            if log_errors:
                _LOGGER.warning("Cannot read the Home Assistant language: %s", err)
            else:
                _LOGGER.debug("Home Assistant API not ready: %s", err)
            return None
        language = body.get("language") if isinstance(body, dict) else None
        return str(language) if language else None

    async def wait_for_ha_language(
        self,
        *,
        timeout: float = LANGUAGE_WAIT_TIMEOUT,
        interval: float = LANGUAGE_WAIT_INTERVAL,
        sleep: Callable[[float], Awaitable[object]] = asyncio.sleep,
    ) -> str | None:
        """Read the HA language, waiting while Home Assistant Core is starting.

        When the whole system boots, the add-on can start before Home Assistant
        Core answers (HTTP 502). Publishing discovery in a fallback language
        would rename devices and entities until Home Assistant comes online.
        """
        if not self.available:
            return None
        waited = 0.0
        while True:
            language = await self.ha_language(log_errors=False)
            if language:
                return language
            if waited >= timeout:
                _LOGGER.warning(
                    "Home Assistant did not report its language within %.0f s; using "
                    "English until it comes online",
                    timeout,
                )
                return None
            if waited == 0:
                _LOGGER.info("Waiting for Home Assistant to start (up to %.0f s)", timeout)
            await sleep(interval)
            waited += interval
