# Sensor Bus add-ons for Home Assistant

[![Open your Home Assistant instance and show the add add-on repository dialog with this repository URL pre-filled.](https://my.home-assistant.io/badges/supervisor_add_addon_repository.svg)](https://my.home-assistant.io/redirect/supervisor_add_addon_repository/?repository_url=https%3A%2F%2Fgithub.com%2FSensorSimpl%2Fha-sensors-bus)

## Add-ons

### [Sensor Bus Bridge](./sensorbus)

Bridges a sensor bus connected through a USB-UART adapter to Home Assistant over
MQTT with auto-discovery. The adapter is a gateway, and every sensor on the bus
is its own device. Sensor types are described in an editable YAML contract.

## Repository layout

| Path | Content |
|---|---|
| `repository.yaml` | Add-on repository metadata |
| `sensorbus/` | The add-on: `config.yaml`, `Dockerfile`, translations, `DOCS.md`, `CHANGELOG.md` |
| `sensorbus/src/sensorbus_bridge/` | Python source |
| `tests/` | Unit tests (pytest) |
| `tools/simulator.py` | Sensor bus simulator (pty, TCP or real serial port) |
| `tools/gen_ha_classes.py` | Regenerates the Home Assistant device class / unit table |
| `SPEC.md` | Specification (Polish) |

## Development

```bash
python -m venv .venv
. .venv/bin/activate            # Windows: .venv\Scripts\activate
pip install -r requirements-dev.txt
pytest
ruff check . && ruff format --check .
```

The core (parser, contract, decoder, publish policy, availability) has no I/O
and is tested without MQTT or hardware.

### Running locally without Home Assistant

```bash
# MQTT broker
docker run -d --name mqtt -p 1883:1883 eclipse-mosquitto:2 \
  mosquitto -c /mosquitto-no-auth.conf

# Simulated bus on TCP port 5555 (or --pty on Linux/WSL)
python tools/simulator.py --tcp 5555 --interval 2

# The bridge, reading from the simulator
PYTHONPATH=sensorbus/src python -m sensorbus_bridge \
  --options dev/options.json --config-dir dev/config --data-dir dev/data \
  --serial-port socket://localhost:5555 --mqtt-host localhost --language en
```

`dev/` is ignored by git. A missing options file means default options.

### Building the add-on image locally

```bash
docker build -t sensorbus-local sensorbus/
```

To run it as a local add-on on Home Assistant, copy the `sensorbus/` folder to
`/addons/sensorbus` (Samba share `addons`) and **remove the `image:` line** from
its `config.yaml`, so the Supervisor builds it locally.

## Releasing

1. Update `version` in `sensorbus/config.yaml` and `__version__` in
   `sensorbus/src/sensorbus_bridge/__init__.py` (a test checks they match).
2. Add a `CHANGELOG.md` entry. Mark breaking changes and the user steps.
3. Commit, then tag `vX.Y.Z` and push the tag. The **Build** workflow builds
   amd64 and aarch64 images with the `home-assistant/builder` actions and
   publishes `ghcr.io/sensorsimpl/sensorbus:X.Y.Z`.
4. After the first release, make the GHCR package **public** (GitHub →
   Packages → `sensorbus` → Package settings), or Home Assistant cannot pull
   the image.

Rules: changing the contract format needs a `schema_version` bump with a
migration. Changing device identifiers or entity unique IDs needs a MAJOR
version and a migration.

## License

MIT
