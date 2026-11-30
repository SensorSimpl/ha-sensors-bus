# Changelog

All notable changes to this add-on are documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).
Breaking changes are marked with **BREAKING** and list the steps you need to take.

## [Unreleased]

## [0.1.2] - 2026-11-30

### Fixed

- The gateway's "Last valid frame" entity no longer floods the Home Assistant
  logbook (an entry every 5 seconds). It is now disabled by default.
- Gateway counters and the last valid frame are updated at most once a minute
  instead of every 5 seconds, which greatly reduces state changes recorded by
  Home Assistant. The serial port state and the contract status are still
  updated immediately.
- When the whole system boots, the add-on no longer falls back to English
  because Home Assistant Core is not up yet (HTTP 502). It now waits up to
  2 minutes for Home Assistant to report its language before publishing
  devices, so device and entity names do not flip between languages.

### Upgrade notes

- On an existing installation the "Last valid frame" entity stays enabled
  (Home Assistant keeps your entity settings). To stop the logbook entries,
  open the gateway device, select the entity and disable it in its settings.

## [0.1.1] - 2026-11-30

### Changed

- The add-on now declares its minimum Home Assistant version, 2024.11.0 (needed
  for MQTT device discovery), so it cannot be installed where it would not work.
  The documentation recommends 2026.11 or newer.
- The MQTT reconnect delay is now capped at 30 seconds (was 60), so sensors come
  back sooner after a long broker outage.

## [0.1.0] - 2026-11-30

### Added

- First release.
- Reads frames from a USB-UART sensor bus and publishes sensors to Home Assistant
  over MQTT with device-based discovery (one device per sensor, connected via
  the gateway device).
- Contract file (`contract.yaml`, schema version 1) describing framing, header and
  sensor profiles; created with profiles 1/1, 1/2 and 1/3 on first start,
  validated with clear error paths and reloaded automatically on change.
- Publish policy per field, profile or add-on default: `every` / `on_change`,
  deadband, maximum and minimum interval.
- Sensor availability from received frames with `report_interval × missed_reports`
  timeouts; gateway availability from the MQTT last will and the serial port state.
- Gateway diagnostic entities: serial port, valid / invalid / unknown frame
  counters, last valid frame, known sensors, contract status.
- Persistent list of known sensors in `/data` (state schema version 1).
- English and Polish translations of the options and of the default contract names.
- Sensor bus simulator for testing without hardware.
