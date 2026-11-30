"""Supervisor helpers: waiting for the Home Assistant language at start-up."""

from __future__ import annotations

import logging
import urllib.error

from sensorbus_bridge.settings import Supervisor


class FakeSupervisor(Supervisor):
    """Answers /core/api/config from a script: exceptions or bodies."""

    def __init__(self, responses):
        super().__init__(token="test-token")
        self.responses = list(responses)
        self.calls = 0

    def _get(self, path):
        assert path == "/core/api/config"
        self.calls += 1
        response = self.responses.pop(0) if len(self.responses) > 1 else self.responses[0]
        if isinstance(response, Exception):
            raise response
        return response


class FakeSleep:
    def __init__(self):
        self.total = 0.0

    async def __call__(self, seconds):
        self.total += seconds


BAD_GATEWAY = urllib.error.HTTPError("http://supervisor", 502, "Bad Gateway", {}, None)


async def test_returns_language_immediately():
    supervisor = FakeSupervisor([{"language": "pl"}])
    sleep = FakeSleep()
    assert await supervisor.wait_for_ha_language(sleep=sleep) == "pl"
    assert supervisor.calls == 1
    assert sleep.total == 0


async def test_waits_while_core_is_starting(caplog):
    supervisor = FakeSupervisor([BAD_GATEWAY, BAD_GATEWAY, {"language": "pl"}])
    sleep = FakeSleep()
    with caplog.at_level(logging.INFO):
        assert await supervisor.wait_for_ha_language(interval=5, sleep=sleep) == "pl"
    assert supervisor.calls == 3
    assert sleep.total == 10
    assert "Waiting for Home Assistant to start" in caplog.text
    assert "Cannot read the Home Assistant language" not in caplog.text


async def test_gives_up_after_timeout(caplog):
    supervisor = FakeSupervisor([BAD_GATEWAY])
    sleep = FakeSleep()
    assert await supervisor.wait_for_ha_language(timeout=20, interval=5, sleep=sleep) is None
    assert sleep.total == 20
    assert supervisor.calls == 5
    assert "did not report its language within 20 s" in caplog.text


async def test_without_supervisor_returns_none_at_once():
    supervisor = Supervisor(token="")
    sleep = FakeSleep()
    assert await supervisor.wait_for_ha_language(sleep=sleep) is None
    assert sleep.total == 0
