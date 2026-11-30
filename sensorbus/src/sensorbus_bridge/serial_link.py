"""Serial port reader with automatic reconnection.

Runs blocking pyserial I/O in a dedicated thread and reports data and port state
through callbacks. Accepts device paths and pyserial URLs (e.g.
``socket://host:port`` for development with the simulator).
"""

from __future__ import annotations

import contextlib
import logging
import os
import threading
from collections.abc import Callable
from dataclasses import dataclass

import serial
from serial.tools import list_ports

from .settings import SerialConfig

_LOGGER = logging.getLogger(__name__)

_PARITY = {"none": serial.PARITY_NONE, "even": serial.PARITY_EVEN, "odd": serial.PARITY_ODD}
_STOPBITS = {1: serial.STOPBITS_ONE, 2: serial.STOPBITS_TWO}


@dataclass(frozen=True, slots=True)
class AdapterInfo:
    serial_number: str | None = None
    manufacturer: str | None = None
    product: str | None = None


def detect_adapter(port: str) -> AdapterInfo:
    """USB adapter details from sysfs (via pyserial), if the port is a USB device."""
    if "://" in port or not port:
        return AdapterInfo()
    try:
        real = os.path.realpath(port)
        for info in list_ports.comports():
            if os.path.realpath(info.device) == real:
                return AdapterInfo(
                    serial_number=info.serial_number or None,
                    manufacturer=info.manufacturer or None,
                    product=info.product or None,
                )
    except Exception as err:
        _LOGGER.debug("Adapter detection failed: %s", err)
    return AdapterInfo()


class SerialLink:
    READ_TIMEOUT = 0.5
    MAX_BACKOFF = 30.0

    def __init__(
        self,
        config: SerialConfig,
        on_data: Callable[[bytes], None],
        on_state: Callable[[bool], None],
    ) -> None:
        self.config = config
        self._on_data = on_data
        self._on_state = on_state
        self.stop_event = threading.Event()

    def _open(self) -> serial.SerialBase:
        return serial.serial_for_url(
            self.config.port,
            baudrate=self.config.baudrate,
            bytesize=self.config.data_bits,
            parity=_PARITY[self.config.parity],
            stopbits=_STOPBITS[self.config.stop_bits],
            timeout=self.READ_TIMEOUT,
        )

    def run(self) -> None:
        """Blocking loop; returns when `stop_event` is set."""
        backoff = 1.0
        reported_failure = False
        while not self.stop_event.is_set():
            try:
                port = self._open()
            except (serial.SerialException, OSError, ValueError) as err:
                log = _LOGGER.debug if reported_failure else _LOGGER.warning
                log("Cannot open serial port %s: %s (retrying)", self.config.port, err)
                reported_failure = True
                self.stop_event.wait(backoff)
                backoff = min(backoff * 2, self.MAX_BACKOFF)
                continue
            _LOGGER.info(
                "Serial port %s opened (%d %d%s%d)",
                self.config.port,
                self.config.baudrate,
                self.config.data_bits,
                self.config.parity[0].upper(),
                self.config.stop_bits,
            )
            backoff = 1.0
            reported_failure = False
            self._on_state(True)
            try:
                while not self.stop_event.is_set():
                    data = port.read(max(1, port.in_waiting))
                    if data:
                        self._on_data(data)
            except (serial.SerialException, OSError) as err:
                _LOGGER.warning("Serial port %s lost: %s", self.config.port, err)
            finally:
                with contextlib.suppress(Exception):
                    port.close()
                self._on_state(False)
            if not self.stop_event.is_set():
                self.stop_event.wait(backoff)

    def stop(self) -> None:
        self.stop_event.set()
