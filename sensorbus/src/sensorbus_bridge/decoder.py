"""Decoding a frame payload into sensor values, driven by the contract."""

from __future__ import annotations

import re
from dataclasses import dataclass

from .contract.model import Contract, Profile
from .ids import SensorIdentity

_HEX_UPPER = re.compile(rb"\A[0-9A-F]*\Z")

Number = int | float


@dataclass(frozen=True, slots=True)
class Reading:
    identity: SensorIdentity
    profile: Profile
    values: dict[str, Number]
    # (key, value, min, max) for values outside the allowed range; not in `values`.
    out_of_range: tuple[tuple[str, Number, float | None, float | None], ...] = ()


@dataclass(frozen=True, slots=True)
class UnknownProfile:
    identity: SensorIdentity
    payload: str


@dataclass(frozen=True, slots=True)
class InvalidPayload:
    reason: str
    payload: str


DecodeResult = Reading | UnknownProfile | InvalidPayload


def scale_value(raw: int, scale: float, precision: int) -> Number:
    value = round(raw * scale, precision)
    if precision == 0:
        return int(value)
    return value


def decode(payload: bytes, contract: Contract) -> DecodeResult:
    text = payload.decode("ascii", errors="replace")
    if len(payload) % 2:
        return InvalidPayload(f"odd number of characters ({len(payload)})", text)
    if not _HEX_UPPER.match(payload):
        return InvalidPayload("characters outside 0-9A-F", text)
    data = bytes.fromhex(text)
    byteorder = "little" if contract.framing.endianness == "little" else "big"

    if len(data) < contract.header_size:
        return InvalidPayload(
            f"{len(data)} bytes is shorter than the header ({contract.header_size} bytes)", text
        )
    position = 0
    header: dict[str, int] = {}
    for item in contract.header:
        chunk = data[position : position + item.size]
        header[item.key] = int.from_bytes(chunk, byteorder, signed=False)
        position += item.size
    identity = SensorIdentity(header["vid"], header["pid"], header["serial"])

    profile = contract.profile(identity.vid, identity.pid)
    if profile is None:
        return UnknownProfile(identity, text)

    expected = contract.header_size + profile.data_size
    if len(data) != expected:
        return InvalidPayload(
            f"{len(data)} bytes, profile {identity.vid}/{identity.pid} expects {expected}", text
        )

    values: dict[str, Number] = {}
    out_of_range: list[tuple[str, Number, float | None, float | None]] = []
    for field in profile.fields:
        chunk = data[position : position + field.size]
        position += field.size
        if field.ignore:
            continue
        raw = int.from_bytes(chunk, byteorder, signed=field.signed)
        value = scale_value(raw, field.scale, field.precision)
        if (field.min is not None and value < field.min) or (
            field.max is not None and value > field.max
        ):
            out_of_range.append((field.key, value, field.min, field.max))
            continue
        values[field.key] = value
    return Reading(identity, profile, values, tuple(out_of_range))
