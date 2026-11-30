"""Sensor availability (SPEC section 6).

Driven only by received valid frames, never by MQTT publishing. Pure logic with
time passed in as monotonic seconds.
"""

from __future__ import annotations

from dataclasses import dataclass

from .contract.model import Contract, Profile
from .ids import SensorIdentity


@dataclass(frozen=True, slots=True)
class AvailabilityDefaults:
    report_interval: float = 10.0
    missed_reports: int = 3


def resolve_timeout(
    identity: SensorIdentity,
    profile: Profile | None,
    contract: Contract | None,
    defaults: AvailabilityDefaults,
) -> float:
    """report_interval x missed_reports, each resolved overrides -> profile -> options."""
    override = contract.override(identity.vid, identity.pid, identity.serial) if contract else None
    report_interval: float = defaults.report_interval
    missed_reports: int = defaults.missed_reports
    for layer in (profile, override):  # later layers win
        if layer is None:
            continue
        if layer.report_interval is not None:
            report_interval = layer.report_interval
        if layer.missed_reports is not None:
            missed_reports = layer.missed_reports
    return report_interval * missed_reports


@dataclass(slots=True)
class _Entry:
    timeout: float
    last_frame: float | None = None
    online: bool = False


class AvailabilityTracker:
    def __init__(self) -> None:
        self._entries: dict[SensorIdentity, _Entry] = {}

    def register(self, identity: SensorIdentity, timeout: float) -> None:
        """Add a known sensor. It starts offline until a frame arrives."""
        entry = self._entries.get(identity)
        if entry is None:
            self._entries[identity] = _Entry(timeout)
        else:
            entry.timeout = timeout

    def forget(self, identity: SensorIdentity) -> None:
        self._entries.pop(identity, None)

    def is_online(self, identity: SensorIdentity) -> bool:
        entry = self._entries.get(identity)
        return bool(entry and entry.online)

    def timeout(self, identity: SensorIdentity) -> float | None:
        entry = self._entries.get(identity)
        return entry.timeout if entry else None

    def frame_received(self, identity: SensorIdentity, now: float) -> bool:
        """Returns True if the sensor just came online."""
        entry = self._entries[identity]
        entry.last_frame = now
        if entry.online:
            return False
        entry.online = True
        return True

    def expire(self, now: float) -> list[SensorIdentity]:
        """Mark sensors silent for longer than their timeout offline; return them."""
        gone: list[SensorIdentity] = []
        for identity, entry in self._entries.items():
            if (
                entry.online
                and entry.last_frame is not None
                and now - entry.last_frame >= entry.timeout
            ):
                entry.online = False
                gone.append(identity)
        return gone

    def set_all_offline(self) -> list[SensorIdentity]:
        """E.g. after losing the serial port. Returns sensors that were online."""
        gone = [i for i, e in self._entries.items() if e.online]
        for identity in gone:
            self._entries[identity].online = False
        return gone

    def __iter__(self):
        return iter(self._entries)

    def __len__(self) -> int:
        return len(self._entries)
