#!/usr/bin/env python3
"""Sensor bus simulator: generates frames for virtual sensors, for testing
the bridge without hardware.

Virtual sensors (default contract profiles):
  * 1/1 temperature, serial 00000101 - slow sine around 20 °C
  * 1/2 humidity, serial 00000202 - random walk 30-70 %
  * 1/3 temperature + humidity, serial 12345678 - swings between -12 and +6 °C
  * 1/3 temperature + humidity, serial 0000BEEF - goes silent periodically
Plus a sensor of an unknown type (VID/PID 153/1) and periodic invalid frames
(lowercase payload, missing end marker, too long, garbage, wrong length).

Outputs (pick one):
  --pty              create a pseudo-terminal (Linux/WSL) and print its path
  --tcp PORT         serve frames over TCP; the bridge connects with
                     --serial-port socket://HOST:PORT
  --serial DEVICE    write to a real serial port (e.g. a USB-UART loopback)
"""

from __future__ import annotations

import argparse
import math
import os
import random
import socket
import sys
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass

START = bytes.fromhex("9EAD")
END = bytes.fromhex("D9EA")


def encode_payload(vid: int, pid: int, serial: int, data: bytes) -> bytes:
    raw = vid.to_bytes(4, "little") + pid.to_bytes(4, "little") + serial.to_bytes(4, "little")
    return (raw + data).hex().upper().encode("ascii")


def encode_frame(vid: int, pid: int, serial: int, data: bytes) -> bytes:
    return START + encode_payload(vid, pid, serial, data) + END


def temperature(value_c: float) -> bytes:
    return round(value_c * 10).to_bytes(2, "little", signed=True)


def humidity(value: float) -> bytes:
    return max(0, min(100, round(value))).to_bytes(1, "little")


@dataclass
class VirtualSensor:
    vid: int
    pid: int
    serial: int
    data: Callable[[float], bytes]
    silent: Callable[[float], bool] = lambda t: False

    def frame(self, t: float) -> bytes | None:
        if self.silent(t):
            return None
        return encode_frame(self.vid, self.pid, self.serial, self.data(t))


def build_sensors(silent_after: float, silent_for: float) -> list[VirtualSensor]:
    walk = {"h": 50.0}

    def random_walk(_t: float) -> bytes:
        walk["h"] = max(30.0, min(70.0, walk["h"] + random.uniform(-2, 2)))
        return humidity(walk["h"])

    def silent(t: float) -> bool:
        period = silent_after + silent_for
        return period > 0 and silent_for > 0 and (t % period) >= silent_after

    return [
        VirtualSensor(1, 1, 0x00000101, lambda t: temperature(20 + 5 * math.sin(t / 120))),
        VirtualSensor(1, 2, 0x00000202, random_walk),
        VirtualSensor(
            1,
            3,
            0x12345678,
            lambda t: temperature(-3 + 9 * math.sin(t / 90)) + humidity(60 + 20 * math.cos(t / 90)),
        ),
        VirtualSensor(
            1,
            3,
            0x0000BEEF,
            lambda t: temperature(21.5) + humidity(45),
            silent=silent,
        ),
        # Unknown type: logged and counted by the bridge, no device created.
        VirtualSensor(153, 1, 0x00000001, lambda t: b"\x01\x02\x03"),
    ]


def bad_frames(cycle: int) -> list[bytes]:
    """One kind of invalid input per cycle, rotating."""
    kind = cycle % 5
    if kind == 0:
        return [START + encode_payload(1, 1, 0x101, temperature(20)).lower() + END]
    if kind == 1:
        return [START + encode_payload(1, 1, 0x101, temperature(20))]  # no end marker
    if kind == 2:
        return [START + b"A" * 300 + END]  # longer than max_payload_chars
    if kind == 3:
        return [b"\x00\x11 line noise \xff"]  # garbage, ignored silently
    return [encode_frame(1, 3, 0x12345678, temperature(20))]  # wrong length for 1/3


class TcpOutput:
    def __init__(self, port: int, host: str = "0.0.0.0") -> None:
        self._clients: list[socket.socket] = []
        self._lock = threading.Lock()
        self._server = socket.create_server((host, port), reuse_port=False)
        threading.Thread(target=self._accept, daemon=True).start()
        print(f"Serving frames on tcp://{host}:{port} (bridge: socket://<host>:{port})")

    def _accept(self) -> None:
        while True:
            client, address = self._server.accept()
            print(f"Client connected: {address[0]}:{address[1]}")
            with self._lock:
                self._clients.append(client)

    def write(self, data: bytes) -> None:
        with self._lock:
            for client in list(self._clients):
                try:
                    client.sendall(data)
                except OSError:
                    self._clients.remove(client)
                    client.close()


class FdOutput:
    def __init__(self, fd: int) -> None:
        self._fd = fd

    def write(self, data: bytes) -> None:
        os.write(self._fd, data)


def open_pty() -> FdOutput:
    if sys.platform == "win32":
        raise SystemExit("--pty needs Linux (use WSL) or use --tcp")
    import tty

    master, slave = os.openpty()
    tty.setraw(slave)
    print(f"Pseudo-terminal ready: {os.ttyname(slave)}")
    # Keep the slave fd open so writes do not fail before the bridge connects.
    open_pty.slave = slave  # type: ignore[attr-defined]
    return FdOutput(master)


class SerialOutput:
    def __init__(self, device: str, baudrate: int) -> None:
        import serial

        self._port = serial.Serial(device, baudrate)
        print(f"Writing to {device} at {baudrate} baud")

    def write(self, data: bytes) -> None:
        self._port.write(data)


def chunks(data: bytes, fragment: bool) -> list[bytes]:
    if not fragment:
        return [data]
    parts, i = [], 0
    while i < len(data):
        size = random.randint(1, 12)
        parts.append(data[i : i + size])
        i += size
    return parts


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    out = parser.add_mutually_exclusive_group(required=True)
    out.add_argument("--pty", action="store_true")
    out.add_argument("--tcp", type=int, metavar="PORT")
    out.add_argument("--serial", metavar="DEVICE")
    parser.add_argument("--baudrate", type=int, default=115200)
    parser.add_argument("--interval", type=float, default=10.0, help="seconds between reports")
    parser.add_argument(
        "--bad-every", type=int, default=3, help="send invalid input every N cycles (0 = never)"
    )
    parser.add_argument(
        "--unknown",
        action=argparse.BooleanOptionalAction,
        default=True,
        help="include the sensor of an unknown type",
    )
    parser.add_argument(
        "--silent-after",
        type=float,
        default=60,
        help="the 'silent' sensor stops after this many seconds",
    )
    parser.add_argument(
        "--silent-for",
        type=float,
        default=60,
        help="... and stays silent for this long (0 = never silent)",
    )
    parser.add_argument(
        "--fragment", action="store_true", help="split output into small random chunks"
    )
    parser.add_argument("--quiet", action="store_true")
    args = parser.parse_args(argv)

    if args.pty:
        output = open_pty()
    elif args.tcp is not None:
        output = TcpOutput(args.tcp)
    else:
        output = SerialOutput(args.serial, args.baudrate)

    sensors = build_sensors(args.silent_after, args.silent_for)
    if not args.unknown:
        sensors = [s for s in sensors if s.vid != 153]
    started = time.monotonic()
    cycle = 0
    try:
        while True:
            t = time.monotonic() - started
            batch: list[bytes] = []
            for sensor in sensors:
                data = sensor.frame(t)
                if data is not None:
                    batch.append(data)
                elif not args.quiet:
                    print(f"[{t:7.1f}s] sensor {sensor.serial:08X} is silent")
            if args.bad_every and cycle % args.bad_every == args.bad_every - 1:
                batch += bad_frames(cycle // args.bad_every)
            random.shuffle(batch)
            for item in batch:
                for part in chunks(item, args.fragment):
                    output.write(part)
            if not args.quiet:
                print(f"[{t:7.1f}s] sent {len(batch)} item(s)")
            cycle += 1
            time.sleep(args.interval)
    except KeyboardInterrupt:
        return 0


if __name__ == "__main__":
    sys.exit(main())
