"""Per-tool-domain circuit breaker (LLD section 8): open after N transient failures within a
window, half-open (one trial call) after a cool-down."""

import time
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass, field

from aboa_agents.runtime.errors import CircuitOpen


@dataclass
class CircuitBreaker:
    domain: str
    failure_threshold: int = 5
    window_seconds: float = 30.0
    cooldown_seconds: float = 60.0
    clock: Callable[[], float] = time.monotonic
    _failures: deque[float] = field(default_factory=deque)
    _opened_at: float | None = None
    _trial_in_flight: bool = False

    @property
    def state(self) -> str:
        if self._opened_at is None:
            return "closed"
        if self.clock() - self._opened_at >= self.cooldown_seconds:
            return "half_open"
        return "open"

    def before_call(self) -> None:
        state = self.state
        if state == "open" or (state == "half_open" and self._trial_in_flight):
            raise CircuitOpen(self.domain)
        if state == "half_open":
            self._trial_in_flight = True

    def record_success(self) -> None:
        self._failures.clear()
        self._opened_at = None
        self._trial_in_flight = False

    def record_failure(self) -> None:
        now = self.clock()
        if self.state == "half_open":
            self._opened_at = now  # trial failed: open again
            self._trial_in_flight = False
            return
        self._failures.append(now)
        while self._failures and now - self._failures[0] > self.window_seconds:
            self._failures.popleft()
        if len(self._failures) >= self.failure_threshold:
            self._opened_at = now
