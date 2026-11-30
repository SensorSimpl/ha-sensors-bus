# https://developers.home-assistant.io/docs/add-ons/configuration#add-on-dockerfile
# Multi-arch base image (amd64, aarch64), pinned to a dated release.
ARG BUILD_FROM=ghcr.io/home-assistant/base-python:3.13-alpine3.24-2026.11.1
FROM ${BUILD_FROM}

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONPATH=/opt/sensorbus

COPY requirements.txt /tmp/requirements.txt
RUN pip3 install --no-cache-dir -r /tmp/requirements.txt \
    && rm /tmp/requirements.txt

COPY src/sensorbus_bridge /opt/sensorbus/sensorbus_bridge
COPY rootfs /
RUN chmod a+x /etc/services.d/sensorbus/run /etc/services.d/sensorbus/finish

LABEL \
    io.hass.type="app" \
    io.hass.name="Sensor Bus Bridge" \
    io.hass.description="Bridges a USB-UART sensor bus to Home Assistant over MQTT" \
    org.opencontainers.image.title="Home Assistant add-on: Sensor Bus Bridge" \
    org.opencontainers.image.description="USB-UART sensor bus to MQTT bridge with auto-discovery" \
    org.opencontainers.image.source="https://github.com/SensorSimpl/ha-sensors-bus" \
    org.opencontainers.image.licenses="MIT"
