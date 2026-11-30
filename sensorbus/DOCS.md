# Sensor Bus Bridge

This add-on reads frames from a sensor bus connected through a USB-UART adapter
and publishes the sensors to Home Assistant over MQTT, with automatic discovery.

- The **USB adapter** appears in Home Assistant as a **gateway** device with
  diagnostic entities.
- Every **sensor** on the bus appears as its **own device**, "connected via"
  the gateway, as soon as its first valid frame arrives.
- The protocol and the sensor types are described in a YAML **contract**. Adding
  a new sensor type only needs a contract edit.

## Installation

### Requirements

- **Home Assistant 2024.11 or newer** (required). The bridge uses MQTT device
  discovery, which older versions do not support; the add-on cannot be
  installed on them.
- **Home Assistant 2026.11 or newer** (recommended). Older versions have a bug in
  device discovery: deleting a single sensor entity in Home Assistant, or
  removing (or setting `ignore: true` on) a contract field whose entity is
  disabled, removes the whole sensor device. The bridge then forgets the sensor,
  and it comes back with its next frame, but customisations of its entities
  (names, icons, areas) are lost.

### 1. Pass the USB adapter through to the Home Assistant VM

Home Assistant OS runs in a virtual machine, so the host has to hand the USB
adapter over to it:

- **Proxmox VE:** VM → *Hardware* → *Add* → *USB Device* → *Use USB Vendor/Device
  ID*, pick the adapter. Passing by vendor/device ID survives replugging into
  another port.
- **VirtualBox:** VM settings → *USB* → enable the USB controller → add a USB
  device filter for the adapter.
- **VMware Workstation / ESXi:** *VM* → *Removable Devices* → connect the adapter
  (Workstation), or add a USB controller and the device (ESXi).
- **Hyper-V:** no native USB passthrough; use a USB-over-IP solution or another
  hypervisor.

Check in Home Assistant: **Settings → System → Hardware → ⋮ → All hardware**.
The adapter shows up as a `/dev/ttyUSB*` or `/dev/ttyACM*` device, usually also
under `/dev/serial/by-id/`.

### 2. Install the MQTT broker

Install and start the **Mosquitto broker** add-on, and set up the **MQTT**
integration (Home Assistant proposes it automatically). The bridge gets the
broker address and credentials from the Supervisor. An external broker can be
set in the options instead.

### 3. Install this add-on

1. **Settings → Add-ons → Add-on store → ⋮ → Repositories**, add
   `https://github.com/SensorSimpl/ha-sensors-bus`.
2. Install **Sensor Bus Bridge**.
3. On the **Configuration** tab choose the **Serial port**, preferably the
   `/dev/serial/by-id/...` entry, and check the port parameters.
4. Start the add-on and watch the **Log** tab.

Sensors appear under **Settings → Devices & services → MQTT** after their first
frame.

## Options

| Option | Default | Description |
|---|---|---|
| `serial_port` | (required) | The USB-UART adapter. |
| `baudrate` | `115200` | Port speed. |
| `data_bits` / `parity` / `stop_bits` | `8` / `none` / `1` | Character format (8N1). |
| `gateway_name` | `Sensor bus gateway` | Gateway device name. Also its identifier when the adapter has no USB serial number (then renaming creates a new gateway device; the sensors keep their identity and history). |
| `mqtt_host`, `mqtt_port`, `mqtt_username`, `mqtt_password` | empty | External broker. Leave `mqtt_host` empty to use the Mosquitto add-on. TLS is not supported yet. |
| `log_level` | `info` | `debug` also logs every chunk of raw serial data in hex, plus every frame. |
| `report_interval` | `10` | Default seconds between frames of a sensor. |
| `missed_reports` | `3` | Default number of missed frames before a sensor becomes unavailable. |
| `publish_mode` | `on_change` | Default publish mode: `every` or `on_change`. |
| `publish_deadband` | `0` | Default minimum change for `on_change`. It has no unit, so set it per field in the contract instead. |
| `publish_max_interval` | `300` | Default: publish at least every N seconds, even without a change (`0` = off). |
| `publish_min_interval` | `0` | Default: publish at most every N seconds (`0` = off). |

## The contract

On its first start the add-on creates `contract.yaml` in its configuration
folder, visible as **`/addon_configs/<id>_sensorbus/contract.yaml`**, where
`<id>` is the repository prefix shown in the add-on URL. Edit it with the
**File editor** or **Studio Code Server** add-ons, or over **Samba**.

The add-on checks the file every 5 seconds and **reloads it without a restart**.
An invalid new version is not used: the last valid contract stays active, and
the error is shown in the log and in the gateway's **Contract** entity (state
`error`, details in its attributes).

### Frames on the bus

```
[0x9E 0xAD][payload: ASCII hex, uppercase][0xD9 0xEA]
```

The markers are raw bytes. Every data byte of the payload is written as two
characters `0-9A-F`. Multi-byte fields are little endian. The payload starts with
a common header (VID, PID, serial number, each `uint32`), followed by the data
of the sensor type identified by VID/PID.

Example: VID 1, PID 3, serial `12345678`, 23.5 °C, 47 %:
`9E AD "010000000300000078563412EB002F" D9 EA`.

A frame is valid when it has both markers, an even number of uppercase hex
characters, and the length the contract expects for its VID/PID. Garbage
between frames is ignored. A new start marker before the end marker, or a
payload longer than `max_payload_chars`, rejects the frame, and the parser
resynchronises.

### Contract reference

```yaml
schema_version: 1                 # required; see the version table below

framing:
  start: "9EAD"                   # raw marker bytes as hex; may not contain bytes 0-9/A-F in ASCII
  end: "D9EA"
  encoding: hex_ascii_upper       # the only encoding in schema version 1
  endianness: little              # little | big
  max_payload_chars: 256          # longer frames are rejected

header:                           # exactly vid, pid, serial; types uint8 | uint16 | uint32
  - { key: vid,    type: uint32 }
  - { key: pid,    type: uint32 }
  - { key: serial, type: uint32 }

profiles:
  - vid: 1                        # (vid, pid) must be unique
    pid: 3
    manufacturer: "DIY"           # text, or {en: ..., pl: ...}; "en" is required
    model: { en: "Temperature & humidity sensor", pl: "Czujnik temperatury i wilgotności" }
    report_interval: 10           # optional, seconds
    missed_reports: 3             # optional
    publish:                      # optional, any subset
      mode: on_change             # every | on_change
      deadband: 0                 # minimum change (scaled units) for on_change
      max_interval: 300           # seconds, 0 = off
      min_interval: 0             # seconds, 0 = off
    fields:                       # in frame order
      - key: temperature          # [a-z0-9_]+; part of the entity ID - never rename
        type: int16               # int8 | uint8 | int16 | uint16 | int32 | uint32
        scale: 0.1                # value = raw × scale (default 1)
        precision: 1              # decimals (default: decimals of scale)
        device_class: temperature # Home Assistant sensor device class
        unit: "°C"                # must be valid for the device class
        state_class: measurement  # measurement (default) | measurement_angle | total | total_increasing | none
        min: -40                  # optional; values outside [min, max] are not published
        max: 85
        publish: { deadband: 0.2 }  # optional; overrides the profile
      - key: humidity
        type: uint8
        device_class: humidity
        unit: "%"

overrides:                        # optional, per sensor
  - { vid: 1, pid: 3, serial: 0x12345678, report_interval: 60 }
```

**Names.** A field with a `device_class` gets no name from the contract: Home
Assistant names it after the class, in the system language ("Temperature",
"Temperatura"). If you set `name` anyway, it is ignored with a warning. A field
**without** a `device_class` (a non-standard quantity) **requires** `name`, as
text or a language map with `en`. Language maps are resolved with the Home
Assistant system language, falling back to `en`.

**Device classes and units** are validated against Home Assistant's own table,
e.g. `temperature` accepts `°C`, `°F` or `K`, and `humidity` accepts only `%`.
The error message lists the allowed units.

**Ignored data.** Bytes that must be skipped (e.g. reserved) are declared as a
field with `ignore: true`: `{ key: reserved, type: uint8, ignore: true }`.

### Example: adding a new sensor type

A pressure sensor with VID 2 and PID 1 sends a `uint16` pressure in 0.1 hPa,
followed by a `uint16` dew point in 0.01 °C as a non-standard "raw" value:

```yaml
profiles:
  # ... existing profiles ...
  - vid: 2
    pid: 1
    manufacturer: "ACME"
    model: { en: "Barometer", pl: "Barometr" }
    report_interval: 30
    missed_reports: 4
    fields:
      - key: pressure
        type: uint16
        scale: 0.1
        device_class: atmospheric_pressure
        unit: "hPa"
        min: 800
        max: 1100
        publish: { deadband: 0.5 }
      - key: dew_point_raw
        type: int16
        scale: 0.01
        precision: 1
        name: { en: "Dew point (raw)", pl: "Punkt rosy (surowy)" }
        unit: "°C"
```

Save the file. Within a few seconds the log shows `Contract loaded`, and the
first frame from such a sensor creates its device.

### Settings precedence

| Setting | Order (first one set wins) |
|---|---|
| Availability timeout (`report_interval`, `missed_reports`, each separately) | `overrides` → profile → add-on options |
| Publish policy (`mode`, `deadband`, `max_interval`, `min_interval`, each separately) | field → profile → add-on options |

### Publish policy

- `every` publishes every reading. `on_change` publishes when the value differs
  from the **last published** one by at least `deadband`, so slow drift is
  published once it adds up.
- `max_interval` republishes an unchanged value when a frame arrives and the
  last publication is older than N seconds. A silent sensor is not
  "refreshed"; availability handles that.
- `min_interval` limits the rate. Values arriving during the block are not lost:
  when it ends, the newest one is published if it still qualifies.
- States are published retained. The policy does not affect availability.

## Availability

- A sensor is **available** after a valid frame and becomes **unavailable**
  after `report_interval × missed_reports` seconds without one.
- The gateway reports `port_lost` when the serial port fails, and `offline` (MQTT
  last will) when the bridge stops. Either makes all sensors unavailable at
  once. The gateway's diagnostic entities stay available while the port is lost,
  so the **Serial port** entity can show "Disconnected".
- After a restart, known sensors are restored immediately but stay unavailable
  until their next frame.
- Transitions are logged at `info` level.

## Removing a sensor

Delete the device in Home Assistant (**MQTT** device page → *Delete*). The bridge
then forgets it. If the sensor is still sending, it is added again with its next
frame.

## Diagnostics and troubleshooting

Gateway entities:

| Entity | Meaning |
|---|---|
| Serial port | Connected / disconnected. |
| Valid frames | Frames decoded with a known profile. |
| Invalid frames | Rejected frames: missing end marker, too long, odd length, lowercase or non-hex characters, wrong length for the profile. Garbage between frames is not counted. |
| Frames from unknown sensors | Valid frames whose VID/PID is not in the contract. |
| Last valid frame | Time of the last valid frame. **Disabled by default**: it changes with every update and would fill the logbook and history. Enable it on the entity's settings page when you need it. |
| Known sensors | Sensors remembered by the bridge. |
| Contract | `ok` / `error`; attributes hold the error, warnings and schema version. |

The counters and the last valid frame are updated at most once a minute, to
keep the Home Assistant database small. The serial port state and the contract
status are updated immediately.

Common problems:

- **No sensors appear.** Check *Serial port* is connected and *Valid frames*
  grows. If *Invalid frames* grows instead, check the port parameters (speed,
  8N1). Set `log_level: debug` to see the raw bytes.
- **"Frame from unknown sensor type VID/PID x/y".** Add a profile for that
  VID/PID to the contract.
- **"payload ... expects N" in debug logs.** The profile's fields do not match
  what the sensor sends.
- **Contract error.** The log names the exact place, e.g.
  `profiles[1 (1/2)].fields[0 (humidity)].unit: unit '%RH' is not valid for
  device_class 'humidity' (allowed: '%')`. Fix the file and save; no restart is
  needed.
- **"schema_version N is newer than the supported version".** The contract was
  written for a newer add-on version. Update the add-on, or restore a backup of
  the contract. The add-on does not touch the file.
- **Sensors flap between available and unavailable.** Increase
  `report_interval` or `missed_reports` for that profile, or for one sensor
  under `overrides`.
- **Development without hardware.** `tools/simulator.py` in the repository
  generates frames for several virtual sensors (see its `--help`).

## Backups and updates

The add-on backup contains `/data` (known sensors) and the configuration folder
(the contract), so restoring a backup taken before an update restores the full
state.

When a new add-on version uses a newer contract schema, the contract is
migrated automatically. The original is kept as
`contract.yaml.bak-v<N>-<date>`, and the changes are listed in the log.

### Contract schema versions

| Add-on version | Supported `schema_version` |
|---|---|
| 0.1.x | 1 |

## MQTT topics (reference)

| Topic | Content |
|---|---|
| `homeassistant/device/<device_id>/config` | Discovery (retained), one message per device |
| `sensorbus/gateway/<gateway_id>/availability` | `online`, `port_lost`, `offline` |
| `sensorbus/gateway/<gateway_id>/<entity>` | Diagnostic values |
| `sensorbus/sensor/<vid>_<pid>_<serial>/availability` | `online` / `offline` |
| `sensorbus/sensor/<vid>_<pid>_<serial>/<field key>` | Field value (retained) |

`<vid>`, `<pid>` and `<serial>` are 8-digit lowercase hex. Device identifiers are
`sensorbus_<vid>_<pid>_<serial>` and entity unique IDs `<device identifier>_<key>`;
they never change between versions.
