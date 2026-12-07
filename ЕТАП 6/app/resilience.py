import threading
import time
from collections import deque
from dataclasses import dataclass
from datetime import datetime, timezone


_COUNTED_BREAKER_FAILURES = {
    "timeout",
    "unavailable",
    "provider_unavailable",
    "advice_unavailable",
    "rate_limit",
}


class CircuitOpenError(RuntimeError):
    def __init__(self, dependency: str, retry_after_s: int) -> None:
        super().__init__(f"Запобіжник для залежності {dependency} розімкнений")
        self.dependency = dependency
        self.retry_after_s = retry_after_s


class CircuitBreaker:
    def __init__(
        self,
        dependency: str,
        failure_threshold: int = 3,
        recovery_timeout_s: float = 20.0,
    ) -> None:
        self.dependency = dependency
        self.failure_threshold = max(1, failure_threshold)
        self.recovery_timeout_s = max(0.1, recovery_timeout_s)
        self._lock = threading.Lock()
        self._failures = 0
        self._state = "closed"
        self._opened_at: float | None = None
        self._opened_at_utc: str | None = None
        self._probe_in_flight = False

    def before_call(self) -> None:
        with self._lock:
            if self._state == "closed":
                return
            if self._state == "open":
                assert self._opened_at is not None
                remaining = self.recovery_timeout_s - (time.monotonic() - self._opened_at)
                if remaining > 0:
                    raise CircuitOpenError(self.dependency, max(1, int(remaining + 0.999)))
                self._state = "half_open"
                self._probe_in_flight = False
            if self._probe_in_flight:
                raise CircuitOpenError(self.dependency, 1)
            self._probe_in_flight = True

    def record_success(self) -> bool:
        with self._lock:
            changed = self._state != "closed"
            self._state = "closed"
            self._failures = 0
            self._opened_at = None
            self._opened_at_utc = None
            self._probe_in_flight = False
            return changed

    def record_failure(self, kind: str) -> bool:
        if kind not in _COUNTED_BREAKER_FAILURES:
            with self._lock:
                if self._state == "half_open":
                    self._probe_in_flight = False
            return False
        with self._lock:
            self._probe_in_flight = False
            self._failures += 1
            if self._state == "half_open" or self._failures >= self.failure_threshold:
                self._state = "open"
                self._opened_at = time.monotonic()
                self._opened_at_utc = datetime.now(timezone.utc).isoformat()
                return True
            return False

    def snapshot(self) -> dict[str, str | int | None]:
        with self._lock:
            state = self._state
            since = self._opened_at_utc if state == "open" else None
            return {
                "state": state,
                "since": since,
                "failures": self._failures,
            }


@dataclass(frozen=True)
class RateLimitDecision:
    allowed: bool
    retry_after_s: int = 0


class SlidingWindowRateLimiter:
    def __init__(self, limit: int, window_s: float) -> None:
        self.limit = max(1, limit)
        self.window_s = max(1.0, window_s)
        self._lock = threading.Lock()
        self._events: dict[str, deque[float]] = {}
        self._max_clients = 10_000

    def check(self, key: str) -> RateLimitDecision:
        now = time.monotonic()
        cutoff = now - self.window_s
        with self._lock:
            events = self._events.get(key)
            if events is not None:
                self._discard_expired(events, cutoff)
                if not events:
                    del self._events[key]
                    events = None

            if events is None:
                if len(self._events) >= self._max_clients:
                    for client_key, client_events in list(self._events.items()):
                        self._discard_expired(client_events, cutoff)
                        if not client_events:
                            del self._events[client_key]
                    if len(self._events) >= self._max_clients:
                        oldest_event = min(
                            client_events[0]
                            for client_events in self._events.values()
                        )
                        return RateLimitDecision(
                            allowed=False,
                            retry_after_s=max(
                                1,
                                int(oldest_event + self.window_s - now + 0.999),
                            ),
                        )
                events = deque()
                self._events[key] = events

            if len(events) >= self.limit:
                return RateLimitDecision(
                    allowed=False,
                    retry_after_s=max(
                        1,
                        int(events[0] + self.window_s - now + 0.999),
                    ),
                )
            events.append(now)
            return RateLimitDecision(allowed=True)

    @staticmethod
    def _discard_expired(events: deque[float], cutoff: float) -> None:
        while events and events[0] <= cutoff:
            events.popleft()
