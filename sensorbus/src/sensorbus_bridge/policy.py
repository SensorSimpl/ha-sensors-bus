"""State publish policy (SPEC section 5.2).

Precedence: field -> profile -> add-on options. Pure logic: time is passed in
as a monotonic number of seconds, so it can be tested without sleeping.
"""

from __future__ import annotations

from dataclasses import dataclass

from .contract.model import PublishSettings

_EPSILON = 1e-9

Number = int | float


@dataclass(frozen=True, slots=True)
class EffectivePolicy:
    mode: str = "on_change"
    deadband: float = 0.0
    max_interval: float = 0.0
    min_interval: float = 0.0


def resolve_policy(
    field: PublishSettings, profile: PublishSettings, defaults: EffectivePolicy
) -> EffectivePolicy:
    def pick(name: str) -> object:
        for layer in (field, profile):
            value = getattr(layer, name)
            if value is not None:
                return value
        return getattr(defaults, name)

    return EffectivePolicy(
        mode=str(pick("mode")),
        deadband=float(pick("deadband")),  # type: ignore[arg-type]
        max_interval=float(pick("max_interval")),  # type: ignore[arg-type]
        min_interval=float(pick("min_interval")),  # type: ignore[arg-type]
    )


class FieldPublisher:
    """Decides when a single field's value is published."""

    def __init__(self, policy: EffectivePolicy) -> None:
        self.policy = policy
        self.last_value: Number | None = None
        self.last_time: float | None = None
        self._pending: Number | None = None
        self._has_pending = False

    # -- helpers -------------------------------------------------------------

    def _changed(self, value: Number) -> bool:
        assert self.last_value is not None
        difference = abs(value - self.last_value)
        if self.policy.deadband <= 0:
            return difference > _EPSILON
        return difference >= self.policy.deadband - _EPSILON

    def _qualifies(self, value: Number, now: float) -> bool:
        if self.last_time is None:
            return True
        if self.policy.mode == "every":
            return True
        if self.policy.max_interval > 0 and now - self.last_time >= self.policy.max_interval:
            return True
        return self._changed(value)

    def _blocked(self, now: float) -> bool:
        return (
            self.policy.min_interval > 0
            and self.last_time is not None
            and now - self.last_time < self.policy.min_interval
        )

    def _mark(self, value: Number, now: float) -> None:
        self.last_value = value
        self.last_time = now
        self._pending = None
        self._has_pending = False

    # -- API -----------------------------------------------------------------

    def offer(self, value: Number, now: float) -> bool:
        """A new value was received. Returns True if it must be published now."""
        if self._has_pending:
            if self._blocked(now):
                # Keep only the newest value; it is evaluated when the block ends.
                self._pending = value
                return False
            self._has_pending = False
            self._pending = None
        if not self._qualifies(value, now):
            return False
        if self._blocked(now):
            self._pending = value
            self._has_pending = True
            return False
        self._mark(value, now)
        return True

    @property
    def deadline(self) -> float | None:
        """When a pending value becomes publishable (monotonic seconds)."""
        if not self._has_pending or self.last_time is None:
            return None
        return self.last_time + self.policy.min_interval

    def poll(self, now: float) -> tuple[bool, Number | None]:
        """Call periodically. Returns (True, value) when a held value must go out."""
        if not self._has_pending or self._blocked(now):
            return False, None
        value = self._pending
        self._has_pending = False
        self._pending = None
        assert value is not None
        if self._qualifies(value, now):
            self._mark(value, now)
            return True, value
        return False, None
