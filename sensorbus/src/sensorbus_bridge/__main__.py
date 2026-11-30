"""Entry point: ``python -m sensorbus_bridge``.

Inside the add-on everything comes from /data/options.json and the Supervisor.
For development outside Home Assistant, command-line arguments override the
paths, the serial port (any pyserial URL, e.g. socket://localhost:5555), the
MQTT broker and the language.
"""

from __future__ import annotations

import argparse
import asyncio
import logging
import sys
from pathlib import Path

from .app import App
from .settings import MqttConfig, Supervisor, load_options, settings_from_options

_LOGGER = logging.getLogger("sensorbus_bridge")

LOG_LEVELS = {
    "debug": logging.DEBUG,
    "info": logging.INFO,
    "warning": logging.WARNING,
    "error": logging.ERROR,
}


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(prog="sensorbus_bridge", description=__doc__)
    parser.add_argument("--options", type=Path, default=Path("/data/options.json"))
    parser.add_argument("--config-dir", type=Path, default=Path("/config"))
    parser.add_argument("--data-dir", type=Path, default=Path("/data"))
    parser.add_argument("--serial-port", help="device path or pyserial URL")
    parser.add_argument("--mqtt-host")
    parser.add_argument("--mqtt-port", type=int, default=1883)
    parser.add_argument("--mqtt-username")
    parser.add_argument("--mqtt-password")
    parser.add_argument("--language", help="Home Assistant language, e.g. en or pl")
    parser.add_argument("--log-level", choices=sorted(LOG_LEVELS))
    return parser.parse_args(argv)


def setup_logging(level: str) -> None:
    logging.basicConfig(
        level=LOG_LEVELS.get(level, logging.INFO),
        format="%(asctime)s %(levelname)s [%(name)s] %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
        stream=sys.stdout,
    )
    for noisy in ("aiomqtt", "paho"):
        logging.getLogger(noisy).setLevel(logging.WARNING)


async def main_async(args: argparse.Namespace) -> int:
    options = load_options(args.options)
    if args.serial_port:
        options["serial_port"] = args.serial_port
    if args.log_level:
        options["log_level"] = args.log_level
    settings = settings_from_options(options, config_dir=args.config_dir, data_dir=args.data_dir)
    setup_logging(settings.log_level)

    if not settings.serial.port:
        _LOGGER.error("No serial port configured; set 'serial_port' in the add-on options")
        return 1

    supervisor = Supervisor()
    if args.mqtt_host:
        mqtt = MqttConfig(args.mqtt_host, args.mqtt_port, args.mqtt_username, args.mqtt_password)
    elif settings.mqtt_override:
        mqtt = settings.mqtt_override
        _LOGGER.info("Using MQTT broker from the add-on options: %s:%d", mqtt.host, mqtt.port)
    else:
        found = await supervisor.mqtt_service()
        if found is None:
            _LOGGER.error(
                "No MQTT broker: install the Mosquitto broker add-on or set mqtt_host "
                "in the add-on options"
            )
            return 1
        mqtt = found
        _LOGGER.info("Using MQTT broker from the Supervisor: %s:%d", mqtt.host, mqtt.port)

    language = args.language or await supervisor.wait_for_ha_language() or "en"
    _LOGGER.info("Home Assistant language: %s", language)

    app = App(settings, supervisor=supervisor, mqtt=mqtt, language=language)
    await app.run()
    return 0


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    # paho-mqtt needs a selector event loop (matters only on Windows).
    try:
        return asyncio.run(main_async(args), loop_factory=asyncio.SelectorEventLoop)
    except KeyboardInterrupt:
        return 0


if __name__ == "__main__":
    sys.exit(main())
