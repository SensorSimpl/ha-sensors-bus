"""Validation of raw (parsed YAML) contract data into a `Contract`.

All problems are collected, so the user sees every error at once. Each message
starts with the path to the offending element, e.g.
``profiles[0 (1/3)].fields[1 (humidity)].unit: ...``.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from decimal import Decimal
from typing import Any

from .ha_classes import DEVICE_CLASS_STATE_CLASSES, DEVICE_CLASS_UNITS
from .migrations import CONTRACT_SCHEMA_VERSION
from .model import (
    ENCODINGS,
    ENDIANNESS,
    HEADER_KEYS,
    HEADER_TYPES,
    INT_TYPES,
    PUBLISH_MODES,
    STATE_CLASSES,
    Contract,
    FieldDef,
    Framing,
    HeaderField,
    LocalizedText,
    Override,
    Profile,
    PublishSettings,
)

KEY_RE = re.compile(r"^[a-z0-9_]+$")
LANG_RE = re.compile(r"^[a-z]{2,3}([-_][A-Za-z0-9]+)*$")
HEX_RE = re.compile(r"^(?:[0-9A-Fa-f]{2})+$")
# Device classes that are numeric but accept any unit (currency codes).
ANY_UNIT_CLASSES = frozenset({"monetary"})
# Bytes that may appear in a hex-ASCII payload: '0'-'9', 'A'-'F'.
PAYLOAD_BYTES = frozenset(b"0123456789ABCDEF")
# Contract-level `max_payload_chars` is bounded to keep memory use sane.
MAX_PAYLOAD_LIMIT = 65536

_MISSING = object()


class ContractError(Exception):
    """Contract data is invalid. `issues` holds one message per problem."""

    def __init__(self, issues: list[str]) -> None:
        super().__init__("\n".join(issues))
        self.issues = issues


class _Ctx:
    def __init__(self) -> None:
        self.errors: list[str] = []
        self.warnings: list[str] = []

    def error(self, path: str, message: str) -> None:
        self.errors.append(f"{path}: {message}" if path else message)

    def warn(self, path: str, message: str) -> None:
        self.warnings.append(f"{path}: {message}" if path else message)


def _join(path: str, key: str) -> str:
    return f"{path}.{key}" if path else key


def _type_name(value: Any) -> str:
    if value is None:
        return "null"
    if isinstance(value, bool):
        return "boolean"
    if isinstance(value, int):
        return "integer"
    if isinstance(value, float):
        return "number"
    if isinstance(value, str):
        return "string"
    if isinstance(value, Mapping):
        return "mapping"
    if isinstance(value, list):
        return "list"
    return type(value).__name__


def _mapping(
    ctx: _Ctx,
    value: Any,
    path: str,
    required: tuple[str, ...],
    optional: tuple[str, ...] = (),
) -> Mapping[str, Any] | None:
    if not isinstance(value, Mapping):
        ctx.error(path, f"expected a mapping, got {_type_name(value)}")
        return None
    allowed = set(required) | set(optional)
    for key in value:
        if key not in allowed:
            ctx.error(
                _join(path, str(key)),
                f"unknown key (allowed: {', '.join(sorted(allowed))})",
            )
    for key in required:
        if key not in value:
            ctx.error(_join(path, key), "required key is missing")
    return value


def _int(
    ctx: _Ctx,
    value: Any,
    path: str,
    *,
    minimum: int | None = None,
    maximum: int | None = None,
    allow_hex_string: bool = False,
) -> int | None:
    if allow_hex_string and isinstance(value, str):
        text = value.strip()
        try:
            value = int(text, 16) if text.lower().startswith("0x") else int(text)
        except ValueError:
            ctx.error(path, f"expected an integer or a hex string like 0x1A2B, got {text!r}")
            return None
    if isinstance(value, bool) or not isinstance(value, int):
        ctx.error(path, f"expected an integer, got {_type_name(value)}")
        return None
    value = int(value)
    if minimum is not None and value < minimum:
        ctx.error(path, f"must be >= {minimum}, got {value}")
        return None
    if maximum is not None and value > maximum:
        ctx.error(path, f"must be <= {maximum}, got {value}")
        return None
    return value


def _number(
    ctx: _Ctx,
    value: Any,
    path: str,
    *,
    minimum: float | None = None,
    exclusive_minimum: float | None = None,
) -> float | None:
    if isinstance(value, bool) or not isinstance(value, int | float):
        ctx.error(path, f"expected a number, got {_type_name(value)}")
        return None
    number = float(value)
    if minimum is not None and number < minimum:
        ctx.error(path, f"must be >= {minimum:g}, got {number:g}")
        return None
    if exclusive_minimum is not None and number <= exclusive_minimum:
        ctx.error(path, f"must be > {exclusive_minimum:g}, got {number:g}")
        return None
    return number


def _str(ctx: _Ctx, value: Any, path: str, choices: tuple[str, ...] | None = None) -> str | None:
    if not isinstance(value, str):
        ctx.error(path, f"expected a string, got {_type_name(value)}")
        return None
    value = str(value)
    if choices is not None and value not in choices:
        ctx.error(path, f"invalid value {value!r} (allowed: {', '.join(choices)})")
        return None
    return value


def _bool(ctx: _Ctx, value: Any, path: str) -> bool | None:
    if not isinstance(value, bool):
        ctx.error(path, f"expected true or false, got {_type_name(value)}")
        return None
    return bool(value)


def _localized(ctx: _Ctx, value: Any, path: str) -> LocalizedText | None:
    if isinstance(value, str):
        if not value.strip():
            ctx.error(path, "must not be empty")
            return None
        return str(value)
    if isinstance(value, Mapping):
        result: dict[str, str] = {}
        ok = True
        for lang, text in value.items():
            if not isinstance(lang, str) or not LANG_RE.match(lang):
                ctx.error(_join(path, str(lang)), "invalid language code (expected e.g. en, pl)")
                ok = False
                continue
            if not isinstance(text, str) or not text.strip():
                ctx.error(_join(path, lang), "expected a non-empty string")
                ok = False
                continue
            result[str(lang)] = str(text)
        if "en" not in value:
            ctx.error(path, "language mapping must contain the 'en' key")
            ok = False
        return result if ok else None
    ctx.error(path, f"expected a string or a {{language: text}} mapping, got {_type_name(value)}")
    return None


def _list(ctx: _Ctx, value: Any, path: str) -> list[Any] | None:
    if not isinstance(value, list):
        ctx.error(path, f"expected a list, got {_type_name(value)}")
        return None
    return value


def _marker(ctx: _Ctx, value: Any, path: str) -> bytes | None:
    text = _str(ctx, value, path)
    if text is None:
        return None
    text = text.replace(" ", "")
    if not HEX_RE.match(text):
        ctx.error(path, f'expected raw marker bytes as hex, e.g. "9EAD", got {value!r}')
        return None
    marker = bytes.fromhex(text)
    clashing = sorted({f"0x{b:02X}" for b in marker if b in PAYLOAD_BYTES})
    if clashing:
        ctx.error(
            path,
            f"marker contains bytes {', '.join(clashing)} that are valid payload characters "
            "(0-9, A-F); the marker would be ambiguous",
        )
        return None
    return marker


def _default_precision(scale: float) -> int:
    exponent = Decimal(repr(scale)).normalize().as_tuple().exponent
    return max(0, -int(exponent)) if isinstance(exponent, int) else 0


def _publish(ctx: _Ctx, value: Any, path: str) -> PublishSettings:
    data = _mapping(ctx, value, path, (), ("mode", "deadband", "max_interval", "min_interval"))
    if data is None:
        return PublishSettings()
    mode = _str(ctx, data["mode"], _join(path, "mode"), PUBLISH_MODES) if "mode" in data else None
    deadband = (
        _number(ctx, data["deadband"], _join(path, "deadband"), minimum=0)
        if "deadband" in data
        else None
    )
    max_interval = (
        _number(ctx, data["max_interval"], _join(path, "max_interval"), minimum=0)
        if "max_interval" in data
        else None
    )
    min_interval = (
        _number(ctx, data["min_interval"], _join(path, "min_interval"), minimum=0)
        if "min_interval" in data
        else None
    )
    return PublishSettings(mode, deadband, max_interval, min_interval)


def _parse_framing(ctx: _Ctx, value: Any) -> Framing | None:
    path = "framing"
    data = _mapping(
        ctx, value, path, ("start", "end", "encoding", "endianness", "max_payload_chars")
    )
    if data is None:
        return None
    start = _marker(ctx, data.get("start"), _join(path, "start")) if "start" in data else None
    end = _marker(ctx, data.get("end"), _join(path, "end")) if "end" in data else None
    if start is not None and end is not None and start == end:
        ctx.error(_join(path, "end"), "end marker must differ from the start marker")
    encoding = (
        _str(ctx, data["encoding"], _join(path, "encoding"), ENCODINGS)
        if "encoding" in data
        else None
    )
    endianness = (
        _str(ctx, data["endianness"], _join(path, "endianness"), ENDIANNESS)
        if "endianness" in data
        else None
    )
    max_chars = (
        _int(
            ctx,
            data["max_payload_chars"],
            _join(path, "max_payload_chars"),
            minimum=2,
            maximum=MAX_PAYLOAD_LIMIT,
        )
        if "max_payload_chars" in data
        else None
    )
    if max_chars is not None and max_chars % 2:
        ctx.error(_join(path, "max_payload_chars"), f"must be even, got {max_chars}")
        max_chars = None
    if None in (start, end, encoding, endianness, max_chars):
        return None
    assert start is not None and end is not None and encoding and endianness and max_chars
    return Framing(start, end, encoding, endianness, max_chars)


def _parse_header(ctx: _Ctx, value: Any) -> tuple[HeaderField, ...] | None:
    path = "header"
    items = _list(ctx, value, path)
    if items is None:
        return None
    fields: list[HeaderField] = []
    seen: set[str] = set()
    ok = True
    for index, item in enumerate(items):
        item_path = f"{path}[{index}]"
        data = _mapping(ctx, item, item_path, ("key", "type"))
        if data is None:
            ok = False
            continue
        key = _str(ctx, data.get("key"), _join(item_path, "key"), HEADER_KEYS)
        type_ = _str(ctx, data.get("type"), _join(item_path, "type"), HEADER_TYPES)
        if key is None or type_ is None:
            ok = False
            continue
        if key in seen:
            ctx.error(_join(item_path, "key"), f"duplicate header key {key!r}")
            ok = False
            continue
        seen.add(key)
        fields.append(HeaderField(key, type_))
    missing = [k for k in HEADER_KEYS if k not in seen]
    if ok and missing:
        ctx.error(path, f"missing header keys: {', '.join(missing)}")
        ok = False
    return tuple(fields) if ok else None


def _type_max(header: tuple[HeaderField, ...] | None, key: str) -> int:
    if header:
        for h in header:
            if h.key == key:
                return (1 << (8 * h.size)) - 1
    return 0xFFFFFFFF


def _parse_field(ctx: _Ctx, value: Any, path: str) -> FieldDef | None:
    data = _mapping(
        ctx,
        value,
        path,
        ("key", "type"),
        (
            "scale",
            "precision",
            "device_class",
            "unit",
            "state_class",
            "name",
            "min",
            "max",
            "publish",
            "ignore",
        ),
    )
    if data is None:
        return None
    errors_before = len(ctx.errors)

    key = _str(ctx, data.get("key"), _join(path, "key")) if "key" in data else None
    if key is not None and not KEY_RE.match(key):
        ctx.error(_join(path, "key"), f"must match [a-z0-9_]+, got {key!r}")
    type_ = (
        _str(ctx, data.get("type"), _join(path, "type"), tuple(INT_TYPES))
        if "type" in data
        else None
    )
    ignore = bool(_bool(ctx, data["ignore"], _join(path, "ignore"))) if "ignore" in data else False

    scale = 1.0
    if "scale" in data:
        parsed = _number(ctx, data["scale"], _join(path, "scale"))
        if parsed is not None:
            if parsed == 0:
                ctx.error(_join(path, "scale"), "must not be 0")
            else:
                scale = parsed
    precision = _default_precision(scale)
    if "precision" in data:
        parsed_precision = _int(
            ctx, data["precision"], _join(path, "precision"), minimum=0, maximum=10
        )
        if parsed_precision is not None:
            precision = parsed_precision

    device_class = (
        _str(ctx, data["device_class"], _join(path, "device_class"))
        if "device_class" in data
        else None
    )
    unit = _str(ctx, data["unit"], _join(path, "unit")) if "unit" in data else None
    state_class: str | None = "measurement"
    if "state_class" in data:
        state_class = _str(ctx, data["state_class"], _join(path, "state_class"), STATE_CLASSES)
    name = _localized(ctx, data["name"], _join(path, "name")) if "name" in data else None

    minimum = _number(ctx, data["min"], _join(path, "min")) if "min" in data else None
    maximum = _number(ctx, data["max"], _join(path, "max")) if "max" in data else None
    if minimum is not None and maximum is not None and minimum > maximum:
        ctx.error(_join(path, "min"), f"min ({minimum:g}) is greater than max ({maximum:g})")
    publish = (
        _publish(ctx, data["publish"], _join(path, "publish"))
        if "publish" in data
        else (PublishSettings())
    )

    if not ignore:
        if device_class is not None:
            if device_class in DEVICE_CLASS_UNITS:
                allowed = DEVICE_CLASS_UNITS[device_class]
                if unit not in allowed:
                    shown = ", ".join(sorted("(none)" if u is None else repr(u) for u in allowed))
                    got = "no unit" if unit is None else f"unit {unit!r}"
                    ctx.error(
                        _join(path, "unit"),
                        f"{got} is not valid for device_class {device_class!r} (allowed: {shown})",
                    )
            elif device_class in ANY_UNIT_CLASSES:
                if unit is None:
                    ctx.error(_join(path, "unit"), f"device_class {device_class!r} needs a unit")
            else:
                ctx.error(
                    _join(path, "device_class"),
                    f"{device_class!r} is not a Home Assistant sensor device class usable for "
                    "numeric values",
                )
            allowed_states = DEVICE_CLASS_STATE_CLASSES.get(device_class)
            if (
                allowed_states is not None
                and state_class not in (None, "none")
                and state_class not in allowed_states
            ):
                shown = ", ".join(sorted(allowed_states)) or "(none)"
                ctx.error(
                    _join(path, "state_class"),
                    f"state_class {state_class!r} is not valid for device_class "
                    f"{device_class!r} (allowed: {shown}, none)",
                )
            if name is not None:
                ctx.warn(
                    _join(path, "name"),
                    "ignored: fields with a device_class are named by Home Assistant",
                )
                name = None
        elif name is None and "name" not in data:
            ctx.error(path, "a field without device_class requires 'name'")

    if len(ctx.errors) > errors_before or key is None or type_ is None or state_class is None:
        return None
    return FieldDef(
        key=key,
        type=type_,
        scale=scale,
        precision=precision,
        device_class=device_class,
        unit=unit,
        state_class=None if state_class == "none" else state_class,
        name=name,
        min=minimum,
        max=maximum,
        publish=publish,
        ignore=ignore,
    )


def _parse_profiles(
    ctx: _Ctx,
    value: Any,
    header: tuple[HeaderField, ...] | None,
    framing: Framing | None,
) -> dict[tuple[int, int], Profile] | None:
    path = "profiles"
    items = _list(ctx, value, path)
    if items is None:
        return None
    if not items:
        ctx.warn(path, "no profiles defined; every frame will be reported as unknown")
    header_size = sum(h.size for h in header) if header else 0
    profiles: dict[tuple[int, int], Profile] = {}
    errors_before = len(ctx.errors)
    for index, item in enumerate(items):
        label = ""
        if isinstance(item, Mapping) and "vid" in item and "pid" in item:
            label = f" ({item['vid']}/{item['pid']})"
        item_path = f"{path}[{index}{label}]"
        data = _mapping(
            ctx,
            item,
            item_path,
            ("vid", "pid", "manufacturer", "model", "fields"),
            ("report_interval", "missed_reports", "publish"),
        )
        if data is None:
            continue
        vid = (
            _int(
                ctx,
                data["vid"],
                _join(item_path, "vid"),
                minimum=0,
                maximum=_type_max(header, "vid"),
            )
            if "vid" in data
            else None
        )
        pid = (
            _int(
                ctx,
                data["pid"],
                _join(item_path, "pid"),
                minimum=0,
                maximum=_type_max(header, "pid"),
            )
            if "pid" in data
            else None
        )
        manufacturer = (
            _localized(ctx, data["manufacturer"], _join(item_path, "manufacturer"))
            if "manufacturer" in data
            else None
        )
        model = (
            _localized(ctx, data["model"], _join(item_path, "model")) if "model" in data else None
        )
        report_interval = (
            _number(
                ctx,
                data["report_interval"],
                _join(item_path, "report_interval"),
                exclusive_minimum=0,
            )
            if "report_interval" in data
            else None
        )
        missed_reports = (
            _int(ctx, data["missed_reports"], _join(item_path, "missed_reports"), minimum=1)
            if "missed_reports" in data
            else None
        )
        publish = (
            _publish(ctx, data["publish"], _join(item_path, "publish"))
            if "publish" in data
            else PublishSettings()
        )
        fields: list[FieldDef] = []
        fields_ok = True
        raw_fields = (
            _list(ctx, data["fields"], _join(item_path, "fields")) if "fields" in data else None
        )
        if raw_fields is not None:
            if not raw_fields:
                ctx.error(_join(item_path, "fields"), "at least one field is required")
            seen_keys: set[str] = set()
            for findex, raw in enumerate(raw_fields):
                flabel = ""
                if isinstance(raw, Mapping) and isinstance(raw.get("key"), str):
                    flabel = f" ({raw['key']})"
                fpath = f"{item_path}.fields[{findex}{flabel}]"
                field = _parse_field(ctx, raw, fpath)
                if field is None:
                    fields_ok = False
                    continue
                if field.key in seen_keys:
                    ctx.error(_join(fpath, "key"), f"duplicate field key {field.key!r}")
                    fields_ok = False
                    continue
                seen_keys.add(field.key)
                fields.append(field)
        if vid is None or pid is None or manufacturer is None or model is None:
            continue
        if raw_fields is None or not fields_ok or not fields:
            continue
        if (vid, pid) in profiles:
            ctx.error(item_path, f"duplicate profile for VID/PID {vid}/{pid}")
            continue
        profile = Profile(
            vid=vid,
            pid=pid,
            manufacturer=manufacturer,
            model=model,
            fields=tuple(fields),
            report_interval=report_interval,
            missed_reports=missed_reports,
            publish=publish,
        )
        if framing is not None and header is not None:
            chars = 2 * (header_size + profile.data_size)
            if chars > framing.max_payload_chars:
                ctx.error(
                    item_path,
                    f"payload needs {chars} characters, more than "
                    f"framing.max_payload_chars ({framing.max_payload_chars})",
                )
                continue
        profiles[(vid, pid)] = profile
    if len(ctx.errors) > errors_before:
        return None
    return profiles


def _parse_overrides(
    ctx: _Ctx,
    value: Any,
    header: tuple[HeaderField, ...] | None,
    profiles: dict[tuple[int, int], Profile] | None,
) -> dict[tuple[int, int, int], Override] | None:
    path = "overrides"
    if value is None:
        return {}
    items = _list(ctx, value, path)
    if items is None:
        return None
    overrides: dict[tuple[int, int, int], Override] = {}
    errors_before = len(ctx.errors)
    for index, item in enumerate(items):
        item_path = f"{path}[{index}]"
        data = _mapping(
            ctx, item, item_path, ("vid", "pid", "serial"), ("report_interval", "missed_reports")
        )
        if data is None:
            continue
        vid = (
            _int(
                ctx,
                data["vid"],
                _join(item_path, "vid"),
                minimum=0,
                maximum=_type_max(header, "vid"),
            )
            if "vid" in data
            else None
        )
        pid = (
            _int(
                ctx,
                data["pid"],
                _join(item_path, "pid"),
                minimum=0,
                maximum=_type_max(header, "pid"),
            )
            if "pid" in data
            else None
        )
        serial = (
            _int(
                ctx,
                data["serial"],
                _join(item_path, "serial"),
                minimum=0,
                maximum=_type_max(header, "serial"),
                allow_hex_string=True,
            )
            if "serial" in data
            else None
        )
        report_interval = (
            _number(
                ctx,
                data["report_interval"],
                _join(item_path, "report_interval"),
                exclusive_minimum=0,
            )
            if "report_interval" in data
            else None
        )
        missed_reports = (
            _int(ctx, data["missed_reports"], _join(item_path, "missed_reports"), minimum=1)
            if "missed_reports" in data
            else None
        )
        if vid is None or pid is None or serial is None:
            continue
        if "report_interval" not in data and "missed_reports" not in data:
            ctx.warn(
                item_path, "override sets nothing (expected report_interval or missed_reports)"
            )
        if profiles is not None and (vid, pid) not in profiles:
            ctx.warn(item_path, f"no profile for VID/PID {vid}/{pid}; override has no effect")
        key = (vid, pid, serial)
        if key in overrides:
            ctx.error(item_path, f"duplicate override for {vid}/{pid}/0x{serial:08X}")
            continue
        overrides[key] = Override(vid, pid, serial, report_interval, missed_reports)
    if len(ctx.errors) > errors_before:
        return None
    return overrides


def parse_contract(
    data: Any, expected_version: int = CONTRACT_SCHEMA_VERSION
) -> tuple[Contract, list[str]]:
    """Validate raw contract data. Returns the contract and a list of warnings.

    Raises `ContractError` listing every problem found.
    """
    ctx = _Ctx()
    top = _mapping(
        ctx, data, "", ("schema_version", "framing", "header", "profiles"), ("overrides",)
    )
    if top is None:
        raise ContractError(ctx.errors)

    if "schema_version" in top:
        version = _int(ctx, top["schema_version"], "schema_version")
        if version is not None and version != expected_version:
            ctx.error("schema_version", f"expected {expected_version}, got {version}")

    framing = _parse_framing(ctx, top["framing"]) if "framing" in top else None
    header = _parse_header(ctx, top["header"]) if "header" in top else None
    if framing is not None and header is not None:
        header_chars = 2 * sum(h.size for h in header)
        if header_chars > framing.max_payload_chars:
            ctx.error(
                "framing.max_payload_chars",
                f"must be at least the header length ({header_chars} characters)",
            )
    profiles = _parse_profiles(ctx, top["profiles"], header, framing) if "profiles" in top else None
    overrides = _parse_overrides(ctx, top.get("overrides"), header, profiles)

    if ctx.errors:
        raise ContractError(ctx.errors)
    assert framing is not None and header is not None
    assert profiles is not None and overrides is not None
    contract = Contract(
        schema_version=expected_version,
        framing=framing,
        header=header,
        profiles=profiles,
        overrides=overrides,
    )
    return contract, ctx.warnings
