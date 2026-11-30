"""Bridge logic, independent of MQTT and serial I/O.

`BridgeCore` consumes events (bytes from the port, port state, timer ticks, MQTT
messages, contract changes) and produces outgoing MQTT messages in `outbox`.
The asyncio runner (app.py) moves bytes in and messages out.
"""

from __future__ import annotations

import json
import logging
from collections.abc import Callable
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime
from typing import Any

from .availability import AvailabilityDefaults, AvailabilityTracker, resolve_timeout
from .contract.loader import ContractStore
from .contract.model import Contract, Framing
from .decoder import InvalidPayload, Reading, UnknownProfile, decode
from .discovery import GatewayInfo, gateway_discovery, sensor_discovery
from .framing import FrameParser, RejectedFrame
from .ids import (
    GATEWAY_ONLINE,
    GATEWAY_PORT_LOST,
    SENSOR_OFFLINE,
    SENSOR_ONLINE,
    SensorIdentity,
    Topics,
    device_id_from_discovery_topic,
)
from .policy import EffectivePolicy, FieldPublisher, resolve_policy
from .state_store import KnownSensor, StateStore

_LOGGER = logging.getLogger(__name__)

# Home Assistant MQTT sensors treat this payload as "unknown".
PAYLOAD_NONE = "None"


@dataclass(frozen=True, slots=True)
class Message:
    topic: str
    payload: str
    retain: bool = True
    qos: int = 1


@dataclass(frozen=True, slots=True)
class BridgeDefaults:
    availability: AvailabilityDefaults = field(default_factory=AvailabilityDefaults)
    policy: EffectivePolicy = field(default_factory=EffectivePolicy)


@dataclass(slots=True)
class Counters:
    valid: int = 0
    invalid: int = 0
    unknown: int = 0
    last_frame: datetime | None = None


class BridgeCore:
    # Max rate of gateway counter / last-frame updates. Every update is a state
    # change recorded by Home Assistant, so keep it low. Port state and contract
    # status are still published immediately.
    DIAGNOSTICS_INTERVAL = 60.0  # s
    LOG_REPEAT_INTERVAL = 600.0  # s, rate limit for repeated warnings

    def __init__(
        self,
        *,
        contract_store: ContractStore,
        state_store: StateStore,
        gateway: GatewayInfo,
        defaults: BridgeDefaults | None = None,
        language: str | None = None,
        monotonic: Callable[[], float],
        wall: Callable[[], datetime] = lambda: datetime.now(UTC),
    ) -> None:
        self.contract_store = contract_store
        self.state_store = state_store
        self.gateway = gateway
        self.defaults = defaults or BridgeDefaults()
        self.language = language
        self._monotonic = monotonic
        self._wall = wall

        self.outbox: list[Message] = []
        self.counters = Counters()
        self.port_open = False
        self._known: dict[SensorIdentity, KnownSensor] = {}
        self._availability = AvailabilityTracker()
        self._publishers: dict[SensorIdentity, dict[str, FieldPublisher]] = {}
        self._parser: FrameParser | None = None
        self._framing: Framing | None = None
        self._diagnostics_dirty = True
        self._last_diagnostics: float | None = None
        self._diagnostics_sent: dict[str, str] = {}
        self._log_times: dict[tuple[Any, ...], float] = {}

    # -- properties ----------------------------------------------------------

    @property
    def contract(self) -> Contract | None:
        return self.contract_store.contract

    @property
    def known_sensors(self) -> dict[SensorIdentity, KnownSensor]:
        return dict(self._known)

    @property
    def availability(self) -> AvailabilityTracker:
        return self._availability

    def drain(self) -> list[Message]:
        messages, self.outbox = self.outbox, []
        return messages

    # -- lifecycle -----------------------------------------------------------

    def start(self) -> None:
        """Restore known sensors. They start unavailable until a frame arrives."""
        self._known = self.state_store.load()
        if self._known:
            _LOGGER.info("Restored %d known sensor(s)", len(self._known))
        self._apply_contract()

    def publish_all(self) -> None:
        """Full snapshot, sent after every (re)connection to the broker."""
        self._publish_gateway_availability()
        self._emit_json(*gateway_discovery(self.gateway, self.language))
        self._publish_diagnostics(force=True)
        self._publish_contract_status()
        for identity in sorted(self._known):
            self._publish_sensor_discovery(identity)
            self._publish_sensor_availability(identity)
            for key, publisher in self._publishers.get(identity, {}).items():
                if publisher.last_value is not None:
                    self._emit(Topics.sensor_state(identity, key), str(publisher.last_value))

    def on_ha_birth(self) -> None:
        """Home Assistant (re)started: send discovery again."""
        _LOGGER.info("Home Assistant came online, republishing discovery")
        self._emit_json(*gateway_discovery(self.gateway, self.language))
        for identity in sorted(self._known):
            self._publish_sensor_discovery(identity)

    def set_language(self, language: str | None) -> None:
        if language and language != self.language:
            _LOGGER.info("Home Assistant language: %s", language)
            self.language = language
            self.on_ha_birth()

    # -- contract ------------------------------------------------------------

    def contract_updated(self, activated: bool) -> None:
        """The contract store loaded a new contract or changed its status."""
        if activated:
            self._apply_contract()
            for identity in sorted(self._known):
                self._publish_sensor_discovery(identity)
        self._publish_contract_status()

    def _apply_contract(self) -> None:
        contract = self.contract
        if contract is None:
            self._parser = None
            self._framing = None
        elif contract.framing != self._framing:
            self._framing = contract.framing
            self._parser = FrameParser(
                contract.framing.start, contract.framing.end, contract.framing.max_payload_chars
            )
        for identity in self._known:
            self._register(identity)

    def _register(self, identity: SensorIdentity) -> None:
        contract = self.contract
        profile = contract.profile(identity.vid, identity.pid) if contract else None
        timeout = resolve_timeout(identity, profile, contract, self.defaults.availability)
        self._availability.register(identity, timeout)
        publishers = self._publishers.setdefault(identity, {})
        if profile is None:
            if contract is not None:
                _LOGGER.warning(
                    "Known sensor %s has no profile in the contract; its frames are ignored",
                    identity,
                )
            return
        keys = set()
        for field_def in profile.published_fields:
            keys.add(field_def.key)
            policy = resolve_policy(field_def.publish, profile.publish, self.defaults.policy)
            if field_def.key in publishers:
                publishers[field_def.key].policy = policy
            else:
                publishers[field_def.key] = FieldPublisher(policy)
        for key in list(publishers):
            if key not in keys:
                del publishers[key]

    # -- serial port ---------------------------------------------------------

    def on_port_state(self, is_open: bool) -> None:
        if is_open == self.port_open:
            return
        self.port_open = is_open
        if self._parser is not None:
            self._parser.reset()
        self._publish_gateway_availability()
        self._publish_diagnostics()
        if not is_open:
            for identity in self._availability.set_all_offline():
                _LOGGER.info("Sensor %s is offline (serial port lost)", identity)
                self._publish_sensor_availability(identity)

    def feed(self, data: bytes) -> None:
        if _LOGGER.isEnabledFor(logging.DEBUG):
            _LOGGER.debug("RX %d bytes: %s", len(data), data.hex(" ").upper())
        if self._parser is None:
            if self._should_log(("no_contract",)):
                _LOGGER.warning("No valid contract loaded; serial data is not decoded")
            return
        now = self._monotonic()
        for event in self._parser.feed(data):
            if isinstance(event, RejectedFrame):
                self.counters.invalid += 1
                self._diagnostics_dirty = True
                _LOGGER.debug(
                    "Rejected frame (%s): %s",
                    event.reason,
                    event.data.decode("ascii", errors="replace"),
                )
            else:
                self._handle_payload(event.payload, now)

    def _handle_payload(self, payload: bytes, now: float) -> None:
        contract = self.contract
        assert contract is not None
        self._diagnostics_dirty = True
        result = decode(payload, contract)
        if isinstance(result, InvalidPayload):
            self.counters.invalid += 1
            _LOGGER.debug("Invalid frame (%s): %s", result.reason, result.payload)
            return
        if isinstance(result, UnknownProfile):
            self.counters.unknown += 1
            identity = result.identity
            if self._should_log(("unknown", identity.vid, identity.pid)):
                _LOGGER.warning(
                    "Frame from unknown sensor type VID/PID %d/%d (serial %s), not in the "
                    "contract: %s",
                    identity.vid,
                    identity.pid,
                    identity.serial_text,
                    result.payload,
                )
            else:
                _LOGGER.debug("Frame from unknown VID/PID: %s", result.payload)
            return
        self.counters.valid += 1
        self.counters.last_frame = self._wall()
        _LOGGER.debug("Frame from %s: %s", result.identity, result.values)
        self._handle_reading(result, now)

    def _handle_reading(self, reading: Reading, now: float) -> None:
        identity = reading.identity
        if identity not in self._known:
            self._add_sensor(identity)
        if self._availability.frame_received(identity, now):
            _LOGGER.info("Sensor %s is online", identity)
            self._publish_sensor_availability(identity)
        for key, value, minimum, maximum in reading.out_of_range:
            if self._should_log(("range", identity, key)):
                _LOGGER.warning(
                    "Sensor %s: %s = %s is outside the allowed range [%s, %s]; not published",
                    identity,
                    key,
                    value,
                    "-inf" if minimum is None else f"{minimum:g}",
                    "inf" if maximum is None else f"{maximum:g}",
                )
        publishers = self._publishers.get(identity, {})
        for key, value in reading.values.items():
            publisher = publishers.get(key)
            if publisher is not None and publisher.offer(value, now):
                self._emit(Topics.sensor_state(identity, key), str(value))

    def _add_sensor(self, identity: SensorIdentity) -> None:
        self._known[identity] = KnownSensor(
            identity, self._wall().isoformat(timespec="seconds"), ()
        )
        self._register(identity)
        _LOGGER.info("New sensor discovered: %s", identity)
        self._publish_sensor_discovery(identity)
        self._save()

    # -- MQTT input ----------------------------------------------------------

    def on_discovery_message(self, topic: str, payload: bytes) -> None:
        """Empty retained discovery = the device was deleted in Home Assistant."""
        if payload:
            return
        device_id = device_id_from_discovery_topic(topic)
        if device_id is None:
            return
        for identity in list(self._known):
            if identity.device_id == device_id:
                self._forget(identity)
                return

    def _forget(self, identity: SensorIdentity) -> None:
        known = self._known.pop(identity)
        self._availability.forget(identity)
        self._publishers.pop(identity, None)
        self._emit(Topics.sensor_availability(identity), "")
        for key in known.components:
            self._emit(Topics.sensor_state(identity, key), "")
        self._save()
        self._diagnostics_dirty = True
        _LOGGER.info(
            "Sensor %s was removed in Home Assistant and is forgotten; it reappears with "
            "its next frame",
            identity,
        )

    # -- timers --------------------------------------------------------------

    def tick(self) -> None:
        now = self._monotonic()
        for identity in self._availability.expire(now):
            _LOGGER.info(
                "Sensor %s is offline (no valid frame for %g s)",
                identity,
                self._availability.timeout(identity),
            )
            self._publish_sensor_availability(identity)
        for identity, publishers in self._publishers.items():
            for key, publisher in publishers.items():
                due, value = publisher.poll(now)
                if due:
                    self._emit(Topics.sensor_state(identity, key), str(value))
        if self._diagnostics_dirty and (
            self._last_diagnostics is None
            or now - self._last_diagnostics >= self.DIAGNOSTICS_INTERVAL
        ):
            self._publish_diagnostics()

    # -- publishing ----------------------------------------------------------

    def _emit(self, topic: str, payload: str, retain: bool = True) -> None:
        self.outbox.append(Message(topic, payload, retain))

    def _emit_json(self, topic: str, payload: dict[str, Any]) -> None:
        self._emit(topic, json.dumps(payload, ensure_ascii=False, separators=(",", ":")))

    def _publish_gateway_availability(self) -> None:
        self._emit(
            Topics.gateway_availability(self.gateway.id),
            GATEWAY_ONLINE if self.port_open else GATEWAY_PORT_LOST,
        )

    def _publish_sensor_availability(self, identity: SensorIdentity) -> None:
        online = self._availability.is_online(identity)
        self._emit(
            Topics.sensor_availability(identity), SENSOR_ONLINE if online else SENSOR_OFFLINE
        )

    def _publish_sensor_discovery(self, identity: SensorIdentity) -> None:
        contract = self.contract
        profile = contract.profile(identity.vid, identity.pid) if contract else None
        if profile is None:
            return
        known = self._known[identity]
        keys = tuple(f.key for f in profile.published_fields)
        removed = [k for k in known.components if k not in keys]
        self._emit_json(
            *sensor_discovery(
                identity,
                profile,
                gateway_id=self.gateway.id,
                language=self.language,
                removed_keys=removed,
            )
        )
        if known.components != keys:
            self._known[identity] = replace(known, components=keys)
            self._save()

    def _publish_diagnostics(self, force: bool = False) -> None:
        """Publish gateway diagnostics; only changed values unless `force`."""
        c = self.counters
        values = {
            "port": "ON" if self.port_open else "OFF",
            "frames_valid": str(c.valid),
            "frames_invalid": str(c.invalid),
            "frames_unknown": str(c.unknown),
            "last_frame": c.last_frame.isoformat() if c.last_frame else PAYLOAD_NONE,
            "known_sensors": str(len(self._known)),
        }
        for key, value in values.items():
            if force or self._diagnostics_sent.get(key) != value:
                self._emit(Topics.gateway_state(self.gateway.id, key), value)
                self._diagnostics_sent[key] = value
        self._diagnostics_dirty = False
        self._last_diagnostics = self._monotonic()

    def _publish_contract_status(self) -> None:
        status = self.contract_store.status
        gw = self.gateway.id
        self._emit(Topics.gateway_state(gw, "contract"), "ok" if status.ok else "error")
        self._emit_json(Topics.gateway_attributes(gw, "contract"), status.attributes())

    # -- helpers -------------------------------------------------------------

    def _save(self) -> None:
        try:
            self.state_store.save(self._known)
        except OSError as err:
            _LOGGER.error("Cannot save state file: %s", err)

    def _should_log(self, key: tuple[Any, ...]) -> bool:
        now = self._monotonic()
        last = self._log_times.get(key)
        if last is not None and now - last < self.LOG_REPEAT_INTERVAL:
            return False
        self._log_times[key] = now
        return True
