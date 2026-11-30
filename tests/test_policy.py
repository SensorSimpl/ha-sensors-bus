"""Publish policy (SPEC 5.2)."""

from __future__ import annotations

from sensorbus_bridge.contract import PublishSettings
from sensorbus_bridge.policy import EffectivePolicy, FieldPublisher, resolve_policy


def run(publisher: FieldPublisher, samples: list[tuple[float, float]]) -> list[tuple[float, float]]:
    """Feed (time, value) samples; return what got published, including timer output."""
    published = []
    for now, value in samples:
        due, held = publisher.poll(now)
        if due:
            published.append((now, held))
        if publisher.offer(value, now):
            published.append((now, value))
    return published


def test_every_publishes_each_reading():
    p = FieldPublisher(EffectivePolicy(mode="every", deadband=5))
    samples = [(0, 20.0), (10, 20.0), (20, 20.0)]
    assert run(p, samples) == samples


def test_on_change_publishes_only_changes():
    p = FieldPublisher(EffectivePolicy(mode="on_change"))
    samples = [(0, 20.0), (10, 20.0), (20, 20.1), (30, 20.1), (40, 20.0)]
    assert run(p, samples) == [(0, 20.0), (20, 20.1), (40, 20.0)]


def test_deadband_compares_with_last_published_value_slow_drift():
    p = FieldPublisher(EffectivePolicy(mode="on_change", deadband=0.2))
    # Drift of 0.1 per reading: comparing with the last *received* value would
    # never publish. Comparing with the last *published* one publishes every 2nd.
    samples = [(i * 10, round(20.0 + 0.1 * i, 1)) for i in range(7)]
    assert run(p, samples) == [(0, 20.0), (20, 20.2), (40, 20.4), (60, 20.6)]


def test_deadband_exact_boundary_publishes():
    p = FieldPublisher(EffectivePolicy(mode="on_change", deadband=1))
    assert run(p, [(0, 47), (10, 48), (20, 48)]) == [(0, 47), (10, 48)]


def test_max_interval_republishes_unchanged_value():
    p = FieldPublisher(EffectivePolicy(mode="on_change", max_interval=300))
    samples = [(t, 21.0) for t in range(0, 700, 10)]
    assert [t for t, _ in run(p, samples)] == [0, 300, 600]


def test_max_interval_has_no_timer_without_frames():
    p = FieldPublisher(EffectivePolicy(mode="on_change", max_interval=60))
    p.offer(21.0, 0)
    assert p.poll(1000) == (False, None)
    assert p.deadline is None


def test_min_interval_publishes_latest_value_after_block():
    p = FieldPublisher(EffectivePolicy(mode="every", min_interval=30))
    assert p.offer(1.0, 0) is True
    assert p.offer(2.0, 10) is False
    assert p.offer(3.0, 20) is False
    assert p.deadline == 30
    assert p.poll(25) == (False, None)
    assert p.poll(30) == (True, 3.0)  # the newest, not the lost 2.0
    assert p.poll(31) == (False, None)


def test_min_interval_with_on_change_drops_value_that_returned():
    p = FieldPublisher(EffectivePolicy(mode="on_change", min_interval=30))
    p.offer(20.0, 0)
    assert p.offer(25.0, 10) is False  # change, but blocked
    assert p.offer(20.0, 20) is False  # back to the published value
    assert p.poll(30) == (False, None)


def test_min_interval_next_frame_after_block_wins():
    p = FieldPublisher(EffectivePolicy(mode="on_change", min_interval=30))
    p.offer(20.0, 0)
    p.offer(25.0, 10)
    # Timer did not run before the next frame; the newest frame decides.
    assert p.offer(26.0, 40) is True
    assert p.last_value == 26.0


def test_precedence_field_profile_options():
    defaults = EffectivePolicy(mode="on_change", deadband=0.0, max_interval=300, min_interval=0)
    profile = PublishSettings(mode="every", max_interval=600)
    field = PublishSettings(deadband=0.5, mode="on_change")
    assert resolve_policy(field, profile, defaults) == EffectivePolicy(
        mode="on_change", deadband=0.5, max_interval=600, min_interval=0
    )
    assert resolve_policy(PublishSettings(), profile, defaults) == EffectivePolicy(
        mode="every", deadband=0.0, max_interval=600, min_interval=0
    )
    assert resolve_policy(PublishSettings(), PublishSettings(), defaults) == defaults
