"""Asyncio runner: wires the serial port, MQTT and timers to `BridgeCore`."""

from __future__ import annotations

import asyncio
import contextlib
import logging
import signal
import time

import aiomqtt

from . import __version__
from .contract.loader import ContractStore
from .core import BridgeCore, BridgeDefaults
from .discovery import GatewayInfo
from .ids import (
    DEVICE_DISCOVERY_WILDCARD,
    GATEWAY_OFFLINE,
    HA_STATUS_TOPIC,
    Topics,
    gateway_id,
)
from .serial_link import SerialLink, detect_adapter
from .settings import MqttConfig, Settings, Supervisor
from .state_store import StateStore

_LOGGER = logging.getLogger(__name__)

TICK_INTERVAL = 0.5
CONTRACT_CHECK_INTERVAL = 5.0
MQTT_MAX_BACKOFF = 30.0


class App:
    def __init__(
        self,
        settings: Settings,
        *,
        supervisor: Supervisor,
        mqtt: MqttConfig,
        language: str | None,
    ) -> None:
        self.settings = settings
        self.supervisor = supervisor
        self.mqtt = mqtt
        self._wake = asyncio.Event()
        self._client: aiomqtt.Client | None = None

        self.contract_store = ContractStore(settings.config_dir / "contract.yaml")
        self.contract_store.ensure_exists()
        self.contract_store.load()
        self.state_store = StateStore(settings.data_dir / "state.json")

        adapter = detect_adapter(settings.serial.port)
        gw_id = gateway_id(adapter.serial_number, settings.gateway_name)
        if adapter.serial_number:
            _LOGGER.info("Adapter serial number: %s (gateway id %s)", adapter.serial_number, gw_id)
        else:
            _LOGGER.info("Adapter has no serial number; gateway id from name: %s", gw_id)
        model = " ".join(p for p in (adapter.manufacturer, adapter.product) if p) or None
        self.gateway = GatewayInfo(
            id=gw_id,
            name=settings.gateway_name,
            serial_number=adapter.serial_number,
            model=model,
        )
        self.core = BridgeCore(
            contract_store=self.contract_store,
            state_store=self.state_store,
            gateway=self.gateway,
            defaults=BridgeDefaults(settings.availability, settings.policy),
            language=language,
            monotonic=time.monotonic,
        )
        self.core.start()

    # -- callbacks from the serial thread (via call_soon_threadsafe) ----------

    def _on_data(self, data: bytes) -> None:
        self.core.feed(data)
        self._wake.set()

    def _on_port(self, is_open: bool) -> None:
        self.core.on_port_state(is_open)
        self._wake.set()

    # -- tasks ---------------------------------------------------------------

    async def _publisher(self) -> None:
        while True:
            await self._wake.wait()
            self._wake.clear()
            messages = self.core.drain()
            client = self._client
            if client is None:
                # Offline: a full snapshot is published after reconnecting.
                continue
            try:
                for message in messages:
                    await client.publish(
                        message.topic, message.payload, qos=message.qos, retain=message.retain
                    )
            except aiomqtt.MqttError as err:
                _LOGGER.debug("Publish failed (%s); state is resent after reconnecting", err)

    async def _ticker(self) -> None:
        while True:
            await asyncio.sleep(TICK_INTERVAL)
            self.core.tick()
            if self.core.outbox:
                self._wake.set()

    async def _contract_watcher(self) -> None:
        last_status = self.contract_store.status
        while True:
            await asyncio.sleep(CONTRACT_CHECK_INTERVAL)
            activated = self.contract_store.reload_if_changed()
            if activated or self.contract_store.status is not last_status:
                last_status = self.contract_store.status
                self.core.contract_updated(activated)
                self._wake.set()

    async def _mqtt_loop(self) -> None:
        backoff = 1.0
        will = aiomqtt.Will(
            Topics.gateway_availability(self.gateway.id), GATEWAY_OFFLINE, qos=1, retain=True
        )
        while True:
            try:
                async with aiomqtt.Client(
                    self.mqtt.host,
                    self.mqtt.port,
                    username=self.mqtt.username,
                    password=self.mqtt.password,
                    identifier=f"sensorbus-{self.gateway.id}"[:64],
                    will=will,
                    keepalive=30,
                ) as client:
                    _LOGGER.info("Connected to MQTT broker %s:%d", self.mqtt.host, self.mqtt.port)
                    backoff = 1.0
                    await client.subscribe(HA_STATUS_TOPIC, qos=1)
                    await client.subscribe(DEVICE_DISCOVERY_WILDCARD, qos=1)
                    self.core.drain()  # stale; replaced by the snapshot below
                    self.core.publish_all()
                    self._client = client
                    self._wake.set()
                    async for message in client.messages:
                        await self._on_message(str(message.topic), bytes(message.payload or b""))
            except aiomqtt.MqttError as err:
                self._client = None
                _LOGGER.warning(
                    "MQTT connection to %s:%d lost or failed: %s (retrying in %.0f s)",
                    self.mqtt.host,
                    self.mqtt.port,
                    err,
                    backoff,
                )
                await asyncio.sleep(backoff)
                backoff = min(backoff * 2, MQTT_MAX_BACKOFF)
            finally:
                self._client = None

    async def _on_message(self, topic: str, payload: bytes) -> None:
        if topic == HA_STATUS_TOPIC:
            if payload.strip().lower() == b"online":
                language = await self.supervisor.ha_language()
                if language and language != self.core.language:
                    self.core.set_language(language)  # republishes discovery
                else:
                    self.core.on_ha_birth()
        else:
            self.core.on_discovery_message(topic, payload)
        self._wake.set()

    async def _shutdown_publish(self) -> None:
        client = self._client
        if client is None:
            return
        with contextlib.suppress(aiomqtt.MqttError, asyncio.TimeoutError):
            await asyncio.wait_for(
                client.publish(
                    Topics.gateway_availability(self.gateway.id),
                    GATEWAY_OFFLINE,
                    qos=1,
                    retain=True,
                ),
                timeout=3,
            )

    async def run(self) -> None:
        _LOGGER.info("Sensor Bus Bridge %s starting", __version__)
        loop = asyncio.get_running_loop()
        link = SerialLink(
            self.settings.serial,
            on_data=lambda data: loop.call_soon_threadsafe(self._on_data, data),
            on_state=lambda state: loop.call_soon_threadsafe(self._on_port, state),
        )
        stop = asyncio.Event()
        for sig in (signal.SIGTERM, signal.SIGINT):
            with contextlib.suppress(NotImplementedError, RuntimeError):
                loop.add_signal_handler(sig, stop.set)

        serial_task = asyncio.create_task(asyncio.to_thread(link.run), name="serial")
        tasks = [
            asyncio.create_task(self._mqtt_loop(), name="mqtt"),
            asyncio.create_task(self._publisher(), name="publisher"),
            asyncio.create_task(self._ticker(), name="ticker"),
            asyncio.create_task(self._contract_watcher(), name="contract"),
        ]
        stop_task = asyncio.create_task(stop.wait(), name="stop")
        try:
            done, _ = await asyncio.wait(
                [stop_task, serial_task, *tasks], return_when=asyncio.FIRST_COMPLETED
            )
            for task in done:
                if task is not stop_task and task.exception():
                    raise task.exception()  # type: ignore[misc]
        finally:
            _LOGGER.info("Stopping")
            await self._shutdown_publish()
            link.stop()
            for task in (*tasks, stop_task):
                task.cancel()
            await asyncio.gather(*tasks, stop_task, return_exceptions=True)
            with contextlib.suppress(Exception):
                await asyncio.wait_for(serial_task, timeout=3)
