from __future__ import annotations

import io
from pathlib import Path

import pytest
from ruamel.yaml import YAML

from sensorbus_bridge.contract import parse_contract
from sensorbus_bridge.contract.loader import default_contract_text

START = bytes.fromhex("9EAD")
END = bytes.fromhex("D9EA")


def load_yaml(text: str):
    return YAML(typ="rt").load(text)


def dump_yaml(data) -> str:
    buffer = io.StringIO()
    YAML(typ="rt").dump(data, buffer)
    return buffer.getvalue()


def payload(vid: int, pid: int, serial: int, data: bytes = b"") -> bytes:
    """Hex-ASCII payload (without markers) for the default contract header."""
    raw = vid.to_bytes(4, "little") + pid.to_bytes(4, "little") + serial.to_bytes(4, "little")
    return (raw + data).hex().upper().encode("ascii")


def frame(vid: int, pid: int, serial: int, data: bytes = b"") -> bytes:
    return START + payload(vid, pid, serial, data) + END


def temp(value_c: float) -> bytes:
    return round(value_c * 10).to_bytes(2, "little", signed=True)


def hum(value: int) -> bytes:
    return value.to_bytes(1, "little")


@pytest.fixture
def default_data():
    return load_yaml(default_contract_text())


@pytest.fixture
def contract(default_data):
    parsed, warnings = parse_contract(default_data)
    assert warnings == []
    return parsed


@pytest.fixture
def contract_file(tmp_path: Path) -> Path:
    path = tmp_path / "config" / "contract.yaml"
    path.parent.mkdir()
    path.write_text(default_contract_text(), encoding="utf-8")
    return path


class FakeClock:
    def __init__(self, start: float = 1000.0) -> None:
        self.now = start

    def __call__(self) -> float:
        return self.now

    def advance(self, seconds: float) -> None:
        self.now += seconds


@pytest.fixture
def clock() -> FakeClock:
    return FakeClock()
