"""Immutable, validated representation of the contract."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass

# Text that is either a plain string or a {language: text} mapping with an "en" key.
LocalizedText = str | Mapping[str, str]

# Integer field types: name -> (size in bytes, signed)
INT_TYPES: dict[str, tuple[int, bool]] = {
    "int8": (1, True),
    "uint8": (1, False),
    "int16": (2, True),
    "uint16": (2, False),
    "int32": (4, True),
    "uint32": (4, False),
}

HEADER_KEYS = ("vid", "pid", "serial")
HEADER_TYPES = ("uint8", "uint16", "uint32")
ENCODINGS = ("hex_ascii_upper",)
ENDIANNESS = ("little", "big")
PUBLISH_MODES = ("every", "on_change")
# "none" means: do not send a state_class at all.
STATE_CLASSES = ("measurement", "measurement_angle", "total", "total_increasing", "none")


@dataclass(frozen=True, slots=True)
class PublishSettings:
    """Partial publish policy; None means "inherit from the next layer"."""

    mode: str | None = None
    deadband: float | None = None
    max_interval: float | None = None
    min_interval: float | None = None


@dataclass(frozen=True, slots=True)
class FieldDef:
    key: str
    type: str
    scale: float = 1.0
    precision: int = 0
    device_class: str | None = None
    unit: str | None = None
    state_class: str | None = "measurement"
    name: LocalizedText | None = None
    min: float | None = None
    max: float | None = None
    publish: PublishSettings = PublishSettings()
    ignore: bool = False

    @property
    def size(self) -> int:
        return INT_TYPES[self.type][0]

    @property
    def signed(self) -> bool:
        return INT_TYPES[self.type][1]


@dataclass(frozen=True, slots=True)
class Profile:
    vid: int
    pid: int
    manufacturer: LocalizedText
    model: LocalizedText
    fields: tuple[FieldDef, ...]
    report_interval: float | None = None
    missed_reports: int | None = None
    publish: PublishSettings = PublishSettings()

    @property
    def data_size(self) -> int:
        """Size in bytes of the data following the header."""
        return sum(f.size for f in self.fields)

    @property
    def published_fields(self) -> tuple[FieldDef, ...]:
        return tuple(f for f in self.fields if not f.ignore)


@dataclass(frozen=True, slots=True)
class Framing:
    start: bytes
    end: bytes
    encoding: str
    endianness: str
    max_payload_chars: int


@dataclass(frozen=True, slots=True)
class HeaderField:
    key: str
    type: str

    @property
    def size(self) -> int:
        return INT_TYPES[self.type][0]


@dataclass(frozen=True, slots=True)
class Override:
    vid: int
    pid: int
    serial: int
    report_interval: float | None = None
    missed_reports: int | None = None


@dataclass(frozen=True, slots=True)
class Contract:
    schema_version: int
    framing: Framing
    header: tuple[HeaderField, ...]
    profiles: Mapping[tuple[int, int], Profile]
    overrides: Mapping[tuple[int, int, int], Override]

    @property
    def header_size(self) -> int:
        return sum(h.size for h in self.header)

    def profile(self, vid: int, pid: int) -> Profile | None:
        return self.profiles.get((vid, pid))

    def override(self, vid: int, pid: int, serial: int) -> Override | None:
        return self.overrides.get((vid, pid, serial))
